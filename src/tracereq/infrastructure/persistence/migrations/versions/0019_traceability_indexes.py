"""Index both link endpoints and requirement history for scoped reads and cleanup."""

from alembic import op

revision = '0019'
down_revision = '0018'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index('ix_links_source_requirement_id', 'links', ['source_requirement_id'])
    op.create_index('ix_links_target_requirement_id', 'links', ['target_requirement_id'])
    op.create_index(
        'ix_requirement_history_requirement_id', 'requirement_history', ['requirement_id']
    )


def downgrade() -> None:
    op.drop_index('ix_requirement_history_requirement_id', table_name='requirement_history')
    op.drop_index('ix_links_target_requirement_id', table_name='links')
    op.drop_index('ix_links_source_requirement_id', table_name='links')
