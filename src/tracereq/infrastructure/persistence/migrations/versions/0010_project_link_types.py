"""Проектные типы связей, симметрия и единственная связь на позицию матрицы."""

import logging

import sqlalchemy as sa
from alembic import op

revision = '0010'
down_revision = '0009'
branch_labels = None
depends_on = None

INITIAL = [
    ('IMPLEMENTS', 'Реализует'),
    ('DEPENDS_ON', 'Зависит от'),
    ('CONTRADICTS', 'Противоречит'),
]


def upgrade() -> None:
    bind = op.get_bind()
    rows = (
        bind.execute(
            sa.text(
                'SELECT l.id, l.source_requirement_id AS source, l.target_requirement_id AS target, '
                'CAST(l.link_type AS VARCHAR) AS code, s.project_id, t.project_id AS target_project '
                'FROM links l JOIN requirements s ON s.id=l.source_requirement_id '
                'JOIN requirements t ON t.id=l.target_requirement_id ORDER BY l.id'
            )
        )
        .mappings()
        .all()
    )
    seen = {}
    occupied: dict[tuple[int, int], int] = {}
    duplicates = []
    survivors = []
    for row in rows:
        source, target = row['source'], row['target']
        if source == target or row['project_id'] != row['target_project']:
            raise RuntimeError(
                f'Некорректная прежняя связь #{row["id"]}; исправьте её перед миграцией'
            )
        symmetric = row['code'] == 'CONTRADICTS'
        if symmetric:
            source, target = sorted((source, target))
        identity = (source, target, row['code'])
        if identity in seen:
            duplicates.append(row['id'])
            continue
        slots = [(source, target), (target, source)] if symmetric else [(source, target)]
        for slot in slots:
            if slot in occupied:
                raise RuntimeError(
                    f'Разные типы связей #{occupied[slot]} и #{row["id"]} занимают одну пару; выберите нужную связь перед миграцией'
                )
            occupied[slot] = row['id']
        seen[identity] = row['id']
        survivors.append((row, source, target, slots))
    op.create_table(
        'link_type_entries',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column(
            'project_id',
            sa.Integer(),
            sa.ForeignKey('projects.id', ondelete='CASCADE'),
            nullable=False,
        ),
        sa.Column('code', sa.String(64), nullable=False),
        sa.Column('name', sa.String(200), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False),
        sa.Column('is_symmetric', sa.Boolean(), nullable=False),
        sa.UniqueConstraint('project_id', 'code', name='uq_link_type_code'),
        sa.UniqueConstraint('project_id', 'name', name='uq_link_type_name'),
    )
    op.create_index('ix_link_type_entries_project_id', 'link_type_entries', ['project_id'])
    entries = sa.table(
        'link_type_entries',
        sa.column('id', sa.Integer()),
        sa.column('project_id', sa.Integer()),
        sa.column('code', sa.String()),
        sa.column('name', sa.String()),
        sa.column('is_active', sa.Boolean()),
        sa.column('is_symmetric', sa.Boolean()),
    )
    ids = {}
    for project_id in bind.scalars(sa.text('SELECT id FROM projects')):
        for code, name in INITIAL:
            ids[project_id, code] = bind.execute(
                entries.insert()
                .values(
                    project_id=project_id,
                    code=code,
                    name=name,
                    is_active=True,
                    is_symmetric=code == 'CONTRADICTS',
                )
                .returning(entries.c.id)
            ).scalar_one()
    if bind.dialect.name == 'sqlite':
        op.execute(
            'ALTER TABLE links ADD COLUMN link_type_id INTEGER REFERENCES link_type_entries(id)'
        )
    else:
        op.add_column(
            'links', sa.Column('link_type_id', sa.Integer(), sa.ForeignKey('link_type_entries.id'))
        )
    op.create_table(
        'link_slots',
        sa.Column('source_id', sa.Integer(), sa.ForeignKey('requirements.id'), primary_key=True),
        sa.Column('target_id', sa.Integer(), sa.ForeignKey('requirements.id'), primary_key=True),
        sa.Column(
            'link_id', sa.Integer(), sa.ForeignKey('links.id', ondelete='CASCADE'), nullable=False
        ),
    )
    op.create_index('ix_link_slots_link_id', 'link_slots', ['link_id'])
    slots_table = sa.table(
        'link_slots', sa.column('source_id'), sa.column('target_id'), sa.column('link_id')
    )
    for identifier in duplicates:
        bind.execute(sa.text('DELETE FROM links WHERE id=:id'), {'id': identifier})
    for row, source, target, slots in survivors:
        bind.execute(
            sa.text(
                'UPDATE links SET source_requirement_id=:source, target_requirement_id=:target, '
                'link_type_id=:type_id WHERE id=:id'
            ),
            dict(
                source=source,
                target=target,
                type_id=ids[row['project_id'], row['code']],
                id=row['id'],
            ),
        )
        bind.execute(
            slots_table.insert(),
            [dict(source_id=s, target_id=t, link_id=row['id']) for s, t in slots],
        )
    logging.getLogger(__name__).info('Removed duplicate link IDs: %s', duplicates)


def downgrade() -> None:
    raise RuntimeError('Downgrade cannot restore merged duplicate links')
