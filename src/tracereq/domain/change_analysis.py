"""Сравнение редакций и потенциальное влияние с проверяемыми источниками."""

from dataclasses import dataclass, replace
from enum import StrEnum

from tracereq.domain.analysis import (
    AnalysisContextScope,
    AnalysisQuote,
    AnalysisSource,
    AnalysisStatus,
    validate_analysis_quotes,
)
from tracereq.domain.errors import InvalidInput
from tracereq.domain.git import CodeFragment, CodeRisk, GitAnalysisScope, validate_code_risks


class ChangedField(StrEnum):
    TITLE = 'title'
    DESCRIPTION = 'description'
    TYPE = 'requirement_type'
    PRIORITY = 'priority'
    STATUS = 'status'
    SOURCES = 'sources'


@dataclass(frozen=True, slots=True)
class ChangeRevision:
    source: AnalysisSource
    requirement_type: str
    priority: str
    status: str
    source_user_ids: tuple[int, ...]
    legacy_source: str = ''
    requirement_type_id: int | None = None
    priority_id: int | None = None
    status_id: int | None = None

    def value(self, field: ChangedField) -> object:
        if field in {ChangedField.TITLE, ChangedField.DESCRIPTION}:
            return getattr(self.source, field.value)
        if field == ChangedField.SOURCES:
            return (self.source_user_ids, self.legacy_source)
        return (getattr(self, field.value), getattr(self, field.value + '_id'))


@dataclass(frozen=True, slots=True)
class ChangeJiraIssue:
    # This is an allowlist: no description, URLs, internal IDs, contacts or credentials.
    key: str
    summary: str | None
    status: str | None


@dataclass(frozen=True, slots=True)
class ChangeJiraContext:
    connected: bool = False
    issues: tuple[ChangeJiraIssue, ...] = ()
    # Application metadata for showing the selection scope in the final report.
    total_count: int | None = None


@dataclass(frozen=True, slots=True)
class ChangeAnalysisInput:
    baseline: ChangeRevision
    proposed: ChangeRevision
    context: tuple[AnalysisSource, ...]
    context_scope: AnalysisContextScope
    jira: ChangeJiraContext = ChangeJiraContext()
    code: tuple[CodeFragment, ...] = ()

    @property
    def changed_fields(self) -> tuple[ChangedField, ...]:
        return tuple(
            field
            for field in ChangedField
            if self.baseline.value(field) != self.proposed.value(field)
        )

    @property
    def sources(self) -> tuple[AnalysisSource, ...]:
        return (self.baseline.source, self.proposed.source, *self.context)


@dataclass(frozen=True, slots=True)
class SemanticChange:
    field: ChangedField
    explanation: str


@dataclass(frozen=True, slots=True)
class RequirementChangeImpact:
    requirement_id: int
    revision_id: int
    status: AnalysisStatus
    explanation: str
    quotes: tuple[AnalysisQuote, ...]


@dataclass(frozen=True, slots=True)
class JiraChangeQuote:
    key: str
    field: str
    text: str


@dataclass(frozen=True, slots=True)
class JiraChangeImpact:
    key: str
    status: AnalysisStatus
    explanation: str
    requirement_quotes: tuple[AnalysisQuote, ...]
    jira_quotes: tuple[JiraChangeQuote, ...]


@dataclass(frozen=True, slots=True)
class ChangeAnalysisReport:
    summary: str
    changes: tuple[SemanticChange, ...]
    requirement_impacts: tuple[RequirementChangeImpact, ...]
    jira_impacts: tuple[JiraChangeImpact, ...]
    recommendations: tuple[str, ...]
    # Populated by the application, never by the model.
    context_scope: AnalysisContextScope | None = None
    baseline_revision_id: int | None = None
    proposed_revision_id: int | None = None
    jira: ChangeJiraContext = ChangeJiraContext()
    code_risks: tuple[CodeRisk, ...] = ()
    git: GitAnalysisScope | None = None


def validate_change_input(request: ChangeAnalysisInput) -> None:
    before, after = request.baseline.source, request.proposed.source
    if before.requirement_id != after.requirement_id or before.revision_id == after.revision_id:
        raise InvalidInput('Нужны две разные редакции одного требования')
    if any(source.requirement_id == after.requirement_id for source in request.context):
        raise InvalidInput('Контекст влияния должен содержать другие требования')
    validate_analysis_quotes(after.project_id, request.sources, ())
    keys = [issue.key for issue in request.jira.issues]
    if len(set(keys)) != len(keys) or any(not key.strip() for key in keys):
        raise InvalidInput('Некорректный набор привязанных задач Jira')
    if not request.jira.connected and keys:
        raise InvalidInput('Задачи Jira переданы без подключения')


