"""step04 durable jobs: status vocabulary, finished_at, queue indexes, global effect dedup

Revision ID: 9a3f5c1d8e02
Revises: f00d1e2a3b4c
Create Date: 2026-10-27 07:45:00.000000

Adds (Step 04, BUILD_SPEC §9):
- ``jobs.status`` renamed from ``jobs.state`` with the queue vocabulary
  pending | leased | running | done | dead (spec §9.1 dead-letter = "dead");
  the pre-existing spine values (incl. "waiting") are mapped in the same
  transaction, so the column is never empty mid-migration.
- ``jobs.finished_at`` (task 1: created/updated/finished bookkeeping).
- Queue hot-path indexes: claimable jobs and inspectable workspace listings.
- ``published_effects`` (task 4: effect deduplication): a GLOBAL
  deterministic key (effect_key) that is inserted exactly once. Keys follow
  the spec §9.4 grammar (``fetch:{source_id}:...``) and already embed
  globally-unique ids, so one global unique constraint is the strict dedup
  gate — a cross-workspace replay is a no-op too.
  ``INSERT ... ON CONFLICT DO NOTHING`` inside the job's commit transaction
  is the atomic race gate: two workers racing on the same effect key can
  only ever produce one published row, and a commit carrying a stale
  fencing token is rejected before the insert runs.

Downgrade reverses all of the above (drops the table, indexes, column and
renames status back to state).
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy import text
from sqlalchemy.dialects.postgresql import JSONB

# revision identifiers, used by Alembic.
revision = '9a3f5c1d8e02'
down_revision = 'f00d1e2a3b4c'
branch_labels = None
depends_on = None

# Spine-era status values -> Step 04 queue vocabulary (same transaction).
_STATUS_MAP = {
    'pending': 'pending',
    'leased': 'leased',
    'running': 'running',
    'waiting': 'pending',  # deferred-availability slot re-enters the queue
    'done': 'done',
    'dead_letter': 'dead',
}


def upgrade() -> None:
    # 1) state -> status with value remap in one transaction.
    op.alter_column('jobs', 'state', new_column_name='status')
    for old, new in _STATUS_MAP.items():
        op.execute(text("UPDATE jobs SET status = :new WHERE status = :old").bindparams(
            old=old, new=new
        ))

    # 2) finished_at bookkeeping column.
    op.add_column('jobs', sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True))

    # 3) hot-path indexes.
    op.create_index('ix_jobs_claimable', 'jobs', ['status', 'available_at'])
    op.create_index('ix_jobs_lease_expiry', 'jobs', ['status', 'lease_expires_at'])
    op.create_index('ix_jobs_workspace_status', 'jobs', ['workspace_id', 'status'])

    # 4) global effect dedup table (the atomic race gate).
    op.create_table(
        'published_effects',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('workspace_id', sa.UUID(), nullable=True),
        sa.Column('effect_key', sa.String(length=512), nullable=False),
        sa.Column('job_id', sa.UUID(), nullable=True),
        sa.Column('effect_kind', sa.String(length=64), nullable=False),
        sa.Column('payload', JSONB, nullable=True),
        sa.Column('fenced_token', sa.Integer(), nullable=True),
        sa.Column('published_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('schema_version', sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(['job_id'], ['jobs.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('effect_key', name='uq_published_effects_key'),
    )
    op.create_index('ix_published_effects_workspace', 'published_effects', ['workspace_id'])


def downgrade() -> None:
    op.drop_index('ix_published_effects_workspace', table_name='published_effects')
    op.drop_table('published_effects')
    op.drop_index('ix_jobs_workspace_status', table_name='jobs')
    op.drop_index('ix_jobs_lease_expiry', table_name='jobs')
    op.drop_index('ix_jobs_claimable', table_name='jobs')
    op.drop_column('jobs', 'finished_at')
    op.alter_column('jobs', 'status', new_column_name='state')
