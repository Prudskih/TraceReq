"""Настройки Git и данные, разрешённые для анализа реализации."""

from dataclasses import dataclass, field
from enum import StrEnum
from urllib.parse import urlsplit

from tracereq.domain.errors import ApplicationError, InvalidInput


class GitUnavailable(ApplicationError):
    def __init__(self, message: str = 'Не удалось прочитать репозиторий Git по HTTPS.') -> None:
        super().__init__(message)


def validate_repository_url(url: str) -> None:
    try:
        parts = urlsplit(url)
        port = parts.port
        valid = (
            url.startswith('https://')
            and parts.hostname
            and not (parts.path in {'', '/'} or parts.path.startswith('//'))
            and (port is None or port > 0)
            and not set(url).intersection('\\?#')
            and not set(parts.netloc).intersection('@%')
            and not any(
                char.isspace()
                or ord(char) < 32
                or ord(char) == 127
                or 0xD800 <= ord(char) <= 0xDFFF
                for char in url
            )
        )
    except ValueError:
        valid = False
    if not valid:
        raise InvalidInput('Укажите HTTPS-адрес Git без учётных данных и параметров.')


def valid_branch(branch: str) -> bool:
    return (
        0 < len(branch.encode('utf-8', errors='surrogatepass')) <= 255
        and branch != '@'
        and not branch.startswith('-')
        and not branch.endswith('.')
        and '..' not in branch
        and '@{' not in branch
        and not any(
            ord(char) <= 32
            or ord(char) == 127
            or 0xD800 <= ord(char) <= 0xDFFF
            or char in '~^:?*[\\'
            for char in branch
        )
        and all(
            part and not part.startswith('.') and not part.endswith('.lock')
            for part in branch.split('/')
        )
    )


@dataclass(frozen=True, slots=True)
class GitRepositorySettings:
    id: int
    name: str
    url: str
    username: str
    encrypted_token: str | None = field(repr=False)


@dataclass(frozen=True, slots=True)
class GitBranches:
    default_branch: str | None
    branches: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class GitFile:
    path: str
    text: str


@dataclass(frozen=True, slots=True)
class GitSnapshot:
    branch: str | None
    files: tuple[GitFile, ...]


@dataclass(frozen=True, slots=True)
class CodeFragment:
    id: int
    repository_id: int
    path: str
    text: str


class GitContextStatus(StrEnum):
    NOT_CONNECTED = 'not_connected'
    SKIPPED = 'skipped'
    USED = 'used'
    UNAVAILABLE = 'unavailable'
    NO_MATCH = 'no_match'
    BUDGET_EXCLUDED = 'budget_excluded'


@dataclass(frozen=True, slots=True)
class GitRepositoryScope:
    repository_id: int
    name: str
    branch: str | None
    status: GitContextStatus
    fragment_count: int = 0


@dataclass(frozen=True, slots=True)
class GitAnalysisScope:
    status: GitContextStatus
    repositories: tuple[GitRepositoryScope, ...] = ()


class CodeRiskKind(StrEnum):
    IMPLEMENTATION_CONFLICT = 'implementation_conflict'
    COMPONENT_CHANGE = 'component_change'


@dataclass(frozen=True, slots=True)
class CodeRisk:
    kind: CodeRiskKind
    explanation: str
    fragment_ids: tuple[int, ...]


def validate_code_risks(fragments: tuple[CodeFragment, ...], risks: tuple[CodeRisk, ...]) -> None:
    allowed = {fragment.id for fragment in fragments}
    for risk in risks:
        cited = set(risk.fragment_ids)
        if (
            risk.kind not in set(CodeRiskKind)
            or not risk.explanation.strip()
            or not cited
            or not cited <= allowed
            or len(cited) != len(risk.fragment_ids)
        ):
            raise InvalidInput('Риск по реализации должен опираться на переданные фрагменты кода.')
