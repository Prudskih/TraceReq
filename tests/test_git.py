"""Git command construction, fragment selection and evidence validation."""

from base64 import b64decode
from pathlib import Path
from types import SimpleNamespace

import pytest

from tracereq.application.git_analysis import GitAnalysisContext
from tracereq.domain.analysis import AnalysisInput, AnalysisSource, RequirementFacts
from tracereq.domain.errors import InvalidInput
from tracereq.domain.git import (
    CodeFragment,
    CodeRisk,
    CodeRiskKind,
    GitFile,
    GitRepositorySettings,
    GitSnapshot,
    GitUnavailable,
    valid_branch,
    validate_code_risks,
    validate_repository_url,
)
from tracereq.infrastructure.git import GitCliProvider

REPOSITORY = GitRepositorySettings(
    1, 'Export', 'https://git.example.test/team/export.git', 'robot', 'encrypted'
)


@pytest.mark.parametrize('branch', ['--tags', 'main..old', 'some//branch', 'evil:remote', 'x.lock'])
def test_invalid_branch_names(branch):
    assert not valid_branch(branch)


@pytest.mark.parametrize(
    'url',
    [
        'ssh://git.example.test/team/repo',
        'file:///tmp/repo',
        'https://secret@git.example.test/team/repo.git',
        'https://git.example.test/team/repo.git?token=secret',
        'https://git.example.test\\@other.test/team/repo.git',
    ],
)
def test_connection_requires_https_without_embedded_credentials(url):
    with pytest.raises(InvalidInput):
        validate_repository_url(url)


def test_cli_reads_only_bounded_regular_text_files_from_selected_branch(monkeypatch):
    provider = GitCliProvider()
    object_id = b'a' * 40
    secret = 'private-access-token'
    content = f'def export_csv(): # {secret}\n    return "csv"\n'.encode()

    def row(mode, filename, size):
        return mode + b' blob ' + object_id + b' ' + str(size).encode() + b'\t' + filename + b'\0'

    calls = []

    def run(directory, deadline, args, username='', token=None, **kwargs):
        calls.append((directory, args, username, token))
        if args[0] == 'ls-tree':
            return (
                row(b'100644', b'app/export.py', len(content))
                + row(b'120000', b'app/symlink.py', 20)
                + row(b'100644', b'.env', 20)
                + row(b'100644', b'app/oversized.py', 99_000)
                + row(b'100644', b'vendor/private.py', 20)
            )
        if args[0] == 'cat-file':
            assert kwargs['input_data'] == object_id + b'\n'
            return object_id + b' blob ' + str(len(content)).encode() + b'\n' + content + b'\n'
        return b''

    monkeypatch.setattr(provider, '_run', run)
    result = provider.snapshot(REPOSITORY, secret, 'feature/export', lambda _: 1, 5)

    assert result.branch == 'feature/export'
    assert result.files == (
        GitFile('app/export.py', 'def export_csv(): # [redacted]\n    return "csv"\n'),
    )
    assert [args[0] for _, args, _, _ in calls] == ['init', 'fetch', 'ls-tree', 'cat-file']
    _, fetch, username, token = calls[1]
    assert fetch[-2:] == (REPOSITORY.url, 'refs/heads/feature/export')
    assert '--no-recurse-submodules' in fetch
    assert (username, token) == ('robot', secret)
    assert all(credential is None for index, (*_, credential) in enumerate(calls) if index != 1)
    assert not Path(calls[0][0]).exists()


def test_cli_parses_only_heads_and_reads_remote_default_branch(monkeypatch):
    provider = GitCliProvider()
    oid = b'1' * 40

    def run(directory, deadline, args, username='', token=None, **kwargs):
        assert args == ('ls-remote', '--symref', '--', REPOSITORY.url, 'HEAD', 'refs/heads/*')
        return (
            b'ref: refs/heads/release/current\tHEAD\r\n'
            + oid
            + b'\tHEAD\r\n'
            + oid
            + b'\trefs/heads/release/current\r\n'
            + oid
            + b'\trefs/heads/main\r\n'
            + oid
            + b'\trefs/tags/archive\r\n'
        )

    monkeypatch.setattr(provider, '_run', run)
    result = provider.branches(REPOSITORY, None, 5)
    assert result.default_branch == 'release/current'
    assert result.branches == ('main', 'release/current')


def test_cli_credentials_are_outside_argv_and_only_https_is_enabled(monkeypatch, tmp_path):
    from tracereq.infrastructure import git

    class Process:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def wait(self, timeout):
            return 1

    def popen(args, *, env, **kwargs):
        assert 'robot' not in ' '.join(args)
        assert 'private-token' not in ' '.join(args)
        assert 'protocol.allow=never' in args and 'protocol.https.allow=always' in args
        assert 'http.followRedirects=false' in args and 'credential.helper=' in args
        scheme, _, credentials = env['GIT_CONFIG_VALUE_0'].partition(' ')
        assert scheme == 'Authorization:'
        assert b64decode(credentials.removeprefix('Basic ')) == b'robot:private-token'
        assert 'GIT_CURL_VERBOSE' not in env
        return Process()

    monkeypatch.setenv('GIT_CURL_VERBOSE', '1')
    monkeypatch.setattr(git, 'which', lambda _: '/usr/bin/git')
    monkeypatch.setattr(git.subprocess, 'Popen', popen)
    with pytest.raises(GitUnavailable) as error:
        GitCliProvider._run(
            tmp_path, float('inf'), ('fetch', REPOSITORY.url), 'robot', 'private-token'
        )
    assert 'private-token' not in str(error.value)


def test_matching_fragments_are_ranked_and_oversized_context_can_be_skipped():
    uow = SimpleNamespace(git=SimpleNamespace(list=lambda _: [REPOSITORY]), rollback=lambda: None)
    cipher = SimpleNamespace(decrypt=lambda _: 'private')
    provider = SimpleNamespace(
        snapshot=lambda *args: GitSnapshot(
            'release',
            (
                GitFile('export_csv.py', 'def export_csv(): ' + 'y' * 500),
                GitFile('other.py', 'def exportCSV():\n    return "CSV"'),
                GitFile('accounts.py', 'def login():\n    return True'),
            ),
        )
    )
    context = GitAnalysisContext(uow, provider, cipher, 5)
    request = AnalysisInput(
        AnalysisSource(1, 2, 3, 'Export CSV', 'Export CSV'),
        (),
        RequirementFacts(*([False] * 4)),
    )
    material, scope = context.enrich(
        1,
        request,
        {1: 'release'},
        lambda candidate: sum(len(fragment.text) for fragment in candidate.code) < 100,
    )
    assert [fragment.path for fragment in material.code] == ['other.py']
    assert scope.status == 'used'
    assert scope.repositories[0].fragment_count == 1
    assert context.enrich(1, request, None, lambda _: False)[1].status == 'budget_excluded'
    assert context.enrich(1, request, {}, lambda _: True)[1].status == 'skipped'


def test_risks_can_only_reference_selected_fragments():
    fragment = CodeFragment(1, 2, 'payments.py', 'def charge(): ...')
    valid = CodeRisk(CodeRiskKind.COMPONENT_CHANGE, 'Проверить расчёт.', (1,))
    validate_code_risks((fragment,), (valid,))
    with pytest.raises(InvalidInput):
        validate_code_risks((), (valid,))
    with pytest.raises(InvalidInput):
        validate_code_risks((fragment,), (CodeRisk(valid.kind, valid.explanation, (1, 9)),))
