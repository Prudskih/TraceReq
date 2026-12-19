from dataclasses import replace
from pathlib import Path
from runpy import run_path

import pytest

from tracereq.application.analysis_context import AnalysisContextPolicy, AnalysisContextSelector
from tracereq.domain.analysis import (
    AnalysisContextScope,
    AnalysisInput,
    AnalysisSource,
    RequirementFacts,
)
from tracereq.infrastructure.opencode_prompt import OpenCodeRequestBudget, prompt


def source(key, title, body=''):
    return AnalysisSource(1, key, key * 10, title, body)


def test_identifier_direction_whole_term_and_link_order():
    target = source(1, 'Печать #12', 'Договоры')
    pool = [
        source(2, 'Договор'),
        source(3, 'Только 1'),
        source(4, 'Иное'),
        source(12, 'Почта'),
        source(5, 'Уточнить REQ-1'),
        source(6, '#123'),
    ]
    decisions = []
    selected, scope = AnalysisContextSelector(AnalysisContextPolicy()).select(
        target, pool, frozenset({4}), decisions=decisions
    )
    assert [s.requirement_id for s in selected] == [4, 5, 12, 2]
    assert scope.matching_count == 4
    assert decisions[0].reasons == ('Связь требований',)
    assert decisions[1].reasons == ('Ссылка по ID',)


def test_glossary_matches_phrases_in_either_direction_only_inside_one_field():
    selector = AnalysisContextSelector(
        AnalysisContextPolicy(glossary=(('возврат средств', 'рефанд'),))
    )
    a, b = source(2, 'Возврат средств'), source(3, 'Оплата', 'Рефанд')
    other = [
        source(4, 'Возврат', 'средств'),
        source(5, 'Средства'),
        source(6, 'Возврат любых средств'),
    ]
    assert selector.select(b, [a, *other])[0] == (a,)
    assert selector.select(a, [b])[0] == (b,)
    assert AnalysisContextSelector(AnalysisContextPolicy()).select(b, [a])[0] == ()
    assert selector.select(source(10, 'Другой текст'), [a], reference=b)[0] == (a,)


def test_preview_matches_selection_and_preserves_all_three_exclusion_reasons():
    target = source(1, 'Payment')
    candidates = [
        source(2, 'Payments', 'Я' * 700),
        source(3, 'Payment'),
        source(4, 'Payment'),
        source(5, 'Payment'),
    ]
    links = frozenset({2})
    selector = AnalysisContextSelector(AnalysisContextPolicy(1, 1000))
    decisions = []

    def fits(context, scope):
        return candidates[1] not in context

    preview = selector.select(target, candidates, links, fits=fits, decisions=decisions)
    assert selector.select(target, candidates, links, fits=fits) == preview
    assert preview[0] == (candidates[2],)
    assert [d.excluded_by for d in decisions] == [
        'source_bytes',
        'request_bytes',
        None,
        'source_count',
    ]


def test_benchmark_keeps_original_prompts_and_improves_labelled_recall():
    benchmark = run_path(str(Path(__file__).parents[1] / 'tools' / 'benchmark_analysis.py'))
    assert benchmark['measure']('baseline')['hits'] == 3
    assert benchmark['measure']('retrieval')['hits'] == 8
    data = AnalysisInput(
        source(1, 'Квота'),
        (),
        RequirementFacts(True, True, False, False),
        AnalysisContextScope(0, 0, 0, 2, 10000),
    )
    original = (prompt(data), prompt(data, {}))
    with benchmark['instructions']('retrieval'):
        assert (prompt(data), prompt(data, {})) == original
    with benchmark['instructions']('instructions'):
        assert 'эквивалентность' not in prompt(data)
        assert 'совместимы' in prompt(data)
        assert 'эквивалентность' in prompt(data, {})
    assert (prompt(data), prompt(data, {})) == original
    assert 'эквивалентность' not in original[1]
    budget = OpenCodeRequestBudget('openai', 'model', 200000, 32000)
    assert budget.fits(data)
    assert not replace(budget, max_preliminary_bytes=199999).fits(data)


@pytest.mark.parametrize('value', ['ВЫХОД ПРИ ПРОСТОЕ', 'Выход при простое'])
def test_glossary_uses_project_specific_spelling(value):
    selector = AnalysisContextSelector(
        AnalysisContextPolicy(glossary=(('тайм-аут сеанса', value),))
    )
    decisions = []
    selector.select(
        source(1, 'Тайм-аут сеанса'), [source(2, 'Выход при простое')], decisions=decisions
    )
    assert decisions[0].reasons == ('Глоссарий · тайм-аут сеанса',)


def test_live_benchmark_records_only_metrics_and_supports_legacy_quotes(monkeypatch):
    import json
    from io import StringIO
    from types import SimpleNamespace

    from tracereq.application.analysis_timing import analysis_stage, record_generation
    from tracereq.infrastructure.opencode_transport import OpenCodeAnalysisConfig

    benchmark = run_path(str(Path(__file__).parents[1] / 'tools' / 'benchmark_analysis.py'))

    def analyze(self, request):
        for stage in ('analyzer', 'reviewer'):
            with analysis_stage(stage):
                record_generation('PRIVATE', 'PRIVATE', 100, (10, 5))
        relation = SimpleNamespace(requirement_id=1, kind='duplicate', quotes=['PRIVATE'])
        return SimpleNamespace(
            relations=[relation],
            summary='PRIVATE',
            changes=[],
            code_risks=[],
            jira_impacts=[],
            requirement_impacts=[],
        )

    for name in ('ReviewedRequirementAnalyzer', 'ReviewedChangeAnalyzer'):
        monkeypatch.setattr(benchmark[name], 'analyze', analyze)
    config = OpenCodeAnalysisConfig(base_url='http://localhost:4096')
    output = StringIO()
    benchmark['live'](config, 'retrieval', output, only=[1])
    benchmark['live'](config, 'changes', output)
    assert 'PRIVATE' not in output.getvalue()
    records = [json.loads(line) for line in output.getvalue().splitlines()]
    assert [r['id'] for r in records] == [1, 0]
    assert all(r['calls'] == {'context': 1, 'analyzer': 1, 'reviewer': 1} for r in records)
    summary = benchmark['summarize'](records)
    assert summary['hits']['duplicate'] == [1]
    assert summary['validated_relation_quotes'] == 1
    for kind in ('requirement', 'changes'):
        assert summary['tokens_per_report'][kind]['gateway']['median'] == 30
    legacy = dict(
        id=1,
        expected='duplicate',
        seconds=1,
        findings=[dict(requirement_id=1, kind='duplicate', quotes=['a', 'b'])],
    )
    assert benchmark['summarize']([legacy])['validated_relation_quotes'] == 2
