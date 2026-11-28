"""Начальная схема существующих прикладных сценариев.

Revision ID: 0001
Revises: none
"""

import sqlalchemy as sa
from alembic import op

revision = '0001'
down_revision = None
branch_labels = None
depends_on = None

# Значения фиксируются в миграции, без импорта изменяемых доменных Enum.
requirement_type = sa.Enum(
    'BUSINESS', 'FUNCTIONAL', 'NON_FUNCTIONAL', 'USER', 'INTERFACE', name='requirementtype'
)
requirement_status = sa.Enum(
    'DRAFT', 'IN_PROGRESS', 'REVIEW', 'APPROVED', 'REJECTED', name='requirementstatus'
)
priority = sa.Enum('LOW', 'MEDIUM', 'HIGH', 'CRITICAL', name='priority')
link_type = sa.Enum('IMPLEMENTS', 'DEPENDS_ON', 'CONTRADICTS', name='linktype')


def upgrade() -> None:
    op.create_table(
        'projects',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('name', sa.String(200), nullable=False, unique=True),
        sa.Column('description', sa.String(1000), nullable=False),
        sa.Column('created_at', sa.DateTime()),
    )
    op.create_table(
        'requirements',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('project_id', sa.Integer(), sa.ForeignKey('projects.id'), nullable=False),
        sa.Column('title', sa.String(500), nullable=False),
        sa.Column('description', sa.Text()),
        sa.Column('requirement_type', requirement_type, nullable=False),
        sa.Column('status', requirement_status),
        sa.Column('priority', priority),
        sa.Column('source', sa.String(500)),
        sa.Column('author', sa.String(200)),
        sa.Column('created_at', sa.DateTime()),
        sa.Column('updated_at', sa.DateTime()),
    )
    op.create_index('ix_requirements_project_id', 'requirements', ['project_id'])
    op.create_table(
        'links',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column(
            'source_requirement_id', sa.Integer(), sa.ForeignKey('requirements.id'), nullable=False
        ),
        sa.Column(
            'target_requirement_id', sa.Integer(), sa.ForeignKey('requirements.id'), nullable=False
        ),
        sa.Column('link_type', link_type, nullable=False),
    )
    op.create_table(
        'requirement_history',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('requirement_id', sa.Integer(), sa.ForeignKey('requirements.id'), nullable=False),
        sa.Column('changed_by', sa.String(200)),
        sa.Column('changed_at', sa.DateTime()),
        sa.Column('change_type', sa.String(50)),
        sa.Column('old_values', sa.JSON()),
        sa.Column('new_values', sa.JSON()),
    )


def downgrade() -> None:
    op.drop_table('requirement_history')
    op.drop_table('links')
    op.drop_index('ix_requirements_project_id', table_name='requirements')
    op.drop_table('requirements')
    op.drop_table('projects')
    for enum in (link_type, priority, requirement_status, requirement_type):
        enum.drop(op.get_bind(), checkfirst=True)
