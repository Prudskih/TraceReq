"""Summarize analysis_timing records from server log files or standard input."""

import fileinput
import json
import sys
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field


@dataclass
class Summary:
    statuses: Counter[int] = field(default_factory=Counter)
    blocked: Counter[str] = field(default_factory=Counter)
    timeouts: Counter[str] = field(default_factory=Counter)
    stages: Counter[str] = field(default_factory=Counter)
    usage: dict[str, Counter[str]] = field(default_factory=dict)
    total_ms: float = 0

    def add(self, event: dict) -> None:
        status = event['status']
        self.statuses[status] += 1
        if status == 409 and event['blocked_by']:
            self.blocked[event['blocked_by']] += 1
        if status == 504:
            self.timeouts[event['interrupted_stage'] or 'other'] += 1
        if status == 200:
            self.total_ms += event['total_ms']
            self.stages.update(event['stages_ms'])
            usage = event.get('usage', {})
            if 'analyzer' in usage and 'reviewer' in usage:
                analyzer, reviewer = usage['analyzer'], usage['reviewer']
                method = analyzer['method'] if analyzer['method'] == reviewer['method'] else 'mixed'
                totals = self.usage.setdefault(method, Counter())
                totals['reports'] += 1
                for stage in ('analyzer', 'reviewer'):
                    for key in (
                        'input_tokens',
                        'output_tokens',
                        'input_bytes',
                        'output_bytes',
                        'request_bytes',
                    ):
                        totals[f'{stage}_{key}'] += usage[stage][key]
                    totals['tokens'] += usage[stage]['input_tokens'] + usage[stage]['output_tokens']

    def report(self) -> dict:
        attempts = self.statuses.total()
        completed = self.statuses[200]
        usage = {
            method: {
                'reports': totals['reports'],
                'mean_per_report': {
                    key: round(value / totals['reports'], 2)
                    for key, value in totals.items()
                    if key != 'reports'
                },
            }
            for method, totals in self.usage.items()
        }
        return {
            'attempts': attempts,
            **({'usage_by_method': usage} if usage else {}),
            'statuses': self.statuses,
            'blocked_by': self.blocked,
            'other_project_block_pct': round(100 * self.blocked['other_project'] / attempts, 2),
            'timeouts_by_stage': self.timeouts,
            'mean_success_ms': round(self.total_ms / completed, 3) if completed else None,
            'mean_stage_ms_per_success': {
                name: round(ms / completed, 3) for name, ms in self.stages.most_common()
            },
        }


def summarize(lines: Iterable[str]) -> dict:
    groups: dict[str, Summary] = {}
    for number, line in enumerate(lines, 1):
        _, marker, payload = line.partition('analysis_timing ')
        if not marker:
            continue
        try:
            event = json.loads(payload)
        except json.JSONDecodeError:
            print(f'Skipped incomplete analysis_timing record on line {number}', file=sys.stderr)
            continue
        if not isinstance(event, dict) or event.get('kind') not in ('requirement', 'changes'):
            continue
        for group in ('all', event['kind']):
            if group not in groups:
                groups[group] = Summary()
            groups[group].add(event)
    return {name: summary.report() for name, summary in groups.items()}


if __name__ == '__main__':
    with fileinput.input(encoding='utf-8') as lines:
        print(json.dumps(summarize(lines), indent=2))
