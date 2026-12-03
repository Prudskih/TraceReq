"""Подключения Git проекта."""

import sqlalchemy as sa
from alembic import op

revision = '0016'
down_revision = '0015'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'git_repositories',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column(
            'project_id',
            sa.Integer(),
            sa.ForeignKey('projects.id', ondelete='CASCADE'),
            nullable=False,
        ),
        sa.Column('name', sa.String(120), nullable=False),
        sa.Column('url', sa.String(500), nullable=False),
        sa.Column('username', sa.String(200), nullable=False),
        sa.Column('encrypted_token', sa.Text()),
        sqlite_autoincrement=True,
    )
    op.create_index('ix_git_repositories_project_id', 'git_repositories', ['project_id'])


def downgrade() -> None:
    op.drop_index('ix_git_repositories_project_id', table_name='git_repositories')
    op.drop_table('git_repositories')
