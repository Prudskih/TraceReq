"""Ограничения выборки, приоритет связей и честный охват анализа."""

import json
import weakref
from dataclasses import asdict, replace

import pytest

from tracereq.application.analysis_context import AnalysisContextPolicy, AnalysisContextSelector
from tracereq.domain.analysis import (
    AnalysisInput,
    AnalysisReport,
    AnalysisSource,
    AnalysisStatus,
    AnalysisUnavailable,
    CriterionAssessment,
    QualityCriterion,
    RequirementFacts,
    apply_formal_facts,
)
from tracereq.domain.errors import InvalidInput

TARGET = AnalysisSource(1, 1, 10, 'Экспорт отчёта', 'CSV UTF-8')


def source(id, title='Экспорт отчёта', description='CSV UTF-8'):
    return AnalysisSource(1, id, id * 10, title, description)


def test_explicit_links_rank_before_word_matches_and_unrelated_text_is_excluded():
    candidates = [
        source(2),
        source(3, 'Резервирование', 'Архив'),
        source(4, 'Доставка', 'Курьер'),
        source(5),
    ]
    context, scope = AnalysisContextSelector(AnalysisContextPolicy(2)).select(
        TARGET, iter(candidates), frozenset({3})
    )
    assert [item.requirement_id for item in context] == [3, 2]
    assert (scope.eligible_count, scope.matching_count, scope.selected_count) == (4, 3, 2)
    assert scope.is_complete is False


def test_equal_rank_is_deterministic_regardless_of_database_order():
    selector = AnalysisContextSelector(AnalysisContextPolicy(2))
    candidates = [source(4), source(2), source(3)]
    assert selector.select(TARGET, candidates) == selector.select(TARGET, reversed(candidates))
    assert [s.requirement_id for s in selector.select(TARGET, candidates)[0]] == [2, 3]


def test_utf8_source_budget_keeps_whole_sources_and_never_truncates_quotes():
    related = source(2, description='CSV ' + 'Ё' * 500)
    size = sum(
        len(json.dumps(asdict(item), ensure_ascii=False).encode('utf-8'))
        for item in (TARGET, related)
    )
    selector = AnalysisContextSelector(AnalysisContextPolicy(max_source_bytes=size))
    context, scope = selector.select(TARGET, [related])
    assert context == (related,) and scope.is_complete
    context, scope = AnalysisContextSelector(
        AnalysisContextPolicy(max_source_bytes=size - 1)
    ).select(TARGET, [related])
    assert context == () and not scope.is_complete


def test_ranked_selection_skips_a_candidate_that_does_not_fit_and_fills_the_limit():
    first, second, third = [
        source(i, description='x' * size) for i, size in ((2, 300), (3, 200), (4, 100))
    ]
    budget = sum(
        len(json.dumps(asdict(item), ensure_ascii=False).encode('utf-8'))
        for item in (TARGET, first, third)
    )
    selector = AnalysisContextSelector(AnalysisContextPolicy(2, budget))
    candidates = [third, second, first]
    links = frozenset(item.requirement_id for item in candidates)
    context, scope = selector.select(TARGET, candidates, links)
    assert context == (first, third)
    assert (scope.eligible_count, scope.matching_count, scope.selected_count) == (3, 3, 2)

    def fits(context, scope):
        assert len(context) == scope.selected_count
        return second not in context

    assert selector.select(TARGET, candidates, links, fits=fits)[0] == (first, third)


def test_huge_target_is_rejected_without_reading_candidates():
    def candidates():
        pytest.fail('Oversized target must fail before scanning the project')
        yield source(2)

    with pytest.raises(AnalysisUnavailable):
        AnalysisContextSelector(AnalysisContextPolicy(max_source_bytes=10)).select(
            TARGET, candidates()
        )


