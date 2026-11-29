"""Контракт Responses API проверяется локальным HTTP-транспортом без оплаты."""

import json
from dataclasses import replace

import httpx
import pytest
from pydantic import SecretStr

from tracereq.domain.analysis import (
    AnalysisInput,
    AnalysisResultRejected,
    AnalysisSource,
    AnalysisUnavailable,
    QualityCriterion,
    RequirementFacts,
)
from tracereq.domain.errors import InvalidInput
from tracereq.infrastructure.openai_analysis import (
    OpenAIAnalysisConfig,
    OpenAIRequirementAnalyzer,
)

REQUEST = AnalysisInput(
    AnalysisSource(1, 10, 100, 'Отчёт', 'Экспорт в CSV.'),
    (),
    RequirementFacts(True, True, False, False),
)


def report():
    return {
        'assessments': [
            {
                'criterion': criterion.value,
                'status': 'insufficient_data',
                'explanation': 'Нужны уточнения.',
                'quotes': [],
                'recommendation': None,
            }
            for criterion in QualityCriterion
        ],
        'relations': [],
        'suggested_text': None,
    }


def envelope(value=None):
    return {
        'status': 'completed',
        'output': [
            {'type': 'reasoning', 'summary': []},
            {
                'type': 'message',
                'role': 'assistant',
                'status': 'completed',
                'content': [{'type': 'output_text', 'text': json.dumps(value or report())}],
            },
        ],
    }


def setup_adapter(handler, **overrides):
    config = OpenAIAnalysisConfig(
        **{'api_key': SecretStr('test-secret'), 'model': 'configured-model', **overrides}
    )
    return OpenAIRequirementAnalyzer(config, httpx.MockTransport(handler))


def test_request_and_structured_schema_contract():
    calls = []

    def handler(request):
        calls.append(request)
        assert str(request.url) == 'https://api.openai.com/v1/responses'
        assert request.method == 'POST'
        assert request.headers['Authorization'] == 'Bearer test-secret'
        body = json.loads(request.content)
        assert body['model'] == 'configured-model'
        assert body['store'] is False
        assert body['max_output_tokens'] == 8192
        assert 'tools' not in body and 'previous_response_id' not in body
        source = json.loads(body['input'][0]['content'][0]['text'])
        assert source['target']['description'] == REQUEST.target.description
        assert 'test-secret' not in body['input'][0]['content'][0]['text']
        format_ = body['text']['format']
        assert format_['type'] == 'json_schema' and format_['strict'] is True
        schema = format_['schema']
        for node in [schema, *schema['$defs'].values()]:
            if node.get('type') == 'object':
                assert node['additionalProperties'] is False
                assert set(node['required']) == set(node['properties'])
        return httpx.Response(200, json=envelope())

    result = setup_adapter(handler).analyze(REQUEST)
    assert len(result.assessments) == 9
    assert len(calls) == 1


def test_selected_model_is_default_without_exposing_key_in_config_repr():
    config = OpenAIAnalysisConfig(api_key=SecretStr('test-secret'))
    assert config.model == 'gpt-6.2-sol'
    assert 'test-secret' not in repr(config)


@pytest.mark.parametrize('overrides', [{'api_key': SecretStr('')}, {'model': ' '}])
def test_missing_configuration_never_calls_api(overrides):
    def unexpected(request):
        pytest.fail('Unexpected network request')

    with pytest.raises(AnalysisUnavailable):
        setup_adapter(unexpected, **overrides).analyze(REQUEST)


def test_oversized_context_is_rejected_without_truncation_or_call():
    with pytest.raises(AnalysisUnavailable):
        setup_adapter(lambda r: pytest.fail('Unexpected request'), max_input_bytes=1).analyze(
            REQUEST
        )


def test_foreign_project_never_reaches_api():
    request = replace(REQUEST, context=(replace(REQUEST.target, project_id=2),))
    with pytest.raises(InvalidInput):
        setup_adapter(lambda r: pytest.fail('Unexpected request')).analyze(request)


@pytest.mark.parametrize('status', [302, 401, 403, 429, 500, 503])
def test_http_failure_is_safe_and_not_retried(status):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(status, text='private-provider-body test-secret')

    with pytest.raises(AnalysisUnavailable) as caught:
        setup_adapter(handler).analyze(REQUEST)
    assert len(calls) == 1
    assert 'private-provider-body' not in str(caught.value)
    assert 'test-secret' not in str(caught.value)


def test_timeout_is_not_retried():
    calls = []

    def handler(request):
        calls.append(request)
        raise httpx.ReadTimeout('private', request=request)

    with pytest.raises(AnalysisUnavailable):
        setup_adapter(handler).analyze(REQUEST)
    assert len(calls) == 1


@pytest.mark.parametrize('status', ['incomplete', 'failed', 'in_progress'])
def test_incomplete_answer_is_never_success(status):
    body = envelope()
    body['status'] = status
    with pytest.raises(AnalysisResultRejected):
        setup_adapter(lambda r: httpx.Response(200, json=body)).analyze(REQUEST)


@pytest.mark.parametrize(
    'body',
    [
        None,
        {'status': 'completed', 'output': []},
        {'status': 'completed', 'output_text': '{}'},
        {'status': 'completed', 'output': [{'type': 'function_call'}]},
    ],
)
def test_invalid_envelope(body):
    with pytest.raises(AnalysisResultRejected):
        setup_adapter(lambda r: httpx.Response(200, json=body)).analyze(REQUEST)


@pytest.mark.parametrize('kind', ['refusal', 'broken_json', 'extra', 'duplicate', 'quote', 'type'])
def test_untrusted_model_output_is_rejected(kind):
    value = report()
    if kind == 'extra':
        value['secret'] = 'unexpected'
    if kind == 'duplicate':
        value['assessments'][0] = value['assessments'][1]
    if kind == 'quote':
        value['assessments'][0]['quotes'] = [
            {'requirement_id': 10, 'revision_id': 100, 'field': 'description', 'text': 'Выдумка'}
        ]
    if kind == 'type':
        value['assessments'][0]['quotes'] = [
            {'requirement_id': '10', 'revision_id': 100, 'field': 'title', 'text': 'Отчёт'}
        ]
    body = envelope(value)
    if kind == 'refusal':
        body['output'][1]['content'] = [{'type': 'refusal', 'refusal': 'Нет'}]
    if kind == 'broken_json':
        body['output'][1]['content'][0]['text'] = '{'
    with pytest.raises(AnalysisResultRejected):
        setup_adapter(lambda r: httpx.Response(200, json=body)).analyze(REQUEST)
