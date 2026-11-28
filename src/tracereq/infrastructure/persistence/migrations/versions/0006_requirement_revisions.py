"""Независимые предложения и неизменяемые редакции требований."""

import sqlalchemy as sa
from alembic import op

revision = '0006'
down_revision = '0005'
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    sqlite = bind.dialect.name == 'sqlite'
    op.add_column(
        'requirements',
        sa.Column('source_participants', sa.JSON(), nullable=False, server_default='[]'),
    )
    op.add_column(
        'requirements',
        sa.Column('creator_role', sa.String(32), nullable=False, server_default='legacy'),
    )
    op.create_table(
        'requirement_proposals',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column(
            'requirement_id',
            sa.Integer(),
            sa.ForeignKey('requirements.id', ondelete='CASCADE'),
            nullable=False,
        ),
        sa.Column(
            'base_revision_id',
            sa.Integer(),
            *(
                [
                    sa.ForeignKey(
                        'requirement_revisions.id',
                        name='fk_proposal_base_revision',
                        ondelete='SET NULL',
                    )
                ]
                if sqlite
                else []
            ),
        ),
        sa.Column(
            'head_revision_id',
            sa.Integer(),
            *(
                [
                    sa.ForeignKey(
                        'requirement_revisions.id',
                        name='fk_proposal_head_revision',
                        ondelete='SET NULL',
                    )
                ]
                if sqlite
                else []
            ),
        ),
        sa.Column('created_by_user_id', sa.Integer(), sa.ForeignKey('users.id')),
        sa.Column('creator_name', sa.String(200), nullable=False),
        sa.Column('creator_role', sa.String(32), nullable=False),
        sa.Column('review_state', sa.String(32), nullable=False),
        sa.Column('created_at', sa.DateTime()),
    )
    op.create_index(
        'ix_requirement_proposals_requirement_id', 'requirement_proposals', ['requirement_id']
    )
    op.create_table(
        'requirement_revisions',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column(
            'requirement_id',
            sa.Integer(),
            sa.ForeignKey('requirements.id', ondelete='CASCADE'),
            nullable=False,
        ),
        sa.Column(
            'proposal_id',
            sa.Integer(),
            sa.ForeignKey('requirement_proposals.id', ondelete='CASCADE'),
            nullable=False,
        ),
        sa.Column('number', sa.Integer(), nullable=False),
        sa.Column('editor_user_id', sa.Integer(), sa.ForeignKey('users.id')),
        sa.Column('editor_name', sa.String(200), nullable=False),
        sa.Column('created_at', sa.DateTime()),
        sa.Column('content', sa.JSON(), nullable=False),
        sa.UniqueConstraint('proposal_id', 'number', name='uq_proposal_revision_number'),
    )
    op.create_index(
        'ix_requirement_revisions_requirement_id', 'requirement_revisions', ['requirement_id']
    )
    if not sqlite:
        for name in ('base', 'head'):
            op.create_foreign_key(
                f'fk_proposal_{name}_revision',
                'requirement_proposals',
                'requirement_revisions',
                [f'{name}_revision_id'],
                ['id'],
                ondelete='SET NULL',
            )
    for field, table in (
        ('primary_proposal_id', 'requirement_proposals'),
        ('active_revision_id', 'requirement_revisions'),
    ):
        if sqlite:
            op.execute(
                f'ALTER TABLE requirements ADD COLUMN {field} INTEGER REFERENCES {table}(id)'
            )
        else:
            name = (
                'fk_requirement_primary_proposal'
                if field == 'primary_proposal_id'
                else 'fk_requirement_active_revision'
            )
            op.add_column(
                'requirements',
                sa.Column(
                    field,
                    sa.Integer(),
                    sa.ForeignKey(f'{table}.id', name=name),
                ),
            )
    metadata = sa.MetaData()
    requirements = sa.Table('requirements', metadata, autoload_with=bind)
    proposals = sa.Table('requirement_proposals', metadata, autoload_with=bind)
    revisions = sa.Table('requirement_revisions', metadata, autoload_with=bind)
    catalogs = sa.Table('requirement_catalog_entries', metadata, autoload_with=bind)
    entries = {entry['id']: entry for entry in bind.execute(sa.select(catalogs)).mappings()}
    for row in bind.execute(sa.select(requirements)).mappings().all():
        content = dict(
            title=row['title'],
            description=row['description'] or '',
            sources=[],
            legacy_source=row['source'] or '',
        )
        for field in ('requirement_type', 'priority', 'status'):
            entry = entries[row[field + '_id']]
            content.update(
                {field: entry['name'], field + '_id': entry['id'], field + '_code': entry['code']}
            )
        proposal_id = bind.execute(
            proposals.insert()
            .values(
                requirement_id=row['id'],
                created_by_user_id=row['author_user_id'],
                creator_name=row['author'] or '',
                creator_role='legacy',
                review_state='approved' if row['status'] == 'APPROVED' else 'draft',
                created_at=row['created_at'],
            )
            .returning(proposals.c.id)
        ).scalar_one()
        revision_id = bind.execute(
            revisions.insert()
            .values(
                requirement_id=row['id'],
                proposal_id=proposal_id,
                number=1,
                editor_user_id=row['author_user_id'],
                editor_name=row['author'] or '',
                created_at=row['updated_at'],
                content=content,
            )
            .returning(revisions.c.id)
        ).scalar_one()
        bind.execute(
            proposals.update()
            .where(proposals.c.id == proposal_id)
            .values(head_revision_id=revision_id)
        )
        bind.execute(
            requirements.update()
            .where(requirements.c.id == row['id'])
            .values(
                primary_proposal_id=proposal_id,
                active_revision_id=revision_id if row['status'] == 'APPROVED' else None,
            )
        )


def downgrade() -> None:
    raise RuntimeError('Downgrade would discard immutable requirement revisions')
