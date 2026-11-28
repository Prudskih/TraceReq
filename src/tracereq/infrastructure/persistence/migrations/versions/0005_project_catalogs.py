"""Проектные справочники и ссылки текущих требований."""

import sqlalchemy as sa
from alembic import op

revision = '0005'
down_revision = '0004'
branch_labels = None
depends_on = None

INITIAL = {
    'requirement_type': [
        ('BUSINESS', 'Бизнес-требование'),
        ('FUNCTIONAL', 'Функциональное требование'),
        ('NON_FUNCTIONAL', 'Нефункциональное требование'),
        ('USER', 'Пользовательское требование'),
        ('INTERFACE', 'Требование к интерфейсу'),
    ],
    'priority': [
        ('LOW', 'Низкий'),
        ('MEDIUM', 'Средний'),
        ('HIGH', 'Высокий'),
        ('CRITICAL', 'Критический'),
    ],
    'status': [
        ('DRAFT', 'Черновик'),
        ('IN_PROGRESS', 'В работе'),
        ('REVIEW', 'На проверке'),
        ('APPROVED', 'Утверждено'),
        ('REJECTED', 'Отклонено'),
    ],
}


def upgrade() -> None:
    op.create_table(
        'requirement_catalog_entries',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column(
            'project_id',
            sa.Integer(),
            sa.ForeignKey('projects.id', ondelete='CASCADE'),
            nullable=False,
        ),
        sa.Column(
            'kind',
            sa.Enum(
                'requirement_type',
                'priority',
                'status',
                name='catalog_kind',
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column('code', sa.String(64), nullable=False),
        sa.Column('name', sa.String(200), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False),
        sa.UniqueConstraint('project_id', 'kind', 'code', name='uq_catalog_code'),
        sa.UniqueConstraint('project_id', 'kind', 'name', name='uq_catalog_name'),
    )
    op.create_index(
        'ix_requirement_catalog_entries_project_id', 'requirement_catalog_entries', ['project_id']
    )
    bind = op.get_bind()
    table = sa.table(
        'requirement_catalog_entries',
        sa.column('project_id', sa.Integer()),
        sa.column('kind', sa.String()),
        sa.column('code', sa.String()),
        sa.column('name', sa.String()),
        sa.column('is_active', sa.Boolean()),
    )
    for project_id in bind.scalars(sa.text('SELECT id FROM projects')):
        bind.execute(
            table.insert(),
            [
                dict(project_id=project_id, kind=kind, code=code, name=name, is_active=True)
                for kind, values in INITIAL.items()
                for code, name in values
            ],
        )
    for field in ('requirement_type', 'priority', 'status'):
        if bind.dialect.name == 'sqlite':
            op.execute(
                f'ALTER TABLE requirements ADD COLUMN {field}_id INTEGER REFERENCES requirement_catalog_entries(id)'
            )
        else:
            op.add_column(
                'requirements',
                sa.Column(
                    field + '_id', sa.Integer(), sa.ForeignKey('requirement_catalog_entries.id')
                ),
            )
        default = {'priority': 'MEDIUM', 'status': 'DRAFT', 'requirement_type': 'FUNCTIONAL'}[field]
        bind.execute(
            sa.text(
                f'UPDATE requirements SET {field}_id = '
                '(SELECT id FROM requirement_catalog_entries c WHERE c.project_id = requirements.project_id '
                f'AND c.kind = :kind AND c.code = COALESCE(CAST(requirements.{field} AS VARCHAR), :default))'
            ),
            {'kind': field, 'default': default},
        )


def downgrade() -> None:
    for field in ('status_id', 'priority_id', 'requirement_type_id'):
        op.drop_column('requirements', field)
    op.drop_index(
        'ix_requirement_catalog_entries_project_id', table_name='requirement_catalog_entries'
    )
    op.drop_table('requirement_catalog_entries')
