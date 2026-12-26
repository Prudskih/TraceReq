"""Exercise real ASGI routes against an isolated schema in TRACEREQ_TEST_POSTGRES_URL."""

import argparse
import asyncio
import json
import os
import secrets
import uuid
from collections import Counter
from contextlib import contextmanager
from datetime import timedelta
from math import ceil
from time import perf_counter

import httpx
from sqlalchemy import text
from sqlalchemy.engine import make_url

from tracereq.application.authentication import AuthenticationService, utc_now
from tracereq.application.authorization import AuthorizationService
from tracereq.application.commands import CreateRequirement
from tracereq.application.requirements import RequirementService
from tracereq.domain.access import ProjectRole
from tracereq.domain.enums import RequirementType
from tracereq.domain.identity import ExternalIdentity
from tracereq.infrastructure.documents.xlsx import XlsxExporter
from tracereq.infrastructure.persistence.database import create_database_engine
from tracereq.infrastructure.persistence.migration import upgrade_database
from tracereq.infrastructure.persistence.uow import SqlAlchemyUnitOfWork
from tracereq.settings import Settings
from tracereq.web.app import create_app

SIZE = 10_000


@contextmanager
def test_schema():
    url = os.environ.get('TRACEREQ_TEST_POSTGRES_URL')
    if not url or make_url(url).get_backend_name() != 'postgresql':
        raise SystemExit('Set TRACEREQ_TEST_POSTGRES_URL to a disposable PostgreSQL database.')
    engine = create_database_engine(Settings(_env_file=None, database_url=url))
    schema = 'tracereq_load_' + uuid.uuid4().hex
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql(f'CREATE SCHEMA "{schema}"')
        try:
            scoped = engine.url.update_query_dict({'options': f'-csearch_path={schema}'})
            settings = Settings(
                _env_file=None,
                database_url=scoped.render_as_string(hide_password=False),
                oidc_client_secret=secrets.token_urlsafe(32),
                oauth_cookie_secret=secrets.token_urlsafe(32),
            )
            upgrade_database(settings)
            yield settings
        finally:
            with engine.begin() as connection:
                connection.exec_driver_sql(f'DROP SCHEMA "{schema}" CASCADE')
    finally:
        engine.dispose()


def seed(factory, user_count):
    headers = []
    with SqlAlchemyUnitOfWork(factory) as uow:
        project = uow.projects.add('Load test', '')
        uow.catalogs.seed(project.id)
        for i in range(user_count):
            identity = ExternalIdentity(
                'https://load.test', str(i), f'analyst-{i}', utc_now() + timedelta(hours=1), False
            )
            token, principal = AuthenticationService(uow).login(identity, 3600)
            headers.append(
                {
                    'Cookie': f'tracereq_session={token}',
                    'X-CSRF-Token': principal.session.csrf_token,
                }
            )
            uow.memberships.add(project.id, principal.user.id)
            uow.memberships.set_roles(
                project.id, principal.user.id, frozenset({ProjectRole.ANALYST})
            )
        uow.commit()
        RequirementService(uow, AuthorizationService(uow, principal)).create(
            project.id,
            CreateRequirement(
                title='R1',
                requirement_type=RequirementType.FUNCTIONAL,
                description='Synthetic requirement. ' * 10,
            ),
        )
    # Copy a valid draft, including its catalogue IDs, current head and initial history.
    with factory.begin() as session:
        session.execute(
            text("""
            INSERT INTO requirements (project_id, title, description, requirement_type,
                status, priority, author, author_user_id, creator_role, created_at, updated_at,
                requirement_type_id, priority_id, status_id)
            SELECT project_id, 'R' || n, description, requirement_type,
                status, priority, author, author_user_id, creator_role, now(), now(),
                requirement_type_id, priority_id, status_id
            FROM requirements CROSS JOIN generate_series(2, :size) AS n
        """),
            {'size': SIZE},
        )
        session.execute(
            text("""
            INSERT INTO requirement_proposals (requirement_id, created_by_user_id, creator_name,
                creator_role, review_state, created_at)
            SELECT id, author_user_id, author, creator_role, 'draft', now()
            FROM requirements WHERE primary_proposal_id IS NULL
        """)
        )
        session.execute(
            text("""
            INSERT INTO requirement_revisions (requirement_id, proposal_id, number,
                editor_user_id, editor_name, editor_role, content, created_at)
            SELECT r.id, p.id, 1, r.author_user_id, r.author, r.creator_role,
                   jsonb_set(template.content::jsonb, '{title}', to_jsonb(r.title)), now()
            FROM requirements r JOIN requirement_proposals p ON r.id = p.requirement_id
            CROSS JOIN requirement_revisions template WHERE r.primary_proposal_id IS NULL
        """)
        )
        session.execute(
            text("""
            UPDATE requirement_proposals p SET head_revision_id = v.id
            FROM requirement_revisions v WHERE v.proposal_id = p.id AND p.head_revision_id IS NULL
        """)
        )
        session.execute(
            text("""
            UPDATE requirements r SET primary_proposal_id = p.id
            FROM requirement_proposals p WHERE p.requirement_id = r.id AND r.primary_proposal_id IS NULL
        """)
        )
        session.execute(
            text("""
            INSERT INTO requirement_history (requirement_id, changed_by, changed_by_user_id,
                changed_at, change_type, new_values)
            SELECT requirement_id, editor_name, editor_user_id, now(), 'CREATE', content
            FROM requirement_revisions WHERE requirement_id <> 1
        """)
        )
        session.execute(
            text("""
            INSERT INTO links (source_requirement_id, target_requirement_id, link_type, link_type_id)
            SELECT r.id, 1 + mod(r.id - 1 + step, :size), 'DEPENDS_ON', t.id
            FROM requirements r CROSS JOIN (VALUES (1), (17), (101)) AS offsets(step)
            JOIN link_type_entries t ON t.code = 'DEPENDS_ON'
        """),
            {'size': SIZE},
        )
        session.execute(
            text("""
            INSERT INTO link_slots (source_id, target_id, link_id)
            SELECT source_requirement_id, target_requirement_id, id FROM links
        """)
        )
        for table in (
            'requirements',
            'requirement_history',
            'links',
            'link_slots',
            'requirement_proposals',
            'requirement_revisions',
        ):
            session.execute(text(f'ANALYZE {table}'))
        heads = session.execute(
            text("""
            SELECT requirement_id, id, head_revision_id FROM requirement_proposals ORDER BY requirement_id
        """)
        ).all()
        links = session.scalar(text('SELECT count(*) FROM link_slots'))
        if len(heads) != SIZE or links != SIZE * 3:
            raise RuntimeError('Unexpected benchmark fixture size')
    return f'/api/projects/{project.id}', headers, heads


