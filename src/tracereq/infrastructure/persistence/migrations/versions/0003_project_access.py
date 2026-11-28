"""Членство, совмещение проектных ролей и право создания проектов."""

import sqlalchemy as sa
from alembic import op

revision = '0003'
down_revision = '0002'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        'login_sessions',
        sa.Column('is_system_admin', sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_table(
        'project_creation_grants',
        sa.Column(
            'user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='CASCADE'), primary_key=True
        ),
    )
    op.create_table(
        'project_memberships',
        sa.Column(
            'project_id',
            sa.Integer(),
            sa.ForeignKey('projects.id', ondelete='CASCADE'),
            primary_key=True,
        ),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id'), primary_key=True),
    )
    op.create_index('ix_project_memberships_user_id', 'project_memberships', ['user_id'])
    op.create_table(
        'project_membership_roles',
        sa.Column('project_id', sa.Integer(), primary_key=True),
        sa.Column('user_id', sa.Integer(), primary_key=True),
        sa.Column(
            'role',
            sa.Enum(
                'product_owner',
                'analyst',
                'lead_analyst',
                'team_member',
                'external_stakeholder',
                name='project_role',
                native_enum=False,
                create_constraint=True,
            ),
            primary_key=True,
        ),
        sa.ForeignKeyConstraint(
            ['project_id', 'user_id'],
            ['project_memberships.project_id', 'project_memberships.user_id'],
            name='fk_membership_roles_membership',
            ondelete='CASCADE',
        ),
    )


def downgrade() -> None:
    op.drop_table('project_membership_roles')
    op.drop_index('ix_project_memberships_user_id', table_name='project_memberships')
    op.drop_table('project_memberships')
    op.drop_table('project_creation_grants')
    op.drop_column('login_sessions', 'is_system_admin')
