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
    session_max_age: int = Field(default=3600, gt=0)
    cookie_secure: bool = False
    jira_client_id: str = ''
    jira_client_secret: SecretStr = SecretStr('')
    jira_token_key: SecretStr = SecretStr('')