class TimedExporter(XlsxExporter):
    def export_matrix(self, matrix):
        self.started = perf_counter()
        try:
            return super().export_matrix(matrix)
        finally:
            self.finished = perf_counter()


def summary(samples):
    durations = sorted(round((end - start) * 1000, 2) for start, end, _ in samples)
    errors = sum(code != 200 for _, _, code in samples)
    return {
        'n': len(samples),
        'p95_ms': durations[ceil(len(samples) * 0.95) - 1] if samples else None,
        'error_pct': round(100 * errors / len(samples), 2) if samples else None,
        'status': dict(Counter(code for _, _, code in samples)),
    }


async def measure(client, base, headers, heads, users, rounds, exporter):
    samples = {'list': [], 'card': [], 'save': []}

    async def operation(i, turn):
        slot = (i * 43) % SIZE
        requirement, proposal, head = heads[slot]
        path = f'{base}/requirements'
        kind = ('list', 'card', 'save')[(i + turn) % 3]
        start = perf_counter()
        if kind == 'save':
            response = await client.put(
                f'{path}/{requirement}/proposals/{proposal}',
                headers=headers[i],
                json={'title': f'R{requirement} after {head}', 'expected_revision_id': head},
            )
            if response.is_success:
                heads[slot] = (requirement, proposal, response.json()['id'])
        elif kind == 'list':
            response = await client.get(
                path, params={'limit': 50, 'offset': slot % (SIZE - 49)}, headers=headers[i]
            )
        else:
            response = await client.get(f'{path}/{requirement}', headers=headers[i])
        samples[kind].append((start, perf_counter(), response.status_code))

    async def export():
        start = perf_counter()
        response = await client.get(f'{base}/export/matrix', headers=headers[-1])
        elapsed = perf_counter() - start
        if response.is_success and not response.content.startswith(b'PK'):
            raise RuntimeError('Expected an XLSX response')
        return {'ms': round(elapsed * 1000, 2), 'status': response.status_code}

    exports = []
    overlapped = []
    for turn in range(rounds):
        batch = [operation(i, turn) for i in range(users)]
        if exporter is None:
            await asyncio.gather(*batch)
        else:
            previous = len(samples['save'])
            report, *_ = await asyncio.gather(export(), *batch)
            exports.append(report)
            if report['status'] != 200:
                break
            overlapped.extend(
                item
                for item in samples['save'][previous:]
                if item[0] < exporter.finished and item[1] > exporter.started
            )
        if any(code != 200 for series in samples.values() for _, _, code in series):
            break
    result = {'users': users, 'exports': exports, 'overlapping_saves': summary(overlapped)}
    result.update({key: summary(series) for key, series in samples.items()})
    print(json.dumps(result), flush=True)
    return all(report['status'] == 200 for report in exports) and all(
        code == 200 for series in samples.values() for _, _, code in series
    )


async def run(settings, levels, rounds):
    exporter = TimedExporter()
    app = create_app(settings, report_exporter=exporter)
    async with app.router.lifespan_context(app):
        base, headers, heads = seed(app.state.session_factory, max(levels) + 1)
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url='http://load.test') as client:
            for users in levels:
                for mode in (None, exporter):
                    if not await measure(client, base, headers, heads, users, rounds, mode):
                        return False
    return True


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--users', type=int, nargs='+', default=[10, 25, 50, 100, 200])
    parser.add_argument('--rounds', type=int, default=3)
    args = parser.parse_args()
    if args.rounds < 1 or not all(3 <= n <= SIZE for n in args.users):
        parser.error('Use at least one round and 3 to 10000 users.')
    with test_schema() as config:
        if not asyncio.run(run(config, args.users, args.rounds)):
            raise SystemExit('Load ramp stopped after a failed request.')
