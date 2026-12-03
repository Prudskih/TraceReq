"""Read two branches through HTTPS and Git's real smart HTTP backend."""

import os
import ssl
import subprocess
import sys
from base64 import b64encode
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import IPv4Address
from pathlib import Path
from shutil import which
from threading import Thread
from urllib.parse import urlsplit

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.rsa import generate_private_key

from tracereq.domain.git import GitRepositorySettings, GitUnavailable
from tracereq.infrastructure.git import GitCliProvider


def _certificate(directory: Path) -> tuple[Path, Path]:
    key = generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, 'TraceReq Git test')])
    now = datetime.now(UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(hours=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(IPv4Address('127.0.0.1'))]),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    cert_path = directory / 'certificate.pem'
    key_path = directory / 'key.pem'
    cert_path.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return cert_path, key_path


def _prepare_repo(git: str, directory: Path) -> Path:
    work = directory / 'export.git'
    work.mkdir()

    def run(*args: str) -> None:
        result = subprocess.run(
            [
                git,
                '-c',
                'user.name=TraceReq Test',
                '-c',
                'user.email=test@example.test',
                '-c',
                'commit.gpgSign=false',
                '-c',
                'core.autocrlf=false',
                '-c',
                'core.hooksPath=' + (directory / 'disabled-hooks').as_posix(),
                *args,
            ],
            cwd=work,
            capture_output=True,
            check=False,
            timeout=15,
        )
        assert result.returncode == 0, result.stderr.decode(errors='replace')

    run('init', '--initial-branch=main', '--template=')
    source = work / 'export_csv.py'
    source.write_text('def export_csv():\n    return "main"\n', encoding='utf-8')
    run('add', source.name)
    run('commit', '-m', 'Main export')
    run('switch', '-c', 'release/export')
    source.write_text('def export_csv():\n    return "release"\n', encoding='utf-8')
    run('add', source.name)
    run('commit', '-m', 'Release export')
    run('switch', 'main')
    return work


def test_git_over_https_reads_the_selected_branch_with_or_without_token(tmp_path, monkeypatch):
    if os.environ.get('TRACEREQ_TEST_GIT_HTTPS') != '1':
        pytest.skip('Set TRACEREQ_TEST_GIT_HTTPS=1 to enable the local HTTPS fixture')
    git = which('git')
    if git is None:
        pytest.skip('Git is required for the HTTPS integration test')
    origin = _prepare_repo(git, tmp_path)
    cert_path, key_path = _certificate(tmp_path)
    token = 'test-token'
    authorization = 'Basic ' + b64encode(f'robot:{token}'.encode()).decode()
    private = True

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self._git()

        def do_POST(self):
            self._git()

        def _git(self):
            header = self.headers.get('Authorization')
            if header != (authorization if private else None):
                self.send_response(401)
                self.send_header('WWW-Authenticate', 'Basic realm="TraceReq test"')
                self.send_header('Content-Length', '0')
                self.end_headers()
                return
            url = urlsplit(self.path)
            length = self.headers.get('Content-Length', '0')
            environment = os.environ | {
                'GIT_PROJECT_ROOT': str(origin.parent),
                'GIT_HTTP_EXPORT_ALL': '1',
                'PATH_INFO': url.path,
                'QUERY_STRING': url.query,
                'REQUEST_METHOD': self.command,
                'CONTENT_LENGTH': length,
                'CONTENT_TYPE': self.headers.get('Content-Type', ''),
                'HTTP_GIT_PROTOCOL': self.headers.get('Git-Protocol', ''),
                'REMOTE_USER': 'robot',
            }
            response = subprocess.run(
                [git, 'http-backend'],
                env=environment,
                input=self.rfile.read(int(length)),
                capture_output=True,
                check=True,
                timeout=10,
            )
            headers, _, body = response.stdout.partition(b'\r\n\r\n')
            parsed = [line.decode('latin-1').split(': ', 1) for line in headers.splitlines()]
            status = next(
                (int(value.split()[0]) for field, value in parsed if field.lower() == 'status'), 200
            )
            self.send_response(status)
            for field, value in parsed:
                if field.lower() not in {'status', 'content-length'}:
                    self.send_header(field, value)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            pass

    provider = GitCliProvider()
    run = provider._run

    def trusted_test_ca(directory, deadline, args, *auth, **kwargs):
        ssl_options = ('-c', 'http.sslBackend=openssl') if sys.platform == 'win32' else ()
        return run(
            directory,
            deadline,
            (*ssl_options, '-c', f'http.sslCAInfo={cert_path.as_posix()}', *args),
            *auth,
            **kwargs,
        )

    monkeypatch.setattr(provider, '_run', trusted_test_ca)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert_path, key_path)
    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
        server.socket = context.wrap_socket(server.socket, server_side=True)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            repo = GitRepositorySettings(
                1,
                'Export',
                f'https://127.0.0.1:{server.server_port}/{origin.name}',
                'robot',
                None,
            )
            with pytest.raises(GitUnavailable):
                provider.branches(repo, 'incorrect', 10)
            refs = provider.branches(repo, token, 10)
            assert refs.default_branch == 'main'
            assert refs.branches == ('main', 'release/export')
            default = provider.snapshot(repo, token, None, lambda _: 1, 10)
            release = provider.snapshot(repo, token, 'release/export', lambda _: 1, 10)
            assert default.branch == 'main'
            assert release.branch == 'release/export'
            assert 'return "main"' in default.files[0].text
            assert 'return "release"' in release.files[0].text
            with pytest.raises(GitUnavailable):
                provider.snapshot(repo, token, 'missing', lambda _: 1, 10)
            private = False
            assert provider.branches(repo, None, 10) == refs
            public = provider.snapshot(repo, None, 'release/export', lambda _: 1, 10)
            assert public == release
        finally:
            server.shutdown()
            thread.join(timeout=5)
