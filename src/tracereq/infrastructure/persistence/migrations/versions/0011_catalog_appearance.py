"""Визуальные атрибуты справочников без изменения назначений и снимков."""

import sqlalchemy as sa
from alembic import op

revision = '0011'
down_revision = '0010'
branch_labels = None
depends_on = None

TYPES = {
    'BUSINESS': ('БТ', '#7752a0'),
    'USER': ('ПТ', '#2468a0'),
    'FUNCTIONAL': ('ФТ', '#187a76'),
    'NON_FUNCTIONAL': ('НФТ', '#92620d'),
    'INTERFACE': ('ИТ', '#a4497e'),
}
LABELS = {'IMPLEMENTS': 'Р', 'DEPENDS_ON': 'З', 'CONTRADICTS': 'П'}


def upgrade() -> None:
    op.add_column('requirement_catalog_entries', sa.Column('short_label', sa.String(12)))
    op.add_column('requirement_catalog_entries', sa.Column('color', sa.String(7)))
    op.add_column('link_type_entries', sa.Column('short_label', sa.String(3)))
    bind = op.get_bind()
    rows = (
        bind.execute(
            sa.text(
                "SELECT id, code, name FROM requirement_catalog_entries WHERE kind='requirement_type'"
            )
        )
        .mappings()
        .all()
    )
    for row in rows:
        label, color = TYPES.get(
            row['code'],
            (
                ''.join(part[0] for part in row['name'].split() if part)[:3].upper() or 'Т',
                '#526f8a',
            ),
        )
        bind.execute(
            sa.text(
                'UPDATE requirement_catalog_entries SET short_label=:label, color=:color WHERE id=:id'
            ),
            {'id': row['id'], 'label': label, 'color': color},
        )
    rows = (
        bind.execute(
            sa.text(
                'SELECT id, project_id, code, name FROM link_type_entries ORDER BY project_id, id'
            )
        )
        .mappings()
        .all()
    )
    used: dict[int, set[str]] = {}
    for row in rows:
        if row['code'] in LABELS:
            used.setdefault(row['project_id'], set()).add(LABELS[row['code']])
    for row in rows:
        labels = used.setdefault(row['project_id'], set())
        if row['code'] in LABELS:
            label = LABELS[row['code']]
        else:
            label = ''.join(part[0] for part in row['name'].split() if part)[:3].upper() or 'С'
            number = 0
            while label in labels:
                number += 1
                value, label = number, ''
                while value:
                    value, digit = divmod(value, 36)
                    label = '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ'[digit] + label
                if len(label) > 3:
                    raise RuntimeError('Нет свободного короткого обозначения для прежних типов')
            labels.add(label)
        bind.execute(
            sa.text('UPDATE link_type_entries SET short_label=:label WHERE id=:id'),
            {'id': row['id'], 'label': label},
        )
    op.create_index(
        'uq_link_type_short_label', 'link_type_entries', ['project_id', 'short_label'], unique=True
    )


def downgrade() -> None:
    op.drop_index('uq_link_type_short_label', table_name='link_type_entries')
    op.drop_column('link_type_entries', 'short_label')
    op.drop_column('requirement_catalog_entries', 'color')
    op.drop_column('requirement_catalog_entries', 'short_label')
