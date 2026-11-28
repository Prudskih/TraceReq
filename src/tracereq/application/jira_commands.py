"""Входные команды подключения и привязки Jira."""

import re

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ConnectJira(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    site_url: str = Field(max_length=300)
    project_key: str = Field(min_length=1, max_length=100, pattern=r'^[A-Z][A-Z0-9_]*$')

    @field_validator('site_url')
    @classmethod
    def valid_site(cls, value: str) -> str:
        value = value.lower().rstrip('/')
        if (
            re.fullmatch(r'https://[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.atlassian\.net', value)
            is None
        ):
            raise ValueError('Укажите HTTPS-адрес сайта Jira Cloud без пути, порта и параметров')
        return value


class LinkJiraIssue(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    issue_key: str = Field(max_length=100, pattern=r'^[A-Z][A-Z0-9_]*-[0-9]+$')
