"""Рассмотрение и инварианты согласованного процесса."""

import sqlalchemy as sa
from alembic import op

revision = '0008'
down_revision = '0007'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        'requirements',
        sa.Column('workflow_version', sa.Integer(), nullable=False, server_default='0'),
    )
    op.create_index(
        'uq_open_round_requirement',
        'approval_rounds',
        ['requirement_id'],
        unique=True,
        sqlite_where=sa.text("state = 'open'"),
        postgresql_where=sa.text("state = 'open'"),
    )
    with op.batch_alter_table('approval_decisions') as batch:
        batch.create_unique_constraint('uq_decision_round_user', ['round_id', 'user_id'])
    op.create_table(
        'proposal_reviews',
        sa.Column('id', sa.Integer(), primary_key=True),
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
        sa.Column('reviewer_user_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('reviewer_name', sa.String(200), nullable=False),
        sa.Column(
            'action',
            sa.Enum(
                'accept',
                'return',
                'reject',
                native_enum=False,
                create_constraint=True,
                name='review_action',
            ),
            nullable=False,
        ),
        sa.Column('comment', sa.Text(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
    )
    op.create_index('ix_proposal_reviews_proposal_id', 'proposal_reviews', ['proposal_id'])


def downgrade() -> None:
    raise RuntimeError('Downgrade would discard review history')
