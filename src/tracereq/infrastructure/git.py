"""Read a shallow branch snapshot in a temporary bare Git repository."""

import os
import re
import signal
import subprocess
import sys
from base64 import b64encode
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from shutil import which
from tempfile import TemporaryDirectory, TemporaryFile
from time import monotonic

from tracereq.domain.git import (
    GitBranches,
    GitFile,
    GitRepositorySettings,
    GitSnapshot,
    GitUnavailable,
    valid_branch,
)

_SOURCE_EXTENSIONS = frozenset(
    '.py .js .jsx .ts .tsx .java .kt .cs .go .rs .rb .php .swift .c .h .cpp .hpp '
    '.scala .sql .vue .svelte .html .css .scss .dart .ex .exs .fs .clj .lua .proto .graphql '
    '.sh .ps1 .tf .r .pl .m .mm .vb .groovy .gradle .mjs .cjs .xhtml .erl .hrl'.split()
)
_EXCLUDED_DIRS = {'node_modules', 'vendor', 'dist', 'build', 'third_party', 'third-party'}
_MAX_FILE_BYTES = 48_000
_MAX_FILES = 40
_OBJECT_ID = re.compile(rb'(?:[a-f0-9]{40}|[a-f0-9]{64})')


def _source_path(path: str) -> bool:
    parts = PurePosixPath(path).parts
    return (
        PurePosixPath(path).suffix.lower() in _SOURCE_EXTENSIONS
        and not any(part.startswith('.') or part.lower() in _EXCLUDED_DIRS for part in parts)
        and not path.lower().endswith(('.min.js', '.min.css', '.bundle.js'))
        and not any(ord(char) < 32 or ord(char) == 127 for char in path)
    )


@contextmanager
def _workspace() -> Iterator[Path]:
    try:
        with TemporaryDirectory(prefix='tracereq-git-') as directory:
            yield Path(directory)
    except OSError:
        raise GitUnavailable() from None


def _refs(output: bytes, token: str | None) -> GitBranches:
    default = None
    branches = set()
    prefix = b'refs/heads/'
    for line in output.splitlines():
        value, separator, ref = line.partition(b'\t')
        if not separator:
            continue
        if ref == b'HEAD' and value.startswith(b'ref: ' + prefix):
            raw = value.removeprefix(b'ref: ' + prefix)
        elif ref.startswith(prefix) and _OBJECT_ID.fullmatch(value):
            raw = ref.removeprefix(prefix)
        else:
            continue
        try:
            branch = raw.decode('utf-8')
        except UnicodeError:
            continue
        if valid_branch(branch) and (token is None or token not in branch):
            if ref == b'HEAD':
                default = branch
            else:
                branches.add(branch)
    return GitBranches(default, tuple(sorted(branches)))


