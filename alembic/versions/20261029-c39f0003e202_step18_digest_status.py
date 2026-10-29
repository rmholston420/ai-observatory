"""step18 increment 1: digest approval state (spec §7.6, step 18 task 6)

Revision ID: c39f0003e202
Revises: a17e0001c001
Create Date: 2026-10-29 12:30:00.000000

The spec's own derived-knowledge table for recurring products is
``digests`` (§7.6: window, project scope, content, source manifest) —
daily ACT/TEST/WATCH/CORRECT briefs (§21.1) and weekly syntheses (§21.2)
are stored there; step 18 does not invent a parallel table.

This migration adds the operator-approval state step 18 task 6 needs
("Add operator approval where configured"): ``status`` starts
``approved`` (auto-approved, the default when approval is NOT
configured) and moves to ``pending_approval`` when configured, then
``delivered`` once a notification sink dispatches it, or ``rejected``
on an operator veto. ``kind`` records the product type
(daily|weekly) so step 20's Overview view can list recent changes by
kind without parsing the window JSON.

Downgrade drops both columns.
"""

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = 'c39f0003e202'
down_revision = 'a17e0001c001'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        'digests',
        sa.Column('status', sa.String(length=32), nullable=False, server_default='approved'),
    )
    op.add_column('digests', sa.Column('kind', sa.String(length=16), nullable=False, server_default='daily'))
    op.create_index('ix_digests_workspace_kind_end', 'digests', ['workspace_id', 'kind', 'created_at'])


def downgrade() -> None:
    op.drop_index('ix_digests_workspace_kind_end', table_name='digests')
    op.drop_column('digests', 'kind')
    op.drop_column('digests', 'status')
