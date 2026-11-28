"""Подключения Jira OAuth, общие гранты и привязки существующих задач."""

import sqlalchemy as sa
from alembic import op

revision = '0013'
down_revision = '0012'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'jira_grants',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('client_id', sa.String(300), nullable=False),
        sa.Column('account_id', sa.String(300), nullable=False),
        sa.Column('access', sa.Text(), nullable=False),
        sa.Column('refresh', sa.Text(), nullable=False),
        sa.Column('expires_at', sa.DateTime(), nullable=False),
        sa.Column('version', sa.Integer(), nullable=False, server_default='0'),
        sa.UniqueConstraint('client_id', 'account_id', name='uq_jira_grant_identity'),
    )
    op.create_table(
        'jira_connections',
        sa.Column(
            'project_id',
            sa.Integer(),
            sa.ForeignKey('projects.id', ondelete='CASCADE'),
            primary_key=True,
        ),
        sa.Column('grant_id', sa.Integer(), sa.ForeignKey('jira_grants.id'), nullable=False),
        sa.Column('cloud_id', sa.String(100), nullable=False),
        sa.Column('site_url', sa.String(300), nullable=False),
        sa.Column('remote_project_id', sa.String(100), nullable=False),
        sa.Column('remote_project_key', sa.String(100), nullable=False),
        sa.Column('version', sa.Integer(), nullable=False, server_default='0'),
    )
    op.create_table(
        'jira_oauth_states',
        sa.Column('digest', sa.String(64), primary_key=True),
        sa.Column(
            'project_id',
            sa.Integer(),
            sa.ForeignKey('projects.id', ondelete='CASCADE'),
            nullable=False,
        ),
        sa.Column(
            'session_digest',
            sa.String(64),
            sa.ForeignKey('login_sessions.token_digest', ondelete='CASCADE'),
            nullable=False,
        ),
        sa.Column('site_url', sa.String(300), nullable=False),
        sa.Column('project_key', sa.String(100), nullable=False),
        sa.Column('expires_at', sa.DateTime(), nullable=False),
    )
    op.create_index('ix_jira_oauth_states_expires_at', 'jira_oauth_states', ['expires_at'])
    op.create_table(
        'jira_bindings',
        sa.Column(
            'requirement_id',
            sa.Integer(),
            sa.ForeignKey('requirements.id', ondelete='CASCADE'),
            primary_key=True,
        ),
        sa.Column('issue_id', sa.String(100), primary_key=True),
        sa.Column('issue_key', sa.String(100), nullable=False),
    )


def downgrade() -> None:
    for name in ('jira_bindings', 'jira_oauth_states', 'jira_connections', 'jira_grants'):
        op.drop_table(name)
