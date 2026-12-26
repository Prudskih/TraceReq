"""Create secrets for a new local install or stage a rotation without touching live data."""

import argparse
import os
import re
import secrets
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SECRET_KEYS = (
    'POSTGRES_PASSWORD',
    'KEYCLOAK_DB_PASSWORD',
    'KEYCLOAK_ADMIN_PASSWORD',
    'OIDC_CLIENT_SECRET',
    'OAUTH_COOKIE_SECRET',
)
DATABASES = {'POSTGRES_DATABASE_URL': 'postgres', 'DATABASE_URL': 'localhost'}


def prepare(template: str, *, rotation: bool) -> str:
    values = {name: secrets.token_hex(32) for name in SECRET_KEYS}
    if rotation:
        # Keycloak issues the replacement via Clients > Credentials > Regenerate.
        # Leave this required entry blank until the operator copies it to .env.next.
        values['OIDC_CLIENT_SECRET'] = ''
    for name, host in DATABASES.items():
        values[name] = (
            f'postgresql+psycopg://tracereq:{values["POSTGRES_PASSWORD"]}@{host}:5432/tracereq'
        )

    changed = set()
    lines = template.splitlines(keepends=True)
    for index, line in enumerate(lines):
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        match = re.fullmatch(r'\s*([A-Za-z_]\w*)\s*=(.*)', line.rstrip('\r\n'))
        if not match:
            raise ValueError(f'Expected a single KEY=value on line {index + 1}')
        key, value = match.groups()
        if key not in values:
            continue
        if key in changed:
            raise ValueError(f'Duplicate entry for {key}')
        if rotation and key in DATABASES:
            # Do not silently redirect a custom installation to a different database.
            host = DATABASES[key]
            if not re.fullmatch(
                rf'postgresql\+psycopg://tracereq:[^@/\s]+@{host}:5432/tracereq', value
            ):
                raise ValueError(f'Custom {key}. Prepare the new connection URL manually.')
        changed.add(key)
        lines[index] = f'{key}={values[key]}\n'
    missing = values.keys() - changed
    if missing:
        raise ValueError('Missing settings: ' + ', '.join(sorted(missing)))
    return ''.join(lines)


def initialize(root: Path, *, rotation: bool = False) -> Path:
    source = root / ('.env' if rotation else '.env.example')
    target = root / ('.env.next' if rotation else '.env')
    if source.is_symlink() or not source.is_file():
        raise ValueError(f'Expected a regular {source.name} file')
    content = prepare(source.read_text(encoding='utf-8-sig'), rotation=rotation)
    # Exclusive creation also protects a symlink or a concurrent initialization.
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as stream:
        stream.write(content)
    return target


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        '--prepare-rotation', action='store_true', help='stage .env.next for an existing stack'
    )
    args = parser.parse_args()
    try:
        # A root container must leave the file accessible to the checkout owner on Linux.
        if os.name == 'posix' and os.geteuid() == 0:
            owner = ROOT.stat()
            os.setgid(owner.st_gid)
            os.setuid(owner.st_uid)
        path = initialize(ROOT, rotation=args.prepare_rotation)
    except FileExistsError:
        parser.exit(1, 'Destination exists. Nothing overwritten.\n')
    except (ValueError, OSError) as exc:
        parser.exit(1, f'Cannot prepare settings: {exc}\n')
    print(f'Created {path.name}. Keep it private.')
    if args.prepare_rotation:
        print('Follow the README before switching files. OIDC_CLIENT_SECRET is still empty.')


if __name__ == '__main__':
    main()
