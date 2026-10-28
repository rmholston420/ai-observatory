"""step10 increment 1: stable external identities + exact content dedup (spec §14.1)

Revision ID: f1a2b3c4d5e6
Revises: e5b7a2c91d44
Create Date: 2026-10-28 08:25:00.000000

Adds ``external_identities`` (spec §14.1, level "Identity"): one row per
(workspace, external system, normalized id). ``normalized_id`` is the
deterministic normalization of the raw identifier (see
``ai_observatory.dedup.identity.normalize_external_id``), so re-observing the
same identity upserts instead of creating a second row; ``first_seen_at`` is
never rewritten.

Adds ``origin_evidence`` (spec §14.3 "Store the evidence supporting the
relation"): evidence rows referencing ``origin_links``. The existing
``origin_links.relation`` column is intentionally UNCHANGED (it stays
String(32), no CHECK existed); the relation vocabulary is widened in code
only (``RELATIONS`` in ``ai_observatory.dedup.identity``), which the column's
width already accepts.

Downgrade drops both tables.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

# revision identifiers, used by Alembic.
revision = 'f1a2b3c4d5e6'
down_revision = 'e5b7a2c91d44'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'external_identities',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('workspace_id', sa.UUID(), nullable=False),
        sa.Column('document_id', sa.UUID(), nullable=False),
        sa.Column('external_system', sa.String(length=64), nullable=False),
        sa.Column('external_id', sa.String(length=512), nullable=False),
        sa.Column('normalized_id', sa.String(length=512), nullable=False),
        sa.Column('first_seen_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('last_seen_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('schema_version', sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ['workspace_id'],
            ['workspaces.id'],
            ondelete='RESTRICT',
        ),
        sa.ForeignKeyConstraint(
            ['document_id'],
            ['documents.id'],
            ondelete='CASCADE',
        ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint(
            'workspace_id',
            'external_system',
            'normalized_id',
            name='uq_external_identities_system_normalized',
        ),
    )
    op.create_index(
        'ix_external_identities_document',
        'external_identities',
        ['document_id'],
    )
    op.create_table(
        'origin_evidence',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('origin_link_id', sa.UUID(), nullable=False),
        sa.Column(
            'evidence_kind',
            sa.String(length=32),
            nullable=False,
        ),  # url_match|external_id_match|canonical_url_match|content_hash_match|fingerprint_match|translator_declaration
        sa.Column('detail', JSONB, server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ['origin_link_id'],
            ['origin_links.id'],
            ondelete='CASCADE',
        ),
        sa.PrimaryKeyConstraint('id'),
    )


def downgrade() -> None:
    op.drop_table('origin_evidence')
    op.drop_index('ix_external_identities_document', table_name='external_identities')
    op.drop_table('external_identities')
