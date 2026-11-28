"""Отображаемое имя из проверенного профиля OIDC; прежние личности сохраняются."""

import sqlalchemy as sa
from alembic import op

revision = '0012'
down_revision = '0011'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('users', sa.Column('display_name', sa.String(300), nullable=True))


def downgrade() -> None:
    op.drop_column('users', 'display_name')
