"""Keep pre-upgrade sessions bounded by their original expiry."""

import sqlalchemy as sa
from alembic import op

revision = '0020'
down_revision = '0019'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('login_sessions', sa.Column('identity_expires_at', sa.DateTime()))
    op.add_column('login_sessions', sa.Column('idle_expires_at', sa.DateTime()))
    op.create_index('ix_login_sessions_idle_expires_at', 'login_sessions', ['idle_expires_at'])


def downgrade() -> None:
    # An older binary cannot enforce the idle limit or revalidate long sessions.
    op.execute('DELETE FROM login_sessions WHERE identity_expires_at IS NOT NULL')
    op.drop_index('ix_login_sessions_idle_expires_at', table_name='login_sessions')
    op.drop_column('login_sessions', 'idle_expires_at')
    op.drop_column('login_sessions', 'identity_expires_at')
