"""Факты и проверяемые цитаты анализа требований, независимо от сервиса ИИ."""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from enum import StrEnum

from tracereq.domain.errors import ApplicationError, InvalidInput
from tracereq.domain.git import CodeFragment, CodeRisk, GitAnalysisScope, validate_code_risks

DEFAULT_ANALYSIS_MODEL = 'gpt-6.2-sol'


class QualityCriterion(StrEnum):
    ATOMICITY = 'atomicity'
    COMPLETENESS = 'completeness'
    UNAMBIGUITY = 'unambiguity'
    CONSISTENCY = 'consistency'
    VERIFIABILITY = 'verifiability'
    PRIORITIZATION = 'prioritization'
    TRACEABILITY = 'traceability'
    UNDERSTANDABILITY = 'understandability'
    MODIFIABILITY = 'modifiability'


class AnalysisStatus(StrEnum):
    NO_PROBLEM = 'no_problem'
    POTENTIAL_PROBLEM = 'potential_problem'
    INSUFFICIENT_DATA = 'insufficient_data'


class RelationKind(StrEnum):
    CONTRADICTION = 'contradiction'
    DUPLICATE = 'duplicate'
    OVERLAP = 'overlap'


class AnalysisResultRejected(ApplicationError):
    """Внешний результат нельзя показывать как проверенный анализ."""


class AnalysisUnavailable(ApplicationError):
    """Внешний анализ недоступен; обычная работа с требованиями продолжается."""


class AnalysisTimedOut(AnalysisUnavailable):
    def __init__(self, message: str = 'Время ожидания анализа истекло. Повторите запуск.') -> None:
        super().__init__(message)


@dataclass(frozen=True, slots=True)
class AnalysisConfiguration:
    project_id: int
    enabled: bool = False
    model: str = DEFAULT_ANALYSIS_MODEL
    context_limit: int | None = None
    context_max_bytes: int | None = None
    glossary: tuple[tuple[str, ...], ...] = ()


@dataclass(frozen=True, slots=True)
class AnalysisSource:
    """Точная редакция, загруженная приложением для данного анализа."""

    project_id: int
    requirement_id: int
    revision_id: int
    title: str
    description: str


@dataclass(frozen=True, slots=True)
class AnalysisQuote:
    requirement_id: int
    revision_id: int
    field: str
    text: str


@dataclass(frozen=True, slots=True)
class RequirementFacts:
    """Проверяемое наличие метаданных, без оценки обоснованности их назначения."""

    has_identifier: bool
    has_priority: bool
    has_requirement_links: bool
    has_jira_links: bool

    @property
    def has_traceability(self) -> bool:
        return self.has_identifier and (self.has_requirement_links or self.has_jira_links)


@dataclass(frozen=True, slots=True)
class AnalysisContextScope:
    eligible_count: int
    matching_count: int
    selected_count: int
    selection_limit: int
    source_byte_limit: int
    method: str = 'links_ids_stems_glossary'

    @property
    def is_complete(self) -> bool:
        return self.eligible_count == self.selected_count


@dataclass(frozen=True, slots=True)
class AnalysisInput:
    target: AnalysisSource
    context: tuple[AnalysisSource, ...]
    facts: RequirementFacts
    context_scope: AnalysisContextScope | None = None
    code: tuple[CodeFragment, ...] = ()

    @property
    def sources(self) -> tuple[AnalysisSource, ...]:
        return (self.target, *self.context)


@dataclass(frozen=True, slots=True)
class CriterionAssessment:
    criterion: QualityCriterion
    status: AnalysisStatus
    explanation: str
    quotes: tuple[AnalysisQuote, ...] = ()
    recommendation: str | None = None


@dataclass(frozen=True, slots=True)
class RelatedFinding:
    kind: RelationKind
    requirement_id: int
    revision_id: int
    explanation: str
    quotes: tuple[AnalysisQuote, ...]


@dataclass(frozen=True, slots=True)
class AnalysisReport:
    assessments: tuple[CriterionAssessment, ...]
    relations: tuple[RelatedFinding, ...] = ()
    suggested_text: str | None = None
    context_scope: AnalysisContextScope | None = None
    code_risks: tuple[CodeRisk, ...] = ()
    git: GitAnalysisScope | None = None


def validate_analysis_quotes(
    project_id: int,
    sources: Sequence[AnalysisSource],
    quotes: Sequence[AnalysisQuote],
) -> None:
    """Проверить происхождение цитат; их смысловая достоверность не доказывается.

    Разрешены две редакции одного требования для сравнения изменения.
    Ссылка должна указывать конкретную редакцию, а не изменяемую проекцию.
    """
    index: dict[tuple[int, int], AnalysisSource] = {}
    for source in sources:
        if source.project_id != project_id:
            raise InvalidInput('Контекст анализа содержит требование другого проекта')
        key = (source.requirement_id, source.revision_id)
        if key in index and index[key] != source:
            raise InvalidInput('Одна редакция представлена разным содержимым')
        index[key] = source

    for quote in quotes:
        quoted_source = index.get((quote.requirement_id, quote.revision_id))
        if quoted_source is None:
            raise InvalidInput('Цитата ссылается на редакцию вне контекста анализа')
        if quote.field not in {'title', 'description'}:
            raise InvalidInput('Цитата ссылается на неподдерживаемое поле требования')
        if not quote.text.strip() or quote.text not in getattr(quoted_source, quote.field):
            raise InvalidInput('Цитата не найдена в указанной редакции требования')


