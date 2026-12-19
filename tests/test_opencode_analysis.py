"""Контракт OpenCode V2 и окончательный отчёт проверяющего без живой модели."""

import json
from dataclasses import asdict, replace
from time import monotonic
from types import SimpleNamespace

import httpx
import pytest
from pydantic import SecretStr

from tracereq.application.analysis_deadline import analysis_deadline
from tracereq.application.analysis_pipeline import ReviewedRequirementAnalyzer
from tracereq.application.analysis_timing import AnalysisTiming
from tracereq.domain.analysis import (
    AnalysisInput,
    AnalysisReport,
    AnalysisResultRejected,
    AnalysisSource,
    AnalysisStatus,
    AnalysisTimedOut,
    AnalysisUnavailable,
    CriterionAssessment,
    QualityCriterion,
    RequirementFacts,
)
from tracereq.domain.errors import InvalidInput
from tracereq.domain.git import CodeFragment
from tracereq.infrastructure.opencode_analysis import (
    OpenCodeAnalysisConfig,
    OpenCodeRequirementAnalyzer,
)
from tracereq.infrastructure.opencode_prompt import (
    PromptOptions,
    checked_report_data,
    prompt,
    prompt_options,
    request_body,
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
    payload.pop('git')
    payload.pop('context_scope')
    return {'data': {'text': json.dumps(payload, ensure_ascii=False)}}


def adapter(handler, **overrides):
    return OpenCodeRequirementAnalyzer(
        OpenCodeAnalysisConfig(**{'base_url': 'http://127.0.0.1:4096', **overrides}),
        httpx.MockTransport(handler),
    )


def test_gateway_usage_is_counted_separately_without_retaining_text():
    counts = iter([(100, 12), (125, 0)])

    def handler(request):
        incoming, outgoing = next(counts)
        body = response()
        body['data']['usage'] = {'input_tokens': incoming, 'output_tokens': outgoing}
        return httpx.Response(200, json=body)

    provider = adapter(handler)
    timing = AnalysisTiming()
    with timing.collect():
        ReviewedRequirementAnalyzer(provider, provider).analyze(REQUEST)
    usage = timing.snapshot()['usage']
    assert [(item['input_tokens'], item['output_tokens']) for item in usage.values()] == [
        (100, 12),
        (125, 0),
    ]
    assert all(item['method'] == 'gateway' for item in usage.values())
    assert usage['analyzer']['output_bytes'] == len(response()['data']['text'].encode())
    assert 'Экспорт' not in json.dumps(usage, ensure_ascii=False)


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
        assert request.headers['Authorization'] == 'Bearer local-token'
        assert not request.content
        if request.url.path == '/api/model' and error is None:
            return httpx.Response(
                200, json={'data': [{'providerID': 'openai', 'modelID': 'gpt-6.2-sol'}]}
            )
        assert request.url.path == '/api/info'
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
        if request.url.path == '/api/model':
            return httpx.Response(
                200, json={'data': [{'providerID': 'openai', 'modelID': 'gpt-6.2-sol'}]}
            )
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

    with pytest.raises(AnalysisTimedOut, match='ожидания ответа OpenCode'):
        adapter(handler).analyze(REQUEST)


@pytest.mark.parametrize(
    'status,body,expected',
    [
        (401, {'message': 'SECRET'}, 'OPENCODE_PASSWORD'),
        (404, {'_tag': 'ModelNotFoundError', 'message': 'SECRET'}, 'модель недоступна'),
        (422, {'_tag': 'UnsupportedModelError', 'message': 'SECRET'}, 'модель недоступна'),
        (404, {'message': 'SECRET'}, 'несовместим'),
        (504, {'message': 'SECRET'}, 'ожидания ответа OpenCode'),
    ],
)
def test_generation_diagnostics_use_safe_error_categories(status, body, expected):
    with pytest.raises(AnalysisUnavailable, match=expected) as caught:
        adapter(lambda r: httpx.Response(status, json=body)).analyze(REQUEST)
    assert 'SECRET' not in str(caught.value)


def test_saved_model_must_be_present_and_enabled_in_server_catalog():
    def handler(request):
        if request.url.path == '/api/model':
            return httpx.Response(
                200,
                json={
                    'data': [
                        {'providerID': 'openai', 'modelID': 'selected', 'enabled': False},
                        {'providerID': 'other', 'modelID': 'selected', 'enabled': True},
                    ]
                },
            )
        return httpx.Response(200, json={})

    config = OpenCodeAnalysisConfig(base_url='http://opencode.test', model='selected')
    with pytest.raises(AnalysisUnavailable, match='модель недоступна'):
        OpenCodeTextGenerator(config, httpx.MockTransport(handler)).check_connection()


def test_deadline_expired_after_analysis_prevents_reviewer(monkeypatch):
    expires_at = monotonic() + 10

    def analyze(request):
        monkeypatch.setattr('tracereq.application.analysis_deadline.monotonic', lambda: expires_at)
        return report()

    analyzer = SimpleNamespace(analyze=analyze)
    reviewer = SimpleNamespace(review=lambda *args: pytest.fail('Unexpected reviewer call'))
    with analysis_deadline(expires_at), pytest.raises(AnalysisTimedOut):
        ReviewedRequirementAnalyzer(analyzer, reviewer).analyze(REQUEST)


def test_serialized_reviewer_budget_is_checked_before_analysis():
    request = replace(REQUEST, target=replace(REQUEST.target, description='Ё "\\\n' * 100))
    preliminary_limit = 6000
    reviewer = request_body('openai', 'gpt-6.2-sol', prompt(request, {}))
    limit = len(reviewer) - 2 + preliminary_limit
    calls = []

    def handler(request):
        calls.append(len(request.content))
        return httpx.Response(200, json=response(report('Вывод с "цитатой"\n')))

    too_small = adapter(handler, max_input_bytes=limit - 1, max_preliminary_bytes=preliminary_limit)
    with pytest.raises(AnalysisUnavailable, match='бюджет запроса'):
        too_small.analyze(request)
    assert calls == []
    gateway = adapter(handler, max_input_bytes=limit, max_preliminary_bytes=preliminary_limit)
    ReviewedRequirementAnalyzer(gateway, gateway).analyze(request)
    assert len(calls) == 2 and max(calls) <= limit


def test_preliminary_report_over_reserve_stops_before_reviewer():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, json=response(report('"' * 1000)))

    gateway = adapter(handler, max_preliminary_bytes=5000)
    with pytest.raises(AnalysisResultRejected, match='резерв для проверки'):
        ReviewedRequirementAnalyzer(gateway, gateway).analyze(REQUEST)
    assert len(calls) == 1


