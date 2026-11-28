"""Роль редактора, база изменения и эскалации."""

import sqlalchemy as sa
from alembic import op

revision = '0009'
down_revision = '0008'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        'requirement_revisions',
        sa.Column('editor_role', sa.String(32), nullable=False, server_default='legacy'),
    )
    if op.get_bind().dialect.name == 'sqlite':
        op.execute(
            'ALTER TABLE requirement_revisions ADD COLUMN base_active_revision_id INTEGER REFERENCES requirement_revisions(id)'
        )
    else:
        op.add_column(
            'requirement_revisions',
            sa.Column(
                'base_active_revision_id',
                sa.Integer(),
                sa.ForeignKey('requirement_revisions.id', name='fk_revision_base_active'),
            ),
        )
    op.create_table(
        'requirement_escalations',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column(
            'requirement_id',
            sa.Integer(),
            sa.ForeignKey('requirements.id', ondelete='CASCADE'),
            nullable=False,
        ),
        sa.Column(
            'base_active_revision_id',
            sa.Integer(),
            sa.ForeignKey('requirement_revisions.id', ondelete='CASCADE'),
        ),
        sa.Column(
            'target_revision_id',
            sa.Integer(),
            sa.ForeignKey('requirement_revisions.id', ondelete='CASCADE'),
        ),
        sa.Column('initiator_user_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('initiator_name', sa.String(200), nullable=False),
        sa.Column('reason', sa.Text(), nullable=False),
        sa.Column('state', sa.String(32), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('closed_at', sa.DateTime()),
        sa.Column('closed_by_user_id', sa.Integer(), sa.ForeignKey('users.id')),
        sa.Column('closed_by_name', sa.String(200)),
        sa.Column('resolution', sa.String(32)),
        sa.Column('resolution_reason', sa.Text()),
        sa.Column(
            'published_revision_id',
            sa.Integer(),
            sa.ForeignKey('requirement_revisions.id', ondelete='CASCADE'),
        ),
    )
    op.create_index(
        'ix_requirement_escalations_requirement_id', 'requirement_escalations', ['requirement_id']
    )
    op.create_index(
        'uq_open_escalation_requirement',
        'requirement_escalations',
        ['requirement_id'],
        unique=True,
        sqlite_where=sa.text("state = 'open'"),
        postgresql_where=sa.text("state = 'open'"),
    )


def downgrade() -> None:
    raise RuntimeError('Downgrade would discard change provenance and escalation history')
