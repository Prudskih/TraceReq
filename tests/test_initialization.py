import os
import subprocess
import sys

from fastapi.testclient import TestClient

from tracereq.web.app import create_app


def test_upgrade_command_is_repeatable_from_another_directory(
    tmp_path, migrated_settings, login_client
):
    environment = os.environ | {
        'DATABASE_URL': migrated_settings.database_url,
        'PYTHONIOENCODING': 'utf-8',
    }
    command = [sys.executable, '-m', 'tracereq', 'upgrade-db']
    for _ in range(2):
        result = subprocess.run(
            command, cwd=tmp_path, env=environment, capture_output=True, timeout=15
        )
        assert result.returncode == 0, result.stderr.decode('utf-8')
        assert b'upgraded to head' in result.stdout
    app = create_app(migrated_settings)
    with TestClient(app) as client:
        login_client(app, client)
        assert client.get('/api/projects').json() == []
        response = client.post('/api/projects', json={'name': 'First project'})
        assert response.status_code == 201
