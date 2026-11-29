"""Настройки анализа проекта без хранения отчётов и учётных данных ChatGPT."""

import sqlalchemy as sa
from alembic import op

revision = '0014'
down_revision = '0013'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'analysis_settings',
        sa.Column(
            'project_id',
            sa.Integer(),
            sa.ForeignKey('projects.id', ondelete='CASCADE'),
            primary_key=True,
        ),
        sa.Column('enabled', sa.Boolean(), nullable=False),
        sa.Column('model', sa.String(100), nullable=False),
    )


def downgrade() -> None:
    op.drop_table('analysis_settings')
