"""Подмена адаптеров анализа при создании приложения."""

from contextlib import contextmanager
from threading import Event, get_ident
from unittest.mock import Mock, call

import pytest

from tracereq.application.analysis_deadline import remaining_analysis_time
from tracereq.domain.analysis import AnalysisReport
from tracereq.domain.change_analysis import ChangeAnalysisReport
from tracereq.infrastructure.persistence.analysis import SqlAlchemyAnalysisContextReader
from tracereq.infrastructure.persistence.models import RequirementRow
from tracereq.infrastructure.persistence.uow import SqlAlchemyUnitOfWork
from tracereq.settings import Settings
from tracereq.web.app import create_app


@pytest.fixture
def adapters():
    adapters = Mock()
    adapters.analysis.return_value.analyze.return_value = AnalysisReport((), suggested_text='Текст')
    adapters.changes.return_value.analyze.return_value = ChangeAnalysisReport(
        'Итог', (), (), (), ()
    )
    adapters.budget.return_value.return_value = True
    return adapters


@pytest.fixture
def app(adapters):
    @contextmanager
    def worker():
        assert remaining_analysis_time() is not None
        adapters.opened(get_ident())
        try:
            with SqlAlchemyUnitOfWork(application.state.session_factory) as uow:
                yield uow
        finally:
            adapters.closed(get_ident())

    def context(policy, fits):
        assert remaining_analysis_time() is not None
        assert fits is adapters.budget.return_value
        adapters.context(policy.max_requirements, get_ident())
        return SqlAlchemyAnalysisContextReader(application.state.session_factory, policy, fits)

    application = create_app(
        Settings(_env_file=None, database_url='sqlite:///:memory:'),
        analysis_factory=adapters.analysis,
        change_analysis_factory=adapters.changes,
        analysis_uow_factory=worker,
        analysis_context_factory=context,
        analysis_budget_factory=adapters.budget,
    )
    return application


@pytest.fixture
def revision_url(app, client, project, requirement_factory):
    prefix = f'/api/projects/{project["id"]}'
    requirement_id = requirement_factory()['id']
    url = f'{prefix}/requirements/{requirement_id}'
    proposal = client.get(f'{url}/proposals').json()[0]
    head = proposal['head_revision_id']
    revision = client.put(
        f'{url}/proposals/{proposal["id"]}',
        json={'title': 'Новая версия', 'expected_revision_id': head},
    ).json()
    with app.state.session_factory.begin() as session:
        session.get(RequirementRow, requirement_id).active_revision_id = head
    response = client.put(
        prefix + '/analysis-settings',
        json={'enabled': True, 'model': 'test-model', 'context_limit': 3},
    )
    assert response.status_code == 200, response.text
    return f'{url}/revisions/{revision["id"]}'


def test_preview_and_both_scenarios_use_injected_factories(client, revision_url, adapters):
    assert client.get(revision_url + '/analysis-preview').status_code == 200
    adapters.opened.assert_not_called()
    adapters.analysis.assert_not_called()
    adapters.changes.assert_not_called()

    assert client.post(revision_url + '/analysis').json()['suggested_text'] == 'Текст'
    assert client.post(revision_url + '/change-analysis').json()['summary'] == 'Итог'
    adapters.analysis.assert_called_once_with('test-model')
    adapters.changes.assert_called_once_with('test-model')
    assert adapters.budget.call_args_list == [call('test-model')] * 3
    assert [item.args[0] for item in adapters.context.call_args_list] == [3, 3, 3]
    workers = [call(item.args[1]) for item in adapters.context.call_args_list[1:]]
    assert adapters.opened.call_args_list == adapters.closed.call_args_list == workers


def test_timeout_keeps_worker_session_and_shared_slot_until_exit(
    app, client, revision_url, adapters
):
    started, release, closed = Event(), Event(), Event()

    def blocked_comparison(material):
        started.set()
        assert release.wait(5)
        return ChangeAnalysisReport('Итог', (), (), (), ())

    adapters.changes.return_value.analyze.side_effect = blocked_comparison
    adapters.closed.side_effect = lambda thread_id: closed.set()
    app.state.settings.analysis_timeout_seconds = 0.5
    try:
        assert client.post(revision_url + '/change-analysis').status_code == 504
        assert started.is_set()
        assert client.post(revision_url + '/analysis').status_code == 409
        adapters.opened.assert_called_once()
        adapters.closed.assert_not_called()
    finally:
        release.set()
    assert closed.wait(3)
    assert adapters.closed.call_args_list == adapters.opened.call_args_list
