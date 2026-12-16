"""Project overrides are optional. Existing settings inherit server limits."""

import sqlalchemy as sa
from alembic import op

revision = '0018'
down_revision = '0017'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('analysis_settings', sa.Column('context_limit', sa.Integer()))
    op.add_column('analysis_settings', sa.Column('context_max_bytes', sa.Integer()))
    op.add_column('analysis_settings', sa.Column('glossary', sa.JSON()))


def downgrade() -> None:
    for name in ('glossary', 'context_max_bytes', 'context_limit'):
        op.drop_column('analysis_settings', name)
