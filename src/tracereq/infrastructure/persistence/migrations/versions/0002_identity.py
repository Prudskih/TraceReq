"""Пользователи, локальные сеансы и устойчивые ссылки авторства."""

import sqlalchemy as sa
from alembic import op

revision = '0002'
down_revision = '0001'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'users',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('issuer', sa.String(2048), nullable=False),
        sa.Column('subject', sa.String(255), nullable=False),
        sa.Column('username', sa.String(200), nullable=False),
        sa.UniqueConstraint('issuer', 'subject', name='uq_users_external_identity'),
    )
    op.create_table(
        'login_sessions',
        sa.Column('token_digest', sa.String(64), primary_key=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('csrf_token', sa.String(64), nullable=False),
        sa.Column('expires_at', sa.DateTime(), nullable=False),
    )
    op.create_index('ix_login_sessions_expires_at', 'login_sessions', ['expires_at'])
    # ADD COLUMN with a nullable REFERENCES works on both SQLite and PostgreSQL,
    # without rebuilding parent tables which may already have dependent rows.
    if op.get_bind().dialect.name == 'sqlite':
        op.execute(
            'ALTER TABLE requirements ADD COLUMN author_user_id INTEGER REFERENCES users(id)'
        )
        op.execute(
            'ALTER TABLE requirement_history ADD COLUMN changed_by_user_id INTEGER REFERENCES users(id)'
        )
    else:
        op.add_column(
            'requirements',
            sa.Column('author_user_id', sa.Integer(), sa.ForeignKey('users.id')),
        )
        op.add_column(
            'requirement_history',
            sa.Column('changed_by_user_id', sa.Integer(), sa.ForeignKey('users.id')),
        )


def downgrade() -> None:
    op.drop_column('requirement_history', 'changed_by_user_id')
    op.drop_column('requirements', 'author_user_id')
    op.drop_index('ix_login_sessions_expires_at', table_name='login_sessions')
    op.drop_table('login_sessions')
    op.drop_table('users')
