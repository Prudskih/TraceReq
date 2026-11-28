"""Visual metadata must not alter requirement snapshots or link semantics."""

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import text

from tracereq.infrastructure.persistence import migration
from tracereq.infrastructure.persistence.database import create_database_engine


def test_catalog_visual_fields_are_project_scoped_and_keep_history(
    client, project, requirement_factory
):
    requirement = requirement_factory()
    prefix = f'/api/projects/{project["id"]}'
    types = client.get(prefix + '/catalogs/requirement_type').json()
    item = next(item for item in types if item['code'] == 'BUSINESS')
    assert item['short_label'] == 'БТ'
    assert item['color'] == '#7752a0'
    history_url = prefix + f'/requirements/{requirement["id"]}/history'
    history = client.get(history_url).json()
    response = client.put(
        prefix + f'/catalogs/requirement_type/{item["id"]}',
        json={
            'short_label': 'БИЗ',
            'color': '#123456',
        },
    )
    assert response.status_code == 200, response.text
    assert client.get(history_url).json() == history
    assert (
        client.get(prefix + f'/requirements/{requirement["id"]}').json()['requirement_type_id']
        == item['id']
    )
    assert (
        client.post(
            prefix + '/catalogs/status', json={'name': 'New', 'color': '#123456'}
        ).status_code
        == 400
    )
    assert (
        client.post(
            prefix + '/catalogs/requirement_type', json={'name': 'New', 'color': 'red;display:none'}
        ).status_code
        == 422
    )


def test_link_labels_unique_even_when_disabled_and_symmetry_stable(client, project):
    prefix = f'/api/projects/{project["id"]}/catalogs/link_type'
    values = client.get(prefix).json()
    symmetric = next(item for item in values if item['is_symmetric'])
    assert client.put(prefix + f'/{symmetric["id"]}', json={'name': 'Конфликтует'}).json()[
        'is_symmetric'
    ]
    created = client.post(prefix, json={'name': 'Уточняет', 'short_label': 'ут'}).json()
    assert created['short_label'] == 'УТ'
    assert client.put(prefix + f'/{created["id"]}', json={'is_active': False}).status_code == 200
    assert client.post(prefix, json={'name': 'Другой', 'short_label': 'ут'}).status_code == 409
    assert client.post(prefix, json={'name': 'Длинный', 'short_label': 'ДЛИН'}).status_code == 400
    assert client.put(prefix + f'/{created["id"]}', json={'short_label': None}).status_code == 422
    other = client.post('/api/projects', json={'name': 'Other'}).json()
    assert (
        client.post(
            f'/api/projects/{other["id"]}/catalogs/link_type',
            json={'name': 'Уточняет', 'short_label': 'УТ'},
        ).status_code
        == 201
    )


def test_upgrade_backfills_existing_catalogs_without_changing_ids(migrated_settings):
    engine = create_database_engine(migrated_settings)
    if engine.dialect.name == 'sqlite':
        Path(engine.url.database).parent.mkdir(parents=True, exist_ok=True)
    config = Config()
    config.set_main_option('script_location', str(Path(migration.__file__).with_name('migrations')))
    try:
        with engine.begin() as connection:
            config.attributes['connection'] = connection
            command.upgrade(config, '0010')
            connection.execute(
                text("INSERT INTO projects(id,name,description) VALUES(1,'Legacy','')")
            )
            connection.execute(
                text(
                    "INSERT INTO requirement_catalog_entries(id,project_id,kind,code,name,is_active) VALUES(10,1,'requirement_type','FUNCTIONAL','Renamed type',false)"
                )
            )
            for ident, code, name in [
                (1, 'IMPLEMENTS', 'Renamed link'),
                (2, 'CUSTOM1', 'Решает'),
                (3, 'CUSTOM2', 'Решает иначе'),
            ]:
                connection.execute(
                    text(
                        'INSERT INTO link_type_entries(id,project_id,code,name,is_active,is_symmetric) VALUES(:id,1,:code,:name,false,true)'
                    ),
                    {'id': ident, 'code': code, 'name': name},
                )
            command.upgrade(config, 'head')
            row = (
                connection.execute(
                    text(
                        'SELECT id,name,short_label,color,is_active FROM requirement_catalog_entries'
                    )
                )
                .mappings()
                .one()
            )
            assert (
                row['id'],
                row['name'],
                row['short_label'],
                row['color'],
                bool(row['is_active']),
            ) == (10, 'Renamed type', 'ФТ', '#187a76', False)
            links = (
                connection.execute(
                    text(
                        'SELECT id,name,short_label,is_symmetric,is_active FROM link_type_entries ORDER BY id'
                    )
                )
                .mappings()
                .all()
            )
            assert [row['id'] for row in links] == [1, 2, 3]
            assert len({row['short_label'] for row in links}) == 3
            assert links[0]['short_label'] == 'Р'
            assert all(row['is_symmetric'] and not row['is_active'] for row in links)
    finally:
        engine.dispose()
