"""Автор архивации и индекс для поиска требований с истёкшим сроком хранения."""

from alembic import op

revision = '0017'
down_revision = '0016'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # An inline reference works on SQLite without rebuilding the requirements table.
    op.execute(
        'ALTER TABLE requirements ADD COLUMN archived_by_user_id INTEGER REFERENCES users(id)'
    )
    op.create_index('ix_requirements_archived_at_id', 'requirements', ['archived_at', 'id'])


def downgrade() -> None:
    op.drop_index('ix_requirements_archived_at_id', table_name='requirements')
    op.drop_column('requirements', 'archived_by_user_id')
