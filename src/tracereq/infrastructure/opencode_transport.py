"""Ограниченный транспорт разовой генерации OpenCode V2, без сессий и повторов."""

import asyncio
import json

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

from tracereq.application.analysis_deadline import remaining_analysis_time
from tracereq.application.analysis_timing import record_generation
from tracereq.domain.analysis import (
    DEFAULT_ANALYSIS_MODEL,
    AnalysisResultRejected,
    AnalysisTimedOut,
    AnalysisUnavailable,
)
from tracereq.infrastructure.opencode_prompt import OpenCodeRequestBudget, request_body

_TEXT_ROUTE = '/api/experimental/generate/text'
_LEGACY_TEXT_ROUTE = '/api/experimental/generate'
_AUTH_ERROR = 'OpenCode отклонил доступ. Проверьте OPENCODE_PASSWORD или OPENCODE_TOKEN.'
_MODEL_ERROR = 'Выбранная модель недоступна в OpenCode. Проверьте модель и вход в ChatGPT.'
_ROUTE_ERROR = 'API генерации OpenCode несовместим. Проверьте версию сервера OpenCode V2.'


class OpenCodeAnalysisConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra='forbid')

    base_url: str
    token: SecretStr = SecretStr('')
    password: SecretStr = SecretStr('')
    provider_id: str = 'openai'
    model: str = DEFAULT_ANALYSIS_MODEL
    timeout_seconds: float = Field(default=90, gt=0, le=300)
    max_input_bytes: int = Field(default=200_000, gt=0)
    max_preliminary_bytes: int = Field(default=32_000, gt=0)
    max_response_bytes: int = Field(default=1_000_000, gt=0)

    @property
    def request_budget(self) -> OpenCodeRequestBudget:
        return OpenCodeRequestBudget(
            self.provider_id, self.model, self.max_input_bytes, self.max_preliminary_bytes
        )

    @field_validator('base_url')
    @classmethod
    def validate_base_url(cls, value: str) -> str:
        if not value:
            return value
        try:
            url = httpx.URL(value)
        except httpx.InvalidURL:
            raise ValueError('Некорректный HTTP(S) URL OpenCode') from None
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


class _Usage(BaseModel):
    model_config = ConfigDict(strict=True)
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)