@pytest.mark.parametrize('code', [(), (CodeFragment(1, 1, 'export.py', 'export()'),)])
@pytest.mark.parametrize('options', [PromptOptions(), PromptOptions(True, True, True)])
def test_embedded_report_size_matches_actual_wire_delta(code, options):
    candidate = report('Ё "\\\n')
    request = replace(REQUEST, code=code)
    with prompt_options(options):
        before = request_body('openai', 'gpt-6.2-sol', prompt(request, {}))
        data = checked_report_data(candidate, 32_000, has_code=bool(code))
        after = request_body('openai', 'gpt-6.2-sol', prompt(request, data))
        limit = len(after) - (len(before) - 2)
        assert checked_report_data(candidate, limit, has_code=bool(code)) == data
        with pytest.raises(AnalysisResultRejected):
            checked_report_data(candidate, limit - 1, has_code=bool(code))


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
    provider = adapter(lambda r: pytest.fail('Unexpected request'))
    with pytest.raises(InvalidInput):
        ReviewedRequirementAnalyzer(provider, provider).analyze(request)


@pytest.mark.parametrize(
    'url',
    [
        'file:///tmp/api',
        'http://user:pass@localhost:4096',
        'http://localhost:4096/api',
        'http://localhost:4096?token=secret',
        'http://localhost:invalid-port',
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
