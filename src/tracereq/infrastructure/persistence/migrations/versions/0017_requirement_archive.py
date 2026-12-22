"""Автор архивации и индекс для поиска требований с истёкшим сроком хранения."""

import sqlalchemy as sa
from alembic import op

revision = '0017'
down_revision = '0016'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        'requirements',
        sa.Column('archived_by_user_id', sa.Integer(), sa.ForeignKey('users.id')),
    )
    op.create_index('ix_requirements_archived_at_id', 'requirements', ['archived_at', 'id'])


def downgrade() -> None:
    op.drop_index('ix_requirements_archived_at_id', table_name='requirements')
    op.drop_column('requirements', 'archived_by_user_id')
