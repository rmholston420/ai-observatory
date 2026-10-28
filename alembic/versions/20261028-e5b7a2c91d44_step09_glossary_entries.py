"""step09 increment 2: versioned terminology glossary (spec §13.6)

Revision ID: e5b7a2c91d44
Revises: 9a3f5c1d8e02
Create Date: 2026-10-28 04:00:00.000000

Adds ``glossary_entries``: the terminology glossary for the translation
pipeline (spec §13.6). Fields carried from the spec: source_term,
source_language, preferred_english, alternate_english, domain, entity_id,
do_not_translate, evidence, glossary_revision.

Versioning (spec: "glossary changes must be versioned"):
- ``glossary_revision`` is part of the identity: a row is unique on
  (workspace_id, source_term, source_language, glossary_revision), so
  upserting the same revision is idempotent while a new revision is a NEW
  append-only row.
- ``superseded_by`` is a self-FK pointing at the newer row that replaced a
  given one; the latest active row has NULL. History is never rewritten.
- ``entity_id`` has NO FK: entities are Step 10 (spec ordering), so the
  column exists now, nullable, unlinked.

``evidence`` (JSONB) records source provenance: doc/version/block refs that
justify the entry.

Downgrade drops the table and its index.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

# revision identifiers, used by Alembic.
revision = 'e5b7a2c91d44'
down_revision = '9a3f5c1d8e02'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'glossary_entries',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('workspace_id', sa.UUID(), nullable=False),
        sa.Column('source_term', sa.Text(), nullable=False),
        sa.Column('source_language', sa.String(length=32), nullable=False),
        sa.Column('preferred_english', sa.Text(), nullable=False),
        sa.Column(
            'alternate_english',
            JSONB,
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column('domain', sa.String(length=128), nullable=True),
        # No FK: entities arrive in Step 10 (spec ordering).
        sa.Column('entity_id', sa.UUID(), nullable=True),
        sa.Column('do_not_translate', sa.Boolean(), server_default=sa.text('false'), nullable=False),
        sa.Column(
            'evidence',
            JSONB,
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column('glossary_revision', sa.String(length=128), nullable=False),
        sa.Column('superseded_by', sa.UUID(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('created_by', sa.UUID(), nullable=True),
        sa.Column('schema_version', sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ['workspace_id'],
            ['workspaces.id'],
            ondelete='RESTRICT',
        ),
        sa.ForeignKeyConstraint(
            ['superseded_by'],
            ['glossary_entries.id'],
            ondelete='RESTRICT',
        ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint(
            'workspace_id',
            'source_term',
            'source_language',
            'glossary_revision',
            name='uq_glossary_entries_term_language_revision',
        ),
    )
    op.create_index(
        'ix_glossary_entries_workspace_term',
        'glossary_entries',
        ['workspace_id', 'source_term', 'source_language'],
    )


def downgrade() -> None:
    op.drop_index('ix_glossary_entries_workspace_term', table_name='glossary_entries')
    op.drop_table('glossary_entries')