class GitCliProvider:
    def branches(
        self, repository: GitRepositorySettings, token: str | None, timeout: float
    ) -> GitBranches:
        with _workspace() as directory:
            return self._branches(directory, repository, token, monotonic() + timeout)

    def _branches(
        self,
        directory: Path,
        repository: GitRepositorySettings,
        token: str | None,
        deadline: float,
        *,
        head_only: bool = False,
    ) -> GitBranches:
        args: tuple[str, ...] = ('ls-remote', '--symref', '--', repository.url, 'HEAD')
        if not head_only:
            args += ('refs/heads/*',)
        return _refs(self._run(directory, deadline, args, repository.username, token), token)

    def snapshot(
        self,
        repository: GitRepositorySettings,
        token: str | None,
        branch: str | None,
        path_score: Callable[[str], int],
        timeout: float,
    ) -> GitSnapshot:
        if branch is not None and not valid_branch(branch):
            raise GitUnavailable()
        deadline = monotonic() + timeout
        with _workspace() as directory:
            if branch is None:
                branch = self._branches(
                    directory, repository, token, deadline, head_only=True
                ).default_branch
            ref = 'refs/heads/' + branch if branch is not None else 'HEAD'
            self._run(directory, deadline, ('init', '--bare', '--template=', '.'))
            self._run(
                directory,
                deadline,
                (
                    'fetch',
                    '--depth=1',
                    '--no-tags',
                    '--no-recurse-submodules',
                    '--no-auto-maintenance',
                    '--',
                    repository.url,
                    ref,
                ),
                repository.username,
                token,
            )
            tree = self._run(
                directory,
                deadline,
                ('ls-tree', '-r', '-l', '-z', '--full-tree', 'FETCH_HEAD'),
                output_limit=4_000_000,
            )
            return GitSnapshot(branch, self._files(directory, deadline, tree, path_score, token))

    def _files(
        self,
        directory: Path,
        deadline: float,
        tree: bytes,
        path_score: Callable[[str], int],
        token: str | None,
    ) -> tuple[GitFile, ...]:
        paths = []
        for entry in tree.split(b'\0'):
            info, separator, raw = entry.partition(b'\t')
            fields = info.split()
            if not separator or len(fields) != 4:
                continue
            mode, kind, object_id, raw_size = fields
            if (
                mode not in (b'100644', b'100755')
                or kind != b'blob'
                or not _OBJECT_ID.fullmatch(object_id)
                or not raw_size.isdigit()
                or len(raw_size) > 5
                or not 0 < int(raw_size) <= _MAX_FILE_BYTES
            ):
                continue
            try:
                path = raw.decode('utf-8')
            except UnicodeError:
                continue
            if _source_path(path) and (token is None or token not in path):
                paths.append((-path_score(path), path, object_id, int(raw_size)))
        selected = sorted(paths)[:_MAX_FILES]
        if not selected:
            return ()
        payload = self._run(
            directory,
            deadline,
            ('cat-file', '--batch'),
            input_data=b''.join(object_id + b'\n' for _, _, object_id, _ in selected),
            output_limit=sum(size + 100 for _, _, _, size in selected),
        )
        files = []
        offset = 0
        for _, path, object_id, size in selected:
            header_end = payload.find(b'\n', offset)
            blob_start = header_end + 1
            blob_end = blob_start + size
            if (
                header_end < 0
                or payload[offset:header_end].split() != [object_id, b'blob', str(size).encode()]
                or payload[blob_end : blob_end + 1] != b'\n'
            ):
                raise GitUnavailable()
            blob = payload[blob_start:blob_end]
            offset = blob_end + 1
            if b'\0' in blob:
                continue
            try:
                content = blob.decode('utf-8')
            except UnicodeError:
                continue
            if token:
                content = content.replace(token, '[redacted]')
            files.append(GitFile(path, content))
        return tuple(files)

    @staticmethod
    def _run(
        directory: Path,
        deadline: float,
        args: tuple[str, ...],
        username: str = '',
        token: str | None = None,
        *,
        output_limit: int = 512_000,
        input_data: bytes = b'',
    ) -> bytes:
        executable = which('git')
        timeout = deadline - monotonic()
        if executable is None or timeout <= 0:
            raise GitUnavailable()
        env = {
            key: value
            for key, value in os.environ.items()
            if key.upper() in {'PATH', 'SYSTEMROOT', 'WINDIR', 'PATHEXT', 'TEMP', 'TMP'}
        }
        env.update(
            GIT_CONFIG_NOSYSTEM='1',
            GIT_CONFIG_GLOBAL=os.devnull,
            GIT_TERMINAL_PROMPT='0',
            GIT_CEILING_DIRECTORIES=str(directory.parent),
        )
        if token:
            basic = b64encode(f'{username or "oauth2"}:{token}'.encode()).decode('ascii')
            env.update(
                GIT_CONFIG_COUNT='1',
                GIT_CONFIG_KEY_0='http.extraHeader',
                GIT_CONFIG_VALUE_0='Authorization: Basic ' + basic,
            )
        command = (
            executable,
            '-c',
            'protocol.allow=never',
            '-c',
            'protocol.https.allow=always',
            '-c',
            'http.followRedirects=false',
            '-c',
            'credential.helper=',
            '-c',
            'fetch.fsckObjects=true',
            *args,
        )
        try:
            with TemporaryFile() as source, TemporaryFile() as output:
                source.write(input_data)
                source.seek(0)
                with subprocess.Popen(
                    command,
                    cwd=directory,
                    env=env,
                    stdin=source,
                    stdout=output,
                    stderr=subprocess.DEVNULL,
                    start_new_session=sys.platform != 'win32',
                ) as process:
                    try:
                        if process.wait(timeout=timeout) != 0:
                            raise GitUnavailable()
                    except subprocess.TimeoutExpired:
                        if sys.platform == 'win32':
                            system_dir = env.get('SYSTEMROOT') or env.get('SystemRoot')
                            if system_dir:
                                try:
                                    subprocess.run(
                                        [
                                            str(Path(system_dir) / 'System32' / 'taskkill.exe'),
                                            '/PID',
                                            str(process.pid),
                                            '/T',
                                            '/F',
                                        ],
                                        stdout=subprocess.DEVNULL,
                                        stderr=subprocess.DEVNULL,
                                        timeout=2,
                                        check=False,
                                    )
                                except (OSError, subprocess.TimeoutExpired):
                                    pass
                            process.kill()
                        else:
                            try:
                                os.killpg(process.pid, signal.SIGKILL)
                            except ProcessLookupError:
                                pass
                        raise GitUnavailable() from None
                output.seek(0)
                result = output.read(output_limit + 1)
        except OSError:
            raise GitUnavailable() from None
        if len(result) > output_limit:
            raise GitUnavailable()
        return result