class _TextData(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    text: str
    usage: _Usage | None = None


class _TextResponse(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    data: _TextData


class OpenCodeTextGenerator:
    def __init__(
        self, config: OpenCodeAnalysisConfig, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self._config, self._transport = config, transport

    def _client(self, timeout: float) -> httpx.AsyncClient:
        token = self._config.token.get_secret_value()
        password = self._config.password.get_secret_value()
        return httpx.AsyncClient(
            transport=self._transport,
            timeout=httpx.Timeout(timeout, connect=min(5, timeout)),
            headers={'Authorization': f'Bearer {token}'} if token else {},
            auth=httpx.BasicAuth('opencode', password) if password and not token else None,
            follow_redirects=False,
            trust_env=False,
        )

    def check_connection(self) -> None:
        try:
            asyncio.run(self._check_connection())
        except (TimeoutError, httpx.TimeoutException):
            raise AnalysisTimedOut('Время проверки подключения к OpenCode истекло.') from None
        except httpx.HTTPError:
            raise AnalysisUnavailable(
                'OpenCode недоступен. Проверьте адрес и запуск сервера.'
            ) from None

    async def _check_connection(self) -> None:
        async with asyncio.timeout(5), self._client(5) as client:
            for path in ('/api/info', '/api/model'):
                async with client.stream('GET', self._config.base_url + path) as response:
                    if response.status_code in (401, 403):
                        raise AnalysisUnavailable(_AUTH_ERROR)
                    if response.status_code in (408, 504):
                        raise AnalysisTimedOut('Время проверки подключения к OpenCode истекло.')
                    if response.status_code >= 500:
                        raise AnalysisUnavailable('Сервер OpenCode временно недоступен.')
                    if response.status_code != 200 or not self._is_json(response):
                        raise AnalysisUnavailable(
                            'API OpenCode несовместим. Проверьте адрес и версию сервера OpenCode V2.'
                        )
                    if path == '/api/model':
                        await self._check_models(response)

    async def _check_models(self, response: httpx.Response) -> None:
        try:
            payload = json.loads(await self._read(response, self._config.max_response_bytes))
            models = payload.get('data') if isinstance(payload, dict) else None
            if not isinstance(models, list):
                raise ValueError()
        except (ValueError, AnalysisResultRejected):
            raise AnalysisUnavailable('OpenCode вернул несовместимый список моделей.') from None
        if not any(
            isinstance(item, dict)
            and item.get('providerID') == self._config.provider_id
            and item.get('modelID', item.get('id')) == self._config.model
            and item.get('enabled', True) is True
            for item in models
        ):
            raise AnalysisUnavailable(_MODEL_ERROR)

    def generate(self, prompt: str) -> str:
        config = self._config
        if not config.base_url or not config.model.strip() or not config.provider_id.strip():
            raise AnalysisUnavailable('Настройте локальный OpenCode и модель анализа.')
        body = request_body(config.provider_id, config.model, prompt)
        if len(body) > config.max_input_bytes:
            raise AnalysisUnavailable('Контекст превышает бюджет запроса ИИ.')
        try:
            result = asyncio.run(self._generate(body))
            usage = result.usage
            counts = (usage.input_tokens, usage.output_tokens) if usage else None
            record_generation(prompt, result.text, len(body), counts)
            return result.text
        except (TimeoutError, httpx.TimeoutException):
            raise AnalysisTimedOut(
                'Время ожидания ответа OpenCode истекло. Повторите запуск.'
            ) from None
        except httpx.HTTPError:
            raise AnalysisUnavailable(
                'OpenCode недоступен. Проверьте адрес и запуск сервера.'
            ) from None
        except ValueError:
            raise AnalysisResultRejected('OpenCode вернул некорректный ответ генерации.') from None

    async def _generate(self, body: bytes) -> _TextData:
        config = self._config
        remaining = remaining_analysis_time()
        timeout = (
            min(config.timeout_seconds, remaining)
            if remaining is not None
            else config.timeout_seconds
        )
        async with asyncio.timeout(timeout), self._client(timeout) as client:
            for path in (_TEXT_ROUTE, _LEGACY_TEXT_ROUTE):
                remaining_analysis_time()
                async with client.stream(
                    'POST',
                    config.base_url + path,
                    content=body,
                    headers={'Content-Type': 'application/json'},
                ) as response:
                    if (
                        path == _TEXT_ROUTE
                        and response.status_code == 404
                        and 'content-type' not in response.headers
                        and await anext(response.aiter_bytes(chunk_size=1), None) is None
                    ):
                        continue
                    if response.status_code != 200:
                        raise await self._generation_error(response)
                    if 'content-type' in response.headers and not self._is_json(response):
                        raise AnalysisUnavailable(_ROUTE_ERROR)
                    data = await self._read(response, config.max_response_bytes)
                    return _TextResponse.model_validate_json(data).data
        raise AnalysisUnavailable(_ROUTE_ERROR)

    @staticmethod
    def _is_json(response: httpx.Response) -> bool:
        return (
            response.headers.get('Content-Type', '').partition(';')[0].lower() == 'application/json'
        )

    @staticmethod
    async def _read(response: httpx.Response, max_bytes: int) -> bytearray:
        content = bytearray()
        async for chunk in response.aiter_bytes():
            remaining_analysis_time()
            if len(content) + len(chunk) > max_bytes:
                raise AnalysisResultRejected('Ответ OpenCode превышает допустимый размер.')
            content.extend(chunk)
        return content

    async def _generation_error(self, response: httpx.Response) -> AnalysisUnavailable:
        status = response.status_code
        if status in (401, 403):
            return AnalysisUnavailable(_AUTH_ERROR)
        if status in (408, 504):
            return AnalysisTimedOut('Время ожидания ответа OpenCode истекло. Повторите запуск.')
        if status in (404, 422) and self._is_json(response):
            try:
                payload = json.loads(await self._read(response, 8192))
                if isinstance(payload, dict) and payload.get('_tag') in (
                    'ProviderNotFoundError',
                    'ModelNotFoundError',
                    'UnsupportedModelError',
                ):
                    return AnalysisUnavailable(_MODEL_ERROR)
            except (ValueError, AnalysisResultRejected):
                pass
        if status in (400, 404, 405, 415, 422) or response.is_redirect:
            return AnalysisUnavailable(_ROUTE_ERROR)
        if status == 429:
            return AnalysisUnavailable('OpenCode отклонил запрос из-за лимита. Повторите позже.')
        return AnalysisUnavailable('OpenCode не выполнил запрос. Проверьте вход в ChatGPT и лимит.')
