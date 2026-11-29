"""Ошибочные цитаты не должны становиться доказательствами замечаний ИИ."""

from dataclasses import replace

import pytest

from tracereq.domain.analysis import (
    AnalysisQuote,
    AnalysisSource,
    RequirementFacts,
    validate_analysis_quotes,
)
from tracereq.domain.errors import InvalidInput

SOURCE = AnalysisSource(1, 10, 100, 'Выгрузка отчёта', 'Отчёт формируется за 10 секунд.')


def test_change_comparison_preserves_exact_revision_for_each_quote():
    proposed = replace(SOURCE, revision_id=101, description='Отчёт формируется за 5 секунд.')
    validate_analysis_quotes(
        1,
        (SOURCE, proposed),
        (
            AnalysisQuote(10, 100, 'description', '10 секунд'),
            AnalysisQuote(10, 101, 'description', '5 секунд'),
        ),
    )
    with pytest.raises(InvalidInput, match='не найдена'):
        validate_analysis_quotes(
            1, (SOURCE, proposed), (AnalysisQuote(10, 101, 'description', '10 секунд'),)
        )


@pytest.mark.parametrize(
    'quote',
    [
        AnalysisQuote(11, 100, 'description', '10 секунд'),
        AnalysisQuote(10, 999, 'description', '10 секунд'),
        AnalysisQuote(10, 100, '__dict__', '10 секунд'),
        AnalysisQuote(10, 100, 'description', ''),
        AnalysisQuote(10, 100, 'description', ' '),
        AnalysisQuote(10, 100, 'description', 'не более 10 секунд'),
        AnalysisQuote(10, 100, 'title', '10 секунд'),
    ],
)
def test_unprovided_references_and_invented_excerpts_are_rejected(quote):
    with pytest.raises(InvalidInput):
        validate_analysis_quotes(1, (SOURCE,), (quote,))


def test_context_from_another_project_is_rejected_even_without_quotes():
    with pytest.raises(InvalidInput, match='другого проекта'):
        validate_analysis_quotes(1, (replace(SOURCE, project_id=2),), ())


def test_conflicting_contents_for_one_revision_are_rejected():
    with pytest.raises(InvalidInput, match='разным содержимым'):
        validate_analysis_quotes(1, (SOURCE, replace(SOURCE, description='Другой текст')), ())


@pytest.mark.parametrize(
    'identifier,requirements,jira,expected',
    [
        (True, False, False, False),
        (True, True, False, True),
        (True, False, True, True),
        (False, True, True, False),
    ],
)
def test_traceability_requires_identifier_and_an_existing_relation(
    identifier, requirements, jira, expected
):
    facts = RequirementFacts(identifier, True, requirements, jira)
    assert facts.has_traceability is expected
