"""Контракт OpenCode V2 и окончательный отчёт проверяющего без живой модели."""

import json
from dataclasses import asdict, replace
from types import SimpleNamespace

import httpx
import pytest
from pydantic import SecretStr

from tracereq.application.analysis_pipeline import ReviewedRequirementAnalyzer
from tracereq.domain.analysis import (
    AnalysisInput,
    AnalysisReport,
    AnalysisResultRejected,
    AnalysisSource,
    AnalysisStatus,
    AnalysisUnavailable,
    CriterionAssessment,
    QualityCriterion,
    RequirementFacts,
)
from tracereq.domain.errors import InvalidInput
from tracereq.infrastructure.opencode_analysis import (
    OpenCodeAnalysisConfig,
    OpenCodeRequirementAnalyzer,
)
from tracereq.infrastructure.opencode_transport import OpenCodeTextGenerator

REQUEST = AnalysisInput(
    AnalysisSource(1, 10, 100, 'Отчёт', 'Экспорт в CSV.'),
    (),
    RequirementFacts(True, True, False, False),
)


def report(explanation='Нужны уточнения.'):
    return AnalysisReport(
        tuple(
            CriterionAssessment(key, AnalysisStatus.INSUFFICIENT_DATA, explanation)
            for key in QualityCriterion
        )
    )


def response(value=None):
    payload = asdict(value or report())
    payload.pop('context_scope')
    return {'data': {'text': json.dumps(payload, ensure_ascii=False)}}


def adapter(handler, **overrides):
    return OpenCodeRequirementAnalyzer(
        OpenCodeAnalysisConfig(**{'base_url': 'http://127.0.0.1:4096', **overrides}),
        httpx.MockTransport(handler),
    )


def test_two_stateless_calls_with_final_report_from_reviewer():
    calls = []

    def handler(request):
        body = json.loads(request.content)
        calls.append(body)
        assert str(request.url) == 'http://127.0.0.1:4096/api/experimental/generate/text'
        assert set(body) == {'model', 'prompt'}
        assert body['model'] == {'id': 'gpt-6.2-sol', 'providerID': 'openai'}
        assert request.headers['Authorization'] == 'Bearer local-token'
        assert 'Экспорт в CSV.' in body['prompt']
        if len(calls) == 1:
            assert 'preliminary_report' not in body['prompt']
            result = report('Первый вывод')
        else:
            assert 'preliminary_report' in body['prompt']
            assert 'Первый вывод' in body['prompt']
            assert 'отдельный проверяющий' in body['prompt']
            result = report('Итог проверяющего')
        return httpx.Response(200, json=response(result))

    provider = adapter(handler, token=SecretStr('local-token'))
    result = ReviewedRequirementAnalyzer(provider, provider).analyze(REQUEST)
    assert len(calls) == 2
    assert result.assessments[0].explanation == 'Итог проверяющего'
    assert (
        next(a for a in result.assessments if a.criterion == QualityCriterion.PRIORITIZATION).status
        == AnalysisStatus.NO_PROBLEM
    )


@pytest.mark.parametrize('status', [302, 401, 403, 404, 422, 429, 500, 503])
def test_safe_failure_without_retry_redirect_or_fallback(status):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(status, text='private body local-token')

    with pytest.raises(AnalysisUnavailable) as caught:
        adapter(handler).analyze(REQUEST)
    assert len(calls) == 1
    assert 'private body' not in str(caught.value)
    assert 'local-token' not in str(caught.value)


@pytest.mark.parametrize(
    'status,content_type,error',
    [
        (200, 'application/json', None),
        (200, 'text/html', 'OpenCode V2'),
        (401, 'application/json', 'OPENCODE_PASSWORD'),
        (302, 'text/html', 'OpenCode V2'),
    ],
)
def test_connection_check_uses_server_info_without_generation(status, content_type, error):
    def handler(request):
        assert request.method == 'GET'
        assert request.url.path == '/api/info'
        assert request.headers['Authorization'] == 'Bearer local-token'
        assert not request.content
        return httpx.Response(status, headers={'Content-Type': content_type})

    config = OpenCodeAnalysisConfig(base_url='http://opencode.test', token=SecretStr('local-token'))
    gateway = OpenCodeTextGenerator(config, httpx.MockTransport(handler))
    if error:
        with pytest.raises(AnalysisUnavailable, match=error):
            gateway.check_connection()
    else:
        gateway.check_connection()