def test_stopwords_and_target_itself_do_not_create_false_context():
    context, scope = AnalysisContextSelector(AnalysisContextPolicy()).select(
        replace(TARGET, title='Система должна быть', description=''),
        [TARGET, source(2, 'Система должна быть', '')],
    )
    assert not context
    assert scope.eligible_count == 1 and scope.matching_count == 0


def test_foreign_candidate_fails_even_if_it_has_no_matching_words():
    with pytest.raises(InvalidInput):
        AnalysisContextSelector(AnalysisContextPolicy()).select(
            TARGET, [replace(source(2, 'Доставка', 'Курьер'), project_id=2)]
        )


def test_partial_context_cannot_prove_modifiability_of_the_whole_project():
    context, scope = AnalysisContextSelector(AnalysisContextPolicy(1)).select(
        TARGET, [source(2), source(3)]
    )
    request = AnalysisInput(TARGET, context, RequirementFacts(True, True, True, False), scope)
    report = AnalysisReport(
        tuple(
            CriterionAssessment(key, AnalysisStatus.NO_PROBLEM, 'Всё проверено')
            for key in QualityCriterion
        )
    )
    result = apply_formal_facts(request, report)
    item = next(a for a in result.assessments if a.criterion == QualityCriterion.MODIFIABILITY)
    assert item.status == AnalysisStatus.INSUFFICIENT_DATA
    assert result.context_scope == scope


def test_empty_context_does_not_establish_consistency():
    request = AnalysisInput(TARGET, (), RequirementFacts(True, True, False, False))
    report = AnalysisReport(
        (CriterionAssessment(QualityCriterion.CONSISTENCY, AnalysisStatus.NO_PROBLEM, 'OK'),)
    )
    result = apply_formal_facts(request, report)
    assert result.assessments[0].status == AnalysisStatus.INSUFFICIENT_DATA


def test_streaming_candidates_are_bounded_by_count_and_report_total_scope():
    context, scope = AnalysisContextSelector(AnalysisContextPolicy(3)).select(
        TARGET, (source(id) for id in range(2, 10002))
    )
    assert [s.requirement_id for s in context] == [2, 3, 4]
    assert scope.eligible_count == 10000
    assert scope.selected_count == 3


@pytest.mark.parametrize('preview', [False, True])
def test_ranked_batches_release_descriptions_and_refill_after_rejections(preview):
    class Description(str):
        pass

    refs = []
    batches = []
    selector = AnalysisContextSelector(AnalysisContextPolicy(2, 1000))

    def candidates():
        for i in range(101, 1, -1):
            body = Description('CSV UTF-8' if i != 2 else 'CSV ' + 'Я' * 1000)
            refs.append(weakref.ref(body))
            yield source(i, description=body)

    def reload(ids):
        assert not any(ref() is not None for ref in refs)
        batches.append(ids)
        # Database result order does not determine source priority.
        return {key: source(key // 10) for key in reversed(ids)}

    def fits(context, scope):
        return not context or context[-1].requirement_id >= 44

    decisions = [] if preview else None
    selected, scope = selector.select(
        TARGET, candidates(), frozenset({2}), fits=fits, decisions=decisions, load_sources=reload
    )
    assert selected == (source(44), source(45))
    assert (scope.eligible_count, scope.matching_count, scope.selected_count) == (100, 100, 2)
    assert 1 < len(batches) < 5 and max(map(len, batches)) <= 32
    assert not any(20 in batch for batch in batches)
    if preview:
        assert [d.excluded_by for d in decisions] == (
            ['source_bytes'] + ['request_bytes'] * 41 + [None, None] + ['source_count'] * 56
        )
        assert decisions[0].title == source(2).title
        assert 'Связь требований' in decisions[0].reasons


@pytest.mark.parametrize('other', [None, replace(source(2), project_id=2), source(3)])
def test_inconsistent_reloaded_revision_is_rejected(other):
    with pytest.raises(InvalidInput, match='снимку'):
        AnalysisContextSelector(AnalysisContextPolicy()).select(
            TARGET, [source(2)], load_sources=lambda ids: {} if other is None else {20: other}
        )
