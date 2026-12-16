"""Права, изоляция контекста и проверка отчёта без привязки к внешнему сервису."""

from dataclasses import replace
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from tracereq.application.analysis import AnalysisService
from tracereq.application.analysis_pipeline import ReviewedRequirementAnalyzer
from tracereq.application.authorization import AuthorizationService
from tracereq.domain.access import Membership, ProjectRole
from tracereq.domain.analysis import (
    AnalysisInput,
    AnalysisQuote,
    AnalysisReport,
    AnalysisResultRejected,
    AnalysisSource,
    AnalysisStatus,
    AnalysisUnavailable,
    CriterionAssessment,
    QualityCriterion,
    RelatedFinding,
    RelationKind,
    RequirementFacts,
    validate_analysis_report,
)
from tracereq.domain.errors import Forbidden, InvalidInput, NotFound
from tracereq.domain.identity import LoginSession, Principal, User

TARGET = AnalysisSource(1, 10, 100, 'Выгрузка отчёта', 'Отчёт формируется за 10 секунд.')
RELATED = AnalysisSource(1, 20, 200, 'Скорость отчётов', 'Отчёты формируются за 5 секунд.')
REQUEST = AnalysisInput(TARGET, (RELATED,), RequirementFacts(True, True, True, False))
TARGET_QUOTE = AnalysisQuote(10, 100, 'description', '10 секунд')
RELATED_QUOTE = AnalysisQuote(20, 200, 'description', '5 секунд')


def report():
    return AnalysisReport(
        tuple(
            CriterionAssessment(key, AnalysisStatus.NO_PROBLEM, 'Объяснение')
            for key in QualityCriterion
        )
    )


def assessment(result, criterion):
    return next(item for item in result.assessments if item.criterion == criterion)


@pytest.mark.parametrize(
    'criterion',
    [
        QualityCriterion.ATOMICITY,
        QualityCriterion.COMPLETENESS,
        QualityCriterion.UNAMBIGUITY,
        QualityCriterion.VERIFIABILITY,
        QualityCriterion.UNDERSTANDABILITY,
    ],
)
def test_text_problem_requires_exact_quote_from_the_selected_revision(criterion):
    result = report()
    invalid = CriterionAssessment(
        criterion, AnalysisStatus.POTENTIAL_PROBLEM, 'Объяснение', (RELATED_QUOTE,)
    )
    other = tuple(item for item in result.assessments if item.criterion != criterion)
    with pytest.raises(InvalidInput, match='выбранной редакции'):
        validate_analysis_report(REQUEST, replace(result, assessments=(*other, invalid)))
    valid = replace(invalid, quotes=(TARGET_QUOTE, RELATED_QUOTE))
    validate_analysis_report(REQUEST, replace(result, assessments=(*other, valid)))


def environment(*, roles=frozenset({ProjectRole.ANALYST}), admin=False, outsider=False):
    events = []
    membership = None if outsider else Membership(1, 7, roles)
    uow = SimpleNamespace(
        projects=SimpleNamespace(get=lambda project_id: object() if project_id == 1 else None),
        memberships=SimpleNamespace(
            get=lambda project_id, user_id: membership if project_id == 1 else None
        ),
        rollback=lambda: events.append('release_authorization'),
    )
    principal = Principal(
        User(7, 'issuer', 'subject', 'analyst'),
        LoginSession('digest', 7, 'csrf', datetime.now() + timedelta(hours=1), admin),
    )
    context = SimpleNamespace(value=REQUEST)
    analyzer = SimpleNamespace(value=report(), failure=None)

    def load(*args):
        assert events == ['release_authorization']
        events.append('load_context')
        return context.value

    def analyze(request):
        assert events[-1] == 'load_context'
        events.append('analyze')
        if analyzer.failure:
            raise analyzer.failure
        return analyzer.value

    service = AnalysisService(
        uow,
        AuthorizationService(uow, principal),
        SimpleNamespace(load=load),
        ReviewedRequirementAnalyzer(
            SimpleNamespace(analyze=analyze),
            SimpleNamespace(review=lambda request, candidate: analyzer.value),
        ),
    )
    return SimpleNamespace(service=service, context=context, analyzer=analyzer, events=events)


@pytest.mark.parametrize('role', list(ProjectRole))
def test_only_analytical_roles_can_call_the_analyzer(role):
    f = environment(roles=frozenset({role}))
    if role in {ProjectRole.ANALYST, ProjectRole.LEAD_ANALYST}:
        assert len(f.service.analyze(1, 10, 100).assessments) == 9
    else:
        with pytest.raises(Forbidden):
            f.service.analyze(1, 10, 100)
        assert f.events == []


def test_system_admin_has_access_without_a_project_role():
    f = environment(admin=True, outsider=True)
    assert len(f.service.analyze(1, 10, 100).assessments) == 9


def test_outsider_cannot_load_or_send_any_context():
    f = environment(outsider=True)
    with pytest.raises(NotFound):
        f.service.analyze(1, 10, 100)
    assert f.events == []


