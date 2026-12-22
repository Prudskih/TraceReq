"""Настройки читаются при создании приложения, а не при импорте модулей."""

from pathlib import Path
from secrets import token_urlsafe

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


def default_instance_dir() -> Path:
    source_root = Path(__file__).resolve().parents[2]
    base = source_root if (source_root / 'pyproject.toml').is_file() else Path.cwd()
    return base / 'instance'


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file='.env', env_file_encoding='utf-8', extra='ignore')

    database_url: str = 'sqlite:///requirements_trace.db'
    instance_dir: Path = Field(default_factory=default_instance_dir)
    host: str = '127.0.0.1'
    port: int = Field(default=5000, ge=1, le=65535)
    keycloak_issuer: str = 'http://localhost:8080/realms/tracereq'
    keycloak_internal_issuer: str | None = None
    oidc_client_id: str = 'tracereq-web'
    oidc_client_secret: SecretStr = SecretStr('')
    public_app_url: str = 'http://localhost:5000'
    oauth_cookie_secret: SecretStr = Field(default_factory=lambda: SecretStr(token_urlsafe(48)))
    session_max_age: int = Field(default=43200, gt=0)
    session_idle_timeout: int = Field(default=3600, gt=0)
    redis_url: SecretStr = SecretStr('redis://127.0.0.1:6379/0')
    cookie_secure: bool = False
    jira_client_id: str = ''
    jira_client_secret: SecretStr = SecretStr('')
    jira_token_key: SecretStr = SecretStr('')
    git_token_key: SecretStr = SecretStr('')
    opencode_base_url: str = ''
    opencode_token: SecretStr = SecretStr('')
    opencode_password: SecretStr = SecretStr('')
    analysis_timeout_seconds: float = Field(default=90, gt=0, le=300)
    analysis_context_limit: int = Field(default=20, ge=1, le=100)
    analysis_context_max_bytes: int = Field(default=100_000, ge=1000, le=150_000)
    analysis_request_max_bytes: int = Field(default=200_000, gt=0)
    analysis_preliminary_max_bytes: int = Field(default=32_000, gt=0)
    analysis_jira_limit: int = Field(default=20, ge=0, le=100)
    analysis_git_timeout_seconds: float = Field(default=12, gt=0, le=60)
