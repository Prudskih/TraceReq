"""New installations and in-place credential changes must not share or overwrite secrets."""

import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest
from pydantic import SecretStr
from sqlalchemy.engine import make_url

from tracereq.settings import Settings
from tracereq.web.app import create_app

ROOT = Path(__file__).resolve().parents[1]
KEYS = {
    'POSTGRES_PASSWORD',
    'KEYCLOAK_DB_PASSWORD',
    'KEYCLOAK_ADMIN_PASSWORD',
    'OIDC_CLIENT_SECRET',
    'OAUTH_COOKIE_SECRET',
}


def prepare_checkout(directory):
    (directory / 'tools').mkdir(parents=True)
    for name in ['.env.example', 'tools/init_env.py']:
        shutil.copyfile(ROOT / name, directory / name)


def run(directory, *args):
    return subprocess.run(
        [sys.executable, '-I', '-B', 'tools/init_env.py', *args],
        cwd=directory,
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )


def values(path):
    return dict(
        line.split('=', 1)
        for line in path.read_text(encoding='utf-8').splitlines()
        if line and not line.startswith('#')
    )


def check_urls(env):
    for name, host in [('POSTGRES_DATABASE_URL', 'postgres'), ('DATABASE_URL', 'localhost')]:
        url = make_url(env[name])
        assert url.host == host
        assert url.password == env['POSTGRES_PASSWORD']


def test_first_run_generates_private_independent_secrets(tmp_path):
    seen = set()
    for directory in (tmp_path / 'first', tmp_path / 'second'):
        prepare_checkout(directory)
        assert all(not values(directory / '.env.example')[k] for k in KEYS)
        result = run(directory)
        assert result.returncode == 0
        path = directory / '.env'
        if os.name == 'posix':
            assert stat.S_IMODE(path.stat().st_mode) == 0o600
        env = values(path)
        check_urls(env)
        for key in KEYS:
            value = env[key]
            assert len(value) >= 32
            assert value not in seen
            assert value not in result.stdout + result.stderr
            seen.add(value)
        original = path.read_bytes()
        assert run(directory).returncode != 0
        assert path.read_bytes() == original


def test_rotation_preserves_settings_and_requires_new_keycloak_secret(tmp_path):
    prepare_checkout(tmp_path)
    assert run(tmp_path).returncode == 0
    path = tmp_path / '.env'
    with path.open('a', encoding='utf-8') as f:
        f.write('\n# Keep these\nCUSTOM_SETTING=something=private\n')
    original = path.read_bytes()
    previous = values(path)
    result = run(tmp_path, '--prepare-rotation')
    assert result.returncode == 0
    assert path.read_bytes() == original
    target = tmp_path / '.env.next'
    staged = values(target)
    check_urls(staged)
    assert staged['OIDC_CLIENT_SECRET'] == ''
    for name in KEYS - {'OIDC_CLIENT_SECRET'}:
        assert staged[name] and staged[name] != previous[name]
        assert staged[name] not in result.stdout + result.stderr
    for name in previous.keys() - KEYS - {'POSTGRES_DATABASE_URL', 'DATABASE_URL'}:
        assert staged[name] == previous[name]
    assert '# Keep these' in target.read_text(encoding='utf-8')
    assert run(tmp_path, '--prepare-rotation').returncode != 0
    assert values(target) == staged


@pytest.mark.parametrize('problem', ['missing', 'duplicate', 'custom'])
def test_rotation_rejects_ambiguous_inputs_without_partial_output(tmp_path, problem):
    prepare_checkout(tmp_path)
    assert run(tmp_path).returncode == 0
    path = tmp_path / '.env'
    data = path.read_text(encoding='utf-8')
    if problem == 'duplicate':
        data += '\nPOSTGRES_PASSWORD=another-value\n'
    elif problem == 'missing':
        data = data.replace('KEYCLOAK_DB_PASSWORD=', 'UNRELATED=')
    else:
        data = data.replace('@postgres:5432/', '@other-host:5432/')
    path.write_text(data, encoding='utf-8')
    result = run(tmp_path, '--prepare-rotation')
    assert result.returncode != 0
    assert values(path)['KEYCLOAK_ADMIN_PASSWORD'] not in result.stdout + result.stderr
    assert not (tmp_path / '.env.next').exists()
    assert path.read_text(encoding='utf-8') == data


@pytest.mark.parametrize('name', ['OIDC_CLIENT_SECRET', 'OAUTH_COOKIE_SECRET'])
def test_app_refuses_blank_authentication_secrets(name):
    settings = Settings(
        _env_file=None,
        oidc_client_secret=SecretStr('test-client'),
        oauth_cookie_secret=SecretStr('test-cookie'),
    )
    with pytest.raises(ValueError, match=name):
        create_app(settings.model_copy(update={name.lower(): SecretStr('  ')}))
