"""Хранение настроек согласования, раундов и журнала решений."""

import sqlalchemy as sa
from alembic import op

revision = '0007'
down_revision = '0006'
branch_labels = None
depends_on = None


def mode_type(name: str) -> sa.Enum:
    return sa.Enum('all', 'one', native_enum=False, create_constraint=True, name=name)


def upgrade() -> None:
    op.create_table(
        'approval_configurations',
        sa.Column(
            'proposal_id',
            sa.Integer(),
            sa.ForeignKey('requirement_proposals.id', ondelete='CASCADE'),
            primary_key=True,
        ),
        sa.Column('mode', mode_type('approval_config_mode')),
        sa.Column('version', sa.Integer(), nullable=False),
    )
    op.create_table(
        'approval_configuration_members',
        sa.Column(
            'proposal_id',
            sa.Integer(),
            sa.ForeignKey('approval_configurations.proposal_id', ondelete='CASCADE'),
            primary_key=True,
        ),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id'), primary_key=True),
    )
    op.create_table(
        'approval_rounds',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column(
            'requirement_id',
            sa.Integer(),
            sa.ForeignKey('requirements.id', ondelete='CASCADE'),
            nullable=False,
        ),
        sa.Column(
            'proposal_id',
            sa.Integer(),
            sa.ForeignKey('requirement_proposals.id', ondelete='CASCADE'),
            nullable=False,
        ),
        sa.Column(
            'revision_id',
            sa.Integer(),
            sa.ForeignKey('requirement_revisions.id', ondelete='CASCADE'),
            nullable=False,
        ),
        sa.Column('mode', mode_type('approval_round_mode'), nullable=False),
        sa.Column('state', sa.String(32), nullable=False),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('started_by_user_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('started_by_name', sa.String(200), nullable=False),
        sa.Column('started_at', sa.DateTime(), nullable=False),
        sa.Column('finished_at', sa.DateTime()),
    )
    for column in ('requirement_id', 'proposal_id'):
        op.create_index(f'ix_approval_rounds_{column}', 'approval_rounds', [column])
    op.create_table(
        'approval_round_members',
        sa.Column(
            'round_id',
            sa.Integer(),
            sa.ForeignKey('approval_rounds.id', ondelete='CASCADE'),
            primary_key=True,
        ),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id'), primary_key=True),
        sa.Column('username', sa.String(200), nullable=False),
    )
    op.create_table(
        'approval_decisions',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column(
            'round_id',
            sa.Integer(),
            sa.ForeignKey('approval_rounds.id', ondelete='CASCADE'),
            nullable=False,
        ),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('username', sa.String(200), nullable=False),
        sa.Column(
            'action',
            sa.Enum(
                'approve',
                'return',
                'reject',
                native_enum=False,
                create_constraint=True,
                name='approval_action',
            ),
            nullable=False,
        ),
        sa.Column('comment', sa.Text(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
    )
    op.create_index('ix_approval_decisions_round_id', 'approval_decisions', ['round_id'])


def downgrade() -> None:
    raise RuntimeError('Downgrade would discard approval decisions')
