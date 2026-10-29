"""Step 19 inc 3 — experiments: full §21.6 import contract.

The knowledge service proposes experiments; execution happens in an
approved EXTERNAL sandbox or harness and results are IMPORTED with the
complete §21.6 contract:

- approval reference
- code/configuration revision
- environment
- commands
- raw outputs
- measurement method
- baseline
- failures
- interpretation

Negative results are first-class evidence: ``outcome`` is one of
``positive`` / ``negative`` / ``mixed`` and a ``negative`` outcome
completes the run as evidence rather than failing it.

This restructures ``experiment_runs`` (table is empty — verified) to
carry the import contract as real columns and adds ``proposal_id``
status semantics on ``experiment_proposals`` (``proposed`` ->
``approved`` -> ``running`` -> ``completed``).

Revision id: e51a0005a404
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "e51a0005a404"
down_revision: Union[str, None] = "d40f0004f303"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add the §21.6 import-contract columns to experiment_runs."""
    op.add_column(
        "experiment_runs",
        sa.Column("approval_reference", sa.String(length=512), nullable=False, server_default=""),
    )
    op.add_column(
        "experiment_runs",
        sa.Column("code_revision", sa.String(length=256), nullable=False, server_default=""),
    )
    op.add_column(
        "experiment_runs",
        sa.Column("commands", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default="[]"),
    )
    op.add_column(
        "experiment_runs",
        sa.Column("measurement_method", sa.Text(), nullable=False, server_default=""),
    )
    op.add_column(
        "experiment_runs",
        sa.Column("baseline", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default="{}"),
    )
    op.add_column(
        "experiment_runs",
        sa.Column("failures", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default="[]"),
    )
    op.add_column(
        "experiment_runs",
        sa.Column("interpretation", sa.Text(), nullable=False, server_default=""),
    )
    # outcome is NULL until a result is imported; then one of
    # positive / negative / mixed.
    op.add_column(
        "experiment_runs",
        sa.Column("outcome", sa.String(length=16), nullable=True),
    )
    # Approval context lives on the proposal (who approved + pinned
    # revision) and is copied onto the run when it starts.
    op.add_column(
        "experiment_proposals",
        sa.Column("approval_reference", sa.String(length=512), nullable=True),
    )
    op.add_column(
        "experiment_proposals",
        sa.Column("code_revision", sa.String(length=256), nullable=True),
    )


def downgrade() -> None:
    """Drop the §21.6 import-contract columns from experiment_runs."""
    op.drop_column("experiment_proposals", "code_revision")
    op.drop_column("experiment_proposals", "approval_reference")
    for col in (
        "outcome",
        "interpretation",
        "failures",
        "baseline",
        "measurement_method",
        "commands",
        "code_revision",
        "approval_reference",
    ):
        op.drop_column("experiment_runs", col)
