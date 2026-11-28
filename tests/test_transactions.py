import pytest

from tracereq.infrastructure.persistence.history import SqlAlchemyHistoryRepository


@pytest.mark.parametrize('operation', ['create', 'update'])
def test_history_failure_rolls_back_requirement(
    client, project, requirement_factory, monkeypatch, operation
):
    existing = requirement_factory(title='Original')
    base = f'/api/projects/{project["id"]}/requirements'
    url = f'{base}/{existing["id"]}'

    head = client.get(url + '/proposals').json()[0]['head_revision_id']

    def fail_history(*args, **kwargs):
        raise RuntimeError('history unavailable')

    with monkeypatch.context() as patch:
        patch.setattr(SqlAlchemyHistoryRepository, 'add', fail_history)
        with pytest.raises(RuntimeError, match='history unavailable'):
            if operation == 'create':
                client.post(base, json={'title': 'New', 'requirement_type': 'Бизнес-требование'})
            else:
                client.put(url, json={'title': 'Changed', 'expected_revision_id': head})
    requirements = client.get(base).json()
    assert len(requirements) == 1
    assert requirements[0]['title'] == 'Original'
    assert len(client.get(f'{url}/history').json()) == 1