def validate_change_report(request: ChangeAnalysisInput, report: ChangeAnalysisReport) -> None:
    validate_code_risks(request.code, report.code_risks)
    if not report.summary.strip() or any(not text.strip() for text in report.recommendations):
        raise InvalidInput('Отчёт должен содержать объяснение')
    fields = [item.field for item in report.changes]
    if len(fields) != len(request.changed_fields) or set(fields) != set(request.changed_fields):
        raise InvalidInput('Изменённые поля не соответствуют фактическому сравнению редакций')
    if any(not item.explanation.strip() for item in report.changes):
        raise InvalidInput('Изменение должно содержать объяснение')
    expected = {(s.requirement_id, s.revision_id) for s in request.context}
    actual = [(item.requirement_id, item.revision_id) for item in report.requirement_impacts]
    if len(actual) != len(expected) or set(actual) != expected:
        raise InvalidInput('Нужно оценить каждую переданную редакцию контекста ровно один раз')
    before, after = request.baseline.source, request.proposed.source
    change_keys = {
        (before.requirement_id, before.revision_id),
        (after.requirement_id, after.revision_id),
    }
    quotes: list[AnalysisQuote] = []
    for item in report.requirement_impacts:
        _assessment(item.status, item.explanation)
        if item.status == AnalysisStatus.POTENTIAL_PROBLEM:
            cited = {(q.requirement_id, q.revision_id) for q in item.quotes}
            if not change_keys | {(item.requirement_id, item.revision_id)} <= cited:
                raise InvalidInput(
                    'Влияние требует цитат обеих редакций и затрагиваемого требования'
                )
        quotes.extend(item.quotes)
    issues = {issue.key: issue for issue in request.jira.issues}
    if len(report.jira_impacts) != len(issues) or {i.key for i in report.jira_impacts} != set(
        issues
    ):
        raise InvalidInput('Нужно оценить каждую переданную задачу Jira ровно один раз')
    for impact in report.jira_impacts:
        _assessment(impact.status, impact.explanation)
        issue = issues[impact.key]
        if issue.summary is None and impact.status != AnalysisStatus.INSUFFICIENT_DATA:
            raise InvalidInput('Недоступная задача Jira не позволяет оценить влияние')
        if impact.status == AnalysisStatus.POTENTIAL_PROBLEM:
            cited = {(q.requirement_id, q.revision_id) for q in impact.requirement_quotes}
            if not change_keys <= cited or not impact.jira_quotes:
                raise InvalidInput('Влияние на Jira требует цитат изменения и задачи')
        quotes.extend(impact.requirement_quotes)
        for quote in impact.jira_quotes:
            value = getattr(issue, quote.field) if quote.field in {'summary', 'status'} else None
            if (
                quote.key != impact.key
                or not isinstance(value, str)
                or not quote.text.strip()
                or quote.text not in value
            ):
                raise InvalidInput('Цитата Jira отсутствует в разрешённых данных задачи')
    if not request.changed_fields and (
        report.code_risks
        or any(i.status == AnalysisStatus.POTENTIAL_PROBLEM for i in report.requirement_impacts)
        or any(i.status == AnalysisStatus.POTENTIAL_PROBLEM for i in report.jira_impacts)
    ):
        raise InvalidInput('Нет изменений, которыми можно обосновать влияние')
    validate_analysis_quotes(after.project_id, request.sources, quotes)


def _assessment(status: AnalysisStatus, explanation: str) -> None:
    if status not in set(AnalysisStatus) or not explanation.strip():
        raise InvalidInput('Оценка влияния должна содержать допустимый статус и объяснение')


def finalize_change_report(
    request: ChangeAnalysisInput, report: ChangeAnalysisReport
) -> ChangeAnalysisReport:
    return replace(
        report,
        context_scope=request.context_scope,
        baseline_revision_id=request.baseline.source.revision_id,
        proposed_revision_id=request.proposed.source.revision_id,
        jira=request.jira,
    )
