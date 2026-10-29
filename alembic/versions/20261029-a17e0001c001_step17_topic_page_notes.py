"""step17 increment 1: topic page human notes (spec §20.3)

Revision ID: a17e0001c001
Revises: 5a6b7c8d9e0f
Create Date: 2026-10-29 08:00:00.000000

Adds ``topic_page_notes`` (spec §20.3 "Keep human-authored interpretation
separate from generated sections" — separate human-note blocks). Each note
belongs to one page and one named section (a §20.1 section key). Note rows
are the ONLY human-authored content on a page: generated page versions
(inc 2+) never embed note text, so regeneration cannot overwrite a note —
separation by construction. A note's ``id`` is stable across edits
(inc 1 edit = UPDATE the row's ``note`` text), so other references to the
note stay valid.

Downgrade drops the table.
"""

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = 'a17e0001c001'
down_revision = '5a6b7c8d9e0f'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'topic_page_notes',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('topic_page_id', sa.UUID(), nullable=False),
        sa.Column('section', sa.String(length=64), nullable=False),
        sa.Column('note', sa.Text(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('created_by', sa.UUID(), nullable=True),
        sa.Column('schema_version', sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ['topic_page_id'],
            ['topic_pages.id'],
            ondelete='CASCADE',
        ),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(
        'ix_topic_page_notes_page_section',
        'topic_page_notes',
        ['topic_page_id', 'section'],
    )


def downgrade() -> None:
    op.drop_index('ix_topic_page_notes_page_section', table_name='topic_page_notes')
    op.drop_table('topic_page_notes')
