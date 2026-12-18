"""Длительность вызовов и конкуренция проектов за общий слот анализа."""

import asyncio
import json
import subprocess
import sys
from pathlib import Path
from threading import Event

import pytest

from tracereq.application.analysis_timing import AnalysisTiming, analysis_stage
from tracereq.domain.analysis import AnalysisTimedOut
from tracereq.domain.errors import Conflict
from tracereq.web.analysis_execution import AnalysisExecution


def test_stage_time_includes_partial_calls_and_stops_outside_collection(monkeypatch):
    clock = iter([0, 1, 3, 4, 5, 8, 9])
    monkeypatch.setattr('tracereq.application.analysis_timing.perf_counter', lambda: next(clock))
    timing = AnalysisTiming()
    with timing.collect():
        with analysis_stage('jira'):
            pass
        with analysis_stage('jira'):
            partial = timing.snapshot()
    with analysis_stage('git'):
        pass
    assert partial['stages_ms'] == {'jira': 3000}
    assert partial['interrupted_stage'] == 'jira'
    assert timing.snapshot() == {
        'total_ms': 9000,
        'stages_ms': {'jira': 6000},
        'calls': {'jira': 2},
        'interrupted_stage': None,
    }


def test_abandoned_call_reports_timeout_once_and_still_blocks_another_project(analysis_events):
    execution = AnalysisExecution()
    started, release, finished = Event(), Event(), Event()

    def blocked():
        try:
            with analysis_stage('jira'):
                started.set()
                assert release.wait(5)
        finally:
            finished.set()

    async def run():
        try:
            with pytest.raises(AnalysisTimedOut):
                await execution.run(blocked, 0.5, project_id=1, kind='changes')
            assert started.is_set()
            with pytest.raises(Conflict):
                await execution.run(
                    lambda: pytest.fail('busy'), 2, project_id=2, kind='requirement'
                )
        finally:
            release.set()
        assert finished.wait(2)

    asyncio.run(run())
    timed_out, busy = analysis_events()
    assert timed_out['status'] == 504 and timed_out['interrupted_stage'] == 'jira'
    assert timed_out['stages_ms']['jira'] > 0
    assert busy['status'] == 409 and busy['blocked_by'] == 'other_project'
    assert busy['calls'] == {}


def test_summary_counts_only_slot_conflicts_and_separates_incomplete_runs():
    def record(status, elapsed, blocked=None):
        return 'INFO tracereq.web.analysis_execution: analysis_timing ' + json.dumps(
            {
                'kind': 'changes',
                'status': status,
                'blocked_by': blocked,
                'total_ms': elapsed,
                'stages_ms': {'context': elapsed / 2},
                'interrupted_stage': 'context' if status == 504 else None,
            }
        )

    lines = '\n'.join(
        [
            'unrelated log entry',
            record(200, 8),
            record(504, 90),
            record(409, 1, 'other_project'),
            record(409, 1, 'same_project'),
            record(409, 1),
        ]
    )
    script = Path(__file__).resolve().parents[1] / 'tools' / 'summarize_analysis.py'
    result = subprocess.run(
        [sys.executable, str(script)], input=lines, text=True, capture_output=True, check=True
    )
    report = json.loads(result.stdout)
    assert (
        report['all']
        == report['changes']
        == {
            'attempts': 5,
            'statuses': {'200': 1, '409': 3, '504': 1},
            'blocked_by': {'other_project': 1, 'same_project': 1},
            'other_project_block_pct': 20,
            'timeouts_by_stage': {'context': 1},
            'mean_success_ms': 8,
            'mean_stage_ms_per_success': {'context': 4},
        }
    )


def test_usage_summary_separates_estimates_and_skips_unfinished_reports():
    from runpy import run_path

    summarize = run_path(str(Path(__file__).parents[1] / 'tools' / 'summarize_analysis.py'))[
        'summarize'
    ]

    def line(method, count, status=200):
        metrics = dict(
            method=method,
            input_tokens=count,
            output_tokens=2,
            input_bytes=10,
            output_bytes=4,
            request_bytes=24,
        )
        event = dict(
            kind='changes',
            status=status,
            total_ms=2,
            stages_ms={},
            usage={'analyzer': metrics, 'reviewer': metrics},
        )
        return 'analysis_timing ' + json.dumps(event)

    result = summarize(
        [
            line('gateway', 3),
            line('gateway', 5),
            line('gateway', 50, 503),
            line('estimated_chars_div_3_ceil', 8),
        ]
    )
    groups = result['changes']['usage_by_method']
    assert groups['gateway']['reports'] == 2
    assert groups['gateway']['mean_per_report']['tokens'] == 12
    assert groups['gateway']['mean_per_report']['reviewer_input_tokens'] == 4
    assert groups['estimated_chars_div_3_ceil']['mean_per_report']['tokens'] == 20