@pytest.mark.parametrize(
    'context',
    [
        replace(REQUEST, target=replace(TARGET, requirement_id=11)),
        replace(REQUEST, target=replace(TARGET, revision_id=101)),
        replace(REQUEST, context=(replace(RELATED, project_id=2),)),
    ],
)
def test_invalid_context_never_reaches_analyzer(context):
    f = environment()
    f.context.value = context
    with pytest.raises(InvalidInput):
        f.service.analyze(1, 10, 100)
    assert 'analyze' not in f.events


def test_invented_evidence_is_not_returned_as_a_report():
    f = environment()
    changed = replace(
        assessment(f.analyzer.value, QualityCriterion.COMPLETENESS),
        status=AnalysisStatus.POTENTIAL_PROBLEM,
        quotes=(replace(TARGET_QUOTE, text='2 секунды'),),
    )
    f.analyzer.value = replace(
        f.analyzer.value,
        assessments=tuple(
            changed if item.criterion == changed.criterion else item
            for item in f.analyzer.value.assessments
        ),
    )
    with pytest.raises(AnalysisResultRejected):
        f.service.analyze(1, 10, 100)


def test_model_failure_is_not_replaced_with_a_successful_report():
    f = environment()
    f.analyzer.failure = AnalysisUnavailable('Сервис недоступен')
    with pytest.raises(AnalysisUnavailable):
        f.service.analyze(1, 10, 100)
    assert f.events == ['release_authorization', 'load_context', 'analyze']


@pytest.mark.parametrize('kind', list(RelationKind))
def test_cross_requirement_findings_require_exact_quotes_of_both_sides(kind):
    finding = RelatedFinding(
        kind, 20, 200, 'Разные ограничения времени', (TARGET_QUOTE, RELATED_QUOTE)
    )
    validate_analysis_report(REQUEST, replace(report(), relations=(finding,)))
    third = replace(RELATED, requirement_id=30, revision_id=300)
    extra = replace(RELATED_QUOTE, requirement_id=30, revision_id=300)
    with pytest.raises(InvalidInput):
        validate_analysis_report(
            replace(REQUEST, context=(RELATED, third)),
            replace(report(), relations=(replace(finding, quotes=(*finding.quotes, extra)),)),
        )
    with pytest.raises(InvalidInput):
        validate_analysis_report(
            REQUEST, replace(report(), relations=(replace(finding, quotes=(TARGET_QUOTE,)),))
        )


@pytest.mark.parametrize(
    'result',
    [
        replace(report(), assessments=report().assessments[:-1]),
        replace(report(), assessments=(report().assessments[0],) * 9),
        replace(
            report(),
            assessments=(
                replace(report().assessments[0], explanation=' '),
                *report().assessments[1:],
            ),
        ),
        replace(
            report(),
            assessments=(
                replace(report().assessments[0], status='unknown'),
                *report().assessments[1:],
            ),
        ),
        replace(
            report(),
            assessments=(
                replace(report().assessments[0], status=AnalysisStatus.POTENTIAL_PROBLEM),
                *report().assessments[1:],
            ),
        ),
        replace(
            report(),
            relations=(
                RelatedFinding(
                    RelationKind.CONTRADICTION, 999, 200, 'Конфликт', (TARGET_QUOTE, RELATED_QUOTE)
                ),
            ),
        ),
        replace(
            report(),
            relations=(
                RelatedFinding('unknown', 20, 200, 'Конфликт', (TARGET_QUOTE, RELATED_QUOTE)),
            ),
        ),
    ],
)
def test_incomplete_or_unsupported_reports_are_rejected(result):
    with pytest.raises(InvalidInput):
        validate_analysis_report(REQUEST, result)


@pytest.mark.parametrize('priority,linked', [(True, True), (False, False)])
def test_formal_criteria_use_application_facts_over_model_opinion(priority, linked):
    f = environment()
    f.context.value = replace(REQUEST, facts=RequirementFacts(True, priority, linked, False))
    wrong = AnalysisStatus.POTENTIAL_PROBLEM if priority else AnalysisStatus.NO_PROBLEM
    f.analyzer.value = replace(
        f.analyzer.value,
        assessments=tuple(
            replace(item, status=wrong, explanation='Неподтверждённое мнение')
            if item.criterion in {QualityCriterion.PRIORITIZATION, QualityCriterion.TRACEABILITY}
            else item
            for item in f.analyzer.value.assessments
        ),
    )
    result = f.service.analyze(1, 10, 100)
    expected = AnalysisStatus.NO_PROBLEM if priority else AnalysisStatus.POTENTIAL_PROBLEM
    for criterion in (QualityCriterion.PRIORITIZATION, QualityCriterion.TRACEABILITY):
        assert assessment(result, criterion).status == expected
        assert assessment(result, criterion).explanation != 'Неподтверждённое мнение'
