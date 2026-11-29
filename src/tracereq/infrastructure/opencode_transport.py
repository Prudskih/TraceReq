"""Ограниченный транспорт разовой генерации OpenCode V2, без сессий и повторов."""

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

from tracereq.domain.analysis import (
    DEFAULT_ANALYSIS_MODEL,
    AnalysisResultRejected,
    AnalysisUnavailable,
)

_TEXT_ROUTE = '/api/experimental/generate/text'
_LEGACY_TEXT_ROUTE = '/api/experimental/generate'


class OpenCodeAnalysisConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra='forbid')

    base_url: str
    token: SecretStr = SecretStr('')
    password: SecretStr = SecretStr('')
    provider_id: str = 'openai'
    model: str = DEFAULT_ANALYSIS_MODEL
    timeout_seconds: float = Field(default=90, gt=0, le=300)
    max_input_bytes: int = Field(default=200_000, gt=0)
    max_response_bytes: int = Field(default=1_000_000, gt=0)

    @field_validator('base_url')
    @classmethod
    def validate_base_url(cls, value: str) -> str:
        if not value:
            return value
        url = httpx.URL(value)
        if (
            url.scheme not in {'http', 'https'}
            or not url.host
            or url.userinfo
            or url.query
            or url.fragment
            or url.path not in {'', '/'}
        ):
            raise ValueError('Нужен базовый HTTP(S) URL OpenCode без пути и учётных данных')
        return value.rstrip('/')


class _TextData(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    text: str


class _TextResponse(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    data: _TextData


class OpenCodeTextGenerator:
    def __init__(
        self, config: OpenCodeAnalysisConfig, transport: httpx.BaseTransport | None = None
    ) -> None:
        self._config, self._transport = config, transport

    def _client(self, timeout: float) -> httpx.Client:
        token = self._config.token.get_secret_value()
        password = self._config.password.get_secret_value()
        return httpx.Client(
            transport=self._transport,
            timeout=httpx.Timeout(timeout, connect=5),
            headers={'Authorization': f'Bearer {token}'} if token else {},
            auth=httpx.BasicAuth('opencode', password) if password and not token else None,
            follow_redirects=False,
            trust_env=False,
        )

    def check_connection(self) -> None:
        try:
            with (
                self._client(5) as client,
                client.stream('GET', self._config.base_url + '/api/info') as response,
            ):
                if response.status_code in (401, 403):
                    raise AnalysisUnavailable(
                        'OpenCode отклонил доступ. Проверьте OPENCODE_PASSWORD или OPENCODE_TOKEN.'
                    )
                content_type = response.headers.get('Content-Type', '').partition(';')[0].lower()
                if response.status_code != 200 or content_type != 'application/json':
                    raise AnalysisUnavailable('Проверьте адрес и версию сервера OpenCode V2.')
        except httpx.HTTPError:
            raise AnalysisUnavailable(
                'OpenCode недоступен. Проверьте адрес и запуск сервера.'
            ) from None

    def generate(self, prompt: str) -> str:
        config = self._config
        if not config.base_url or not config.model.strip() or not config.provider_id.strip():
            raise AnalysisUnavailable('Настройте локальный OpenCode и модель анализа.')
        if len(prompt.encode('utf-8')) > config.max_input_bytes:
            raise AnalysisUnavailable('Контекст превышает предел запроса. Сократите его.')
        body = {'model': {'providerID': config.provider_id, 'id': config.model}, 'prompt': prompt}
        try:
            with self._client(config.timeout_seconds) as client:
                for path in (_TEXT_ROUTE, _LEGACY_TEXT_ROUTE):
                    with client.stream('POST', config.base_url + path, json=body) as response:
                        # Older OpenCode V2 serves only the alias. Its router returns an
                        # empty 404, while provider and model errors carry JSON.
                        if (
                            path == _TEXT_ROUTE
                            and response.status_code == 404
                            and 'content-type' not in response.headers
                            and next(response.iter_bytes(chunk_size=1), None) is None
                        ):
                            continue
                        response.raise_for_status()
                        chunks = bytearray()
                        for chunk in response.iter_bytes():
                            chunks.extend(chunk)
                            if len(chunks) > config.max_response_bytes:
                                raise AnalysisResultRejected(
                                    'Ответ OpenCode превышает допустимый размер.'
                                )
                        return _TextResponse.model_validate_json(chunks).data.text
        except httpx.HTTPError:
            raise AnalysisUnavailable(
                'OpenCode недоступен или отклонил запрос. Проверьте вход ChatGPT и лимит подписки.'
            ) from None
        except ValueError:
            raise AnalysisResultRejected('OpenCode вернул некорректный ответ генерации.') from None
        raise AnalysisUnavailable('Маршрут генерации текста OpenCode недоступен.')
