"""step10 increment 2: near-duplicate candidates + event clusters (spec §14.1)

Revision ID: b3c4d5e6f7a8
Revises: f1a2b3c4d5e6
Create Date: 2026-10-28 14:10:00.000000

Widens the ``external_identities`` unique constraint to
(workspace, external_system, normalized_id, document_id): distinct documents
observed under the same identity (e.g. the same arXiv id on a reprint) each
keep their own row; clustering groups by (system, normalized_id) across them.
An identity row observed before this migration is re-observed idempotently
under the wider key.

Adds ``near_duplicate_candidates`` (spec §14.1, level "Near duplicate"):
SimHash candidate pairs of document versions. Candidates are proposals only
(spec §14.2); exactly one row per unordered pair (version_a_id < version_b_id
by UUID text, enforced in code).

Adds ``event_cluster_members`` (spec §14.1, level "Event"): document
membership in event clusters that live in ``origin_groups`` (the existing
container — no parallel cluster table). Unique (cluster_id, document_id).

Downgrade drops the two new tables and restores the narrower constraint.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

# revision identifiers, used by Alembic.
revision = 'b3c4d5e6f7a8'
down_revision = 'f1a2b3c4d5e6'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Widen the identity unique constraint to include document_id.
    op.drop_constraint(
        'uq_external_identities_system_normalized',
        'external_identities',
        type_='unique',
    )
    op.create_unique_constraint(
        'uq_external_identities_system_normalized',
        'external_identities',
        ['workspace_id', 'external_system', 'normalized_id', 'document_id'],
    )
    op.create_table(
        'near_duplicate_candidates',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('workspace_id', sa.UUID(), nullable=False),
        sa.Column('version_a_id', sa.UUID(), nullable=False),
        sa.Column('version_b_id', sa.UUID(), nullable=False),
        sa.Column('fingerprint_a', sa.String(length=16), nullable=False),
        sa.Column('fingerprint_b', sa.String(length=16), nullable=False),
        sa.Column('hamming_distance', sa.Integer(), nullable=False),
        sa.Column('state', sa.String(length=32), server_default='candidate', nullable=False),
        sa.Column('basis', JSONB, server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('schema_version', sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ['workspace_id'],
            ['workspaces.id'],
            ondelete='RESTRICT',
        ),
        sa.ForeignKeyConstraint(
            ['version_a_id'],
            ['document_versions.id'],
            ondelete='CASCADE',
        ),
        sa.ForeignKeyConstraint(
            ['version_b_id'],
            ['document_versions.id'],
            ondelete='CASCADE',
        ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint(
            'workspace_id',
            'version_a_id',
            'version_b_id',
            name='uq_near_duplicate_candidates_pair',
        ),
    )
    op.create_table(
        'event_cluster_members',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('cluster_id', sa.UUID(), nullable=False),
        sa.Column('document_id', sa.UUID(), nullable=False),
        sa.Column('basis', JSONB, server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('schema_version', sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ['cluster_id'],
            ['origin_groups.id'],
            ondelete='CASCADE',
        ),
        sa.ForeignKeyConstraint(
            ['document_id'],
            ['documents.id'],
            ondelete='CASCADE',
        ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('cluster_id', 'document_id', name='uq_event_cluster_members_pair'),
    )


def downgrade() -> None:
    op.drop_table('event_cluster_members')
    op.drop_table('near_duplicate_candidates')
    op.drop_constraint(
        'uq_external_identities_system_normalized',
        'external_identities',
        type_='unique',
    )
    op.create_unique_constraint(
        'uq_external_identities_system_normalized',
        'external_identities',
        ['workspace_id', 'external_system', 'normalized_id'],
    )
