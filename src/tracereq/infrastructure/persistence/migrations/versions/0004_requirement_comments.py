"""Неизменяемые комментарии требований."""

import sqlalchemy as sa
from alembic import op

revision = '0004'
down_revision = '0003'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'requirement_comments',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column(
            'requirement_id',
            sa.Integer(),
            sa.ForeignKey('requirements.id', ondelete='CASCADE'),
            nullable=False,
        ),
        sa.Column('author_user_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('author_name', sa.String(200), nullable=False),
        sa.Column('text', sa.Text(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
    )
    op.create_index(
        'ix_requirement_comments_requirement_id', 'requirement_comments', ['requirement_id']
    )


def downgrade() -> None:
    op.drop_index('ix_requirement_comments_requirement_id', table_name='requirement_comments')
    op.drop_table('requirement_comments')
