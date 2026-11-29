"""Один вызов Responses API; без сохранения диалога и автоматических повторов."""

import json
from dataclasses import asdict

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError

from tracereq.domain.analysis import (
    AnalysisInput,
    AnalysisReport,
    AnalysisResultRejected,
    AnalysisUnavailable,
    validate_analysis_quotes,
    validate_analysis_report,
)
from tracereq.domain.errors import InvalidInput
from tracereq.infrastructure.analysis_format import ANALYSIS_INSTRUCTIONS, ReportPayload


class OpenAIAnalysisConfig(BaseModel):
    """Выбранная модель и пределы запроса; они не заменяют денежный бюджет."""

    model_config = ConfigDict(frozen=True, extra='forbid')
    api_key: SecretStr
    model: str = 'gpt-6.2-sol'
    max_output_tokens: int = Field(default=8192, ge=256, le=32768)
    max_input_bytes: int = Field(default=200_000, gt=0)
    timeout_seconds: float = Field(default=90, gt=0, le=300)


class OpenAIRequirementAnalyzer:
    def __init__(
        self, config: OpenAIAnalysisConfig, transport: httpx.BaseTransport | None = None
    ) -> None:
        self._config = config
        self._transport = transport

    def analyze(self, request: AnalysisInput) -> AnalysisReport:
        config = self._config
        key = config.api_key.get_secret_value().strip()
        if not key or not config.model.strip():
            raise AnalysisUnavailable('Настройте ключ OpenAI API и явно выберите модель.')
        # Reject foreign sources before any network transfer, even outside AnalysisService.
        validate_analysis_quotes(request.target.project_id, request.sources, ())
        content = json.dumps(asdict(request), ensure_ascii=False)
        if len(content.encode('utf-8')) > config.max_input_bytes:
            raise AnalysisUnavailable('Контекст превышает предел запроса. Сократите его.')
        body = {
            'model': config.model,
            'store': False,
            'max_output_tokens': config.max_output_tokens,
            'instructions': ANALYSIS_INSTRUCTIONS,
            'input': [{'role': 'user', 'content': [{'type': 'input_text', 'text': content}]}],
            'text': {
                'format': {
                    'type': 'json_schema',
                    'name': 'requirement_analysis',
                    'strict': True,
                    'schema': ReportPayload.model_json_schema(),
                }
            },
        }
        try:
            with httpx.Client(
                transport=self._transport,
                timeout=httpx.Timeout(config.timeout_seconds, connect=5),
                follow_redirects=False,
                trust_env=False,
            ) as client:
                response = client.post(
                    'https://api.openai.com/v1/responses',
                    headers={'Authorization': f'Bearer {key}', 'Accept': 'application/json'},
                    json=body,
                )
                response.raise_for_status()
        except httpx.HTTPError:
            # Neither request content nor provider error bodies belong in user errors.
            raise AnalysisUnavailable('OpenAI API недоступен. Можно повторить анализ.') from None
        try:
            text = _response_text(response.json())
            report = ReportPayload.model_validate_json(text, strict=True).to_domain()
            validate_analysis_report(request, report)
            return report
        except (ValueError, KeyError, TypeError, ValidationError, InvalidInput):
            raise AnalysisResultRejected(
                'Ответ OpenAI неполон или не прошёл проверку структуры и источников.'
            ) from None


def _response_text(payload: object) -> str:
    if not isinstance(payload, dict) or payload.get('status') != 'completed':
        raise ValueError('Response not completed')
    output = payload.get('output')
    if not isinstance(output, list):
        raise ValueError('Missing output')
    texts: list[str] = []
    for item in output:
        if not isinstance(item, dict):
            raise ValueError('Invalid output item')
        if item.get('type') == 'reasoning':
            continue
        if (
            item.get('type') != 'message'
            or item.get('role') != 'assistant'
            or item.get('status') != 'completed'
            or not isinstance(item.get('content'), list)
        ):
            raise ValueError('Unexpected output')
        for part in item['content']:
            if (
                not isinstance(part, dict)
                or part.get('type') != 'output_text'
                or not isinstance(part.get('text'), str)
            ):
                raise ValueError('Refused or unexpected content')
            texts.append(part['text'])
    if len(texts) != 1:
        raise ValueError('Expected one structured answer')
    return texts[0]