def test_standalone_server_password_is_used_for_check_and_generation():
    def handler(request):
        assert request.headers['Authorization'] == 'Basic b3BlbmNvZGU6dGVzdC1wYXNzd29yZA=='
        return httpx.Response(200, json={'data': {'text': 'result'}})

    config = OpenCodeAnalysisConfig(base_url='http://opencode.test', password='test-password')
    gateway = OpenCodeTextGenerator(config, httpx.MockTransport(handler))
    gateway.check_connection()
    assert gateway.generate('prompt') == 'result'


def test_generation_uses_legacy_route_only_after_empty_route_not_found():
    requests = []

    def handler(request):
        requests.append(request)
        if request.url.path.endswith('/text'):
            return httpx.Response(404)
        return httpx.Response(200, json={'data': {'text': 'result'}})

    config = OpenCodeAnalysisConfig(base_url='http://opencode.test')
    gateway = OpenCodeTextGenerator(config, httpx.MockTransport(handler))
    assert gateway.generate('prompt') == 'result'
    assert [request.url.path for request in requests] == [
        '/api/experimental/generate/text',
        '/api/experimental/generate',
    ]
    assert requests[0].content == requests[1].content


def test_model_cannot_forge_context_scope_in_its_output():
    body = response()
    payload = json.loads(body['data']['text'])
    payload['context_scope'] = {'eligible_count': 1, 'selected_count': 1}
    body['data']['text'] = json.dumps(payload)
    with pytest.raises(AnalysisResultRejected):
        adapter(lambda r: httpx.Response(200, json=body)).analyze(REQUEST)


def test_timeout_is_not_retried():
    def handler(request):
        raise httpx.ReadTimeout('private', request=request)

    with pytest.raises(AnalysisUnavailable):
        adapter(handler).analyze(REQUEST)


@pytest.mark.parametrize(
    'body',
    [
        None,
        {},
        {'text': '{}'},
        {'data': {'text': 'Нет'}},
        {'data': {'text': '{}'}},
        {'data': {'text': '```json\n{}\n```'}},
    ],
)
def test_invalid_response_is_rejected(body):
    with pytest.raises(AnalysisResultRejected):
        adapter(lambda r: httpx.Response(200, json=body)).analyze(REQUEST)


def test_oversized_response_is_rejected():
    with pytest.raises(AnalysisResultRejected):
        adapter(lambda r: httpx.Response(200, json=response()), max_response_bytes=10).analyze(
            REQUEST
        )


@pytest.mark.parametrize('overrides', [{'base_url': ''}, {'model': ''}, {'max_input_bytes': 1}])
def test_missing_config_or_large_input_never_reaches_gateway(overrides):
    with pytest.raises(AnalysisUnavailable):
        adapter(lambda r: pytest.fail('Unexpected request'), **overrides).analyze(REQUEST)


def test_foreign_material_never_reaches_gateway():
    request = replace(REQUEST, context=(replace(REQUEST.target, project_id=2),))
    with pytest.raises(InvalidInput):
        adapter(lambda r: pytest.fail('Unexpected request')).analyze(request)


@pytest.mark.parametrize(
    'url',
    [
        'file:///tmp/api',
        'http://user:pass@localhost:4096',
        'http://localhost:4096/api',
        'http://localhost:4096?token=secret',
    ],
)
def test_invalid_gateway_url_is_rejected(url):
    with pytest.raises(ValueError):
        OpenCodeAnalysisConfig(base_url=url)


def test_invalid_preliminary_report_never_reaches_reviewer():
    reviewer = SimpleNamespace(review=lambda *args: pytest.fail('Unexpected reviewer call'))
    analyzer = SimpleNamespace(analyze=lambda request: AnalysisReport(()))
    with pytest.raises(AnalysisResultRejected):
        ReviewedRequirementAnalyzer(analyzer, reviewer).analyze(REQUEST)


def test_reviewer_failure_never_returns_preliminary_result():
    def fail(*args):
        raise AnalysisUnavailable('Reviewer failed')

    analyzer = SimpleNamespace(analyze=lambda request: report())
    with pytest.raises(AnalysisUnavailable):
        ReviewedRequirementAnalyzer(analyzer, SimpleNamespace(review=fail)).analyze(REQUEST)


def test_incomplete_final_report_is_rejected():
    analyzer = SimpleNamespace(analyze=lambda request: report())
    reviewer = SimpleNamespace(review=lambda *args: AnalysisReport(()))
    with pytest.raises(AnalysisResultRejected):
        ReviewedRequirementAnalyzer(analyzer, reviewer).analyze(REQUEST)