def validate_analysis_report(request: AnalysisInput, report: AnalysisReport) -> None:
    """Проверить комплектность и источники; семантическая проверка остаётся отдельной."""
    validate_code_risks(request.code, report.code_risks)
    criteria = [item.criterion for item in report.assessments]
    if len(criteria) != len(QualityCriterion) or set(criteria) != set(QualityCriterion):
        raise InvalidInput('Нужна ровно одна оценка каждого из девяти критериев')
    target = (request.target.requirement_id, request.target.revision_id)
    quotes: list[AnalysisQuote] = []
    for assessment in report.assessments:
        if assessment.status not in set(AnalysisStatus):
            raise InvalidInput('Неизвестный результат оценки критерия')
        if not assessment.explanation.strip():
            raise InvalidInput('Оценка критерия должна содержать объяснение')
        if assessment.status == AnalysisStatus.POTENTIAL_PROBLEM:
            # Missing metadata cannot be quoted from title/description.
            formal = assessment.criterion in {
                QualityCriterion.PRIORITIZATION,
                QualityCriterion.TRACEABILITY,
            }
            if not formal and not assessment.quotes:
                raise InvalidInput('Потенциальная проблема должна ссылаться на фрагмент')
            if assessment.criterion in {
                QualityCriterion.ATOMICITY,
                QualityCriterion.COMPLETENESS,
                QualityCriterion.UNAMBIGUITY,
                QualityCriterion.VERIFIABILITY,
                QualityCriterion.UNDERSTANDABILITY,
            } and not any((q.requirement_id, q.revision_id) == target for q in assessment.quotes):
                raise InvalidInput('Замечание к тексту требует цитаты из выбранной редакции')
        quotes.extend(assessment.quotes)

    context_keys = {(source.requirement_id, source.revision_id) for source in request.context}
    for finding in report.relations:
        if finding.kind not in set(RelationKind):
            raise InvalidInput('Неизвестный вид связи в результате анализа')
        related = (finding.requirement_id, finding.revision_id)
        if finding.requirement_id == request.target.requirement_id or related not in context_keys:
            raise InvalidInput('Связанное требование отсутствует в контексте сравнения')
        if not finding.explanation.strip():
            raise InvalidInput('Связь требований должна содержать объяснение')
        cited = {(quote.requirement_id, quote.revision_id) for quote in finding.quotes}
        if {target, related} != cited:
            raise InvalidInput('Связь требований должна подтверждаться фрагментами обеих сторон')
        quotes.extend(finding.quotes)
    validate_analysis_quotes(request.target.project_id, request.sources, quotes)


def apply_formal_facts(request: AnalysisInput, report: AnalysisReport) -> AnalysisReport:
    """Применить факты приложения и ограничения охвата независимо от мнения модели."""
    facts = request.facts
    priority = CriterionAssessment(
        QualityCriterion.PRIORITIZATION,
        AnalysisStatus.NO_PROBLEM if facts.has_priority else AnalysisStatus.POTENTIAL_PROBLEM,
        'Приоритет указан.' if facts.has_priority else 'Приоритет не указан.',
        recommendation=None if facts.has_priority else 'Укажите приоритет требования.',
    )
    traceability = CriterionAssessment(
        QualityCriterion.TRACEABILITY,
        AnalysisStatus.NO_PROBLEM if facts.has_traceability else AnalysisStatus.POTENTIAL_PROBLEM,
        (
            'У требования есть идентификатор и связь с требованием или задачей Jira.'
            if facts.has_traceability
            else 'Не подтверждено наличие идентификатора и хотя бы одной связи.'
        ),
        recommendation=(
            None
            if facts.has_traceability
            else 'Проверьте идентификатор и укажите существующие связи требования.'
        ),
    )
    assessments = list(report.assessments)
    if not request.context:
        assessments = [
            CriterionAssessment(
                item.criterion,
                AnalysisStatus.INSUFFICIENT_DATA,
                'Для проверки согласованности нет других редакций в контексте.',
                recommendation='Проверьте действующие редакции, связи и ограничения отбора.',
            )
            if item.criterion == QualityCriterion.CONSISTENCY
            and item.status == AnalysisStatus.NO_PROBLEM
            else item
            for item in assessments
        ]
    if request.context_scope is not None and not request.context_scope.is_complete:
        assessments = [
            CriterionAssessment(
                item.criterion,
                AnalysisStatus.INSUFFICIENT_DATA,
                'Передана только часть действующих требований проекта; '
                'модифицируемость всего набора не подтверждена.',
                recommendation='Проверьте зависимости за пределами выбранного контекста.',
            )
            if item.criterion == QualityCriterion.MODIFIABILITY
            and item.status == AnalysisStatus.NO_PROBLEM
            else item
            for item in assessments
        ]
    return replace(
        report,
        context_scope=request.context_scope,
        assessments=tuple(
            priority
            if item.criterion == QualityCriterion.PRIORITIZATION
            else traceability
            if item.criterion == QualityCriterion.TRACEABILITY
            else item
            for item in assessments
        ),
    )
