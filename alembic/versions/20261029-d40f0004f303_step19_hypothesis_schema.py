"""step19 increment 1: hypothesis schema (spec §21.5)

Revision ID: d40f0004f303
Revises: c39f0003e202
Create Date: 2026-10-29 14:00:00.000000

The ``hypotheses`` table exists (step 03 scaffolding) but is dead schema
with zero referents, so it is restructured in place to the spec §21.5
field list:

- title, observation — required.
- supporting_evidence, counterevidence, closest_known_prior_work —
  JSONB lists of evidence refs.
- mechanism, project_relevance, prior_art_search_scope,
  predicted_outcome, experiment_plan, decision_rule — optional Text.
- assumptions — kept (already a JSONB list).
- falsification_test — REQUIRED non-empty (step 19 acceptance: "Ideas
  contain falsification tests"); DB enforces non-null, the service
  enforces non-empty.
- prior_art_state — kept; its allowed values are exactly the four §21.5
  novelty labels (NEW_TO_THIS_KB, PRIOR_ART_FOUND,
  PRIOR_ART_SEARCH_INCOMPLETE, POTENTIALLY_ORIGINAL). ``GLOBALLY_NOVEL``
  is deliberately NOT an allowed value (acceptance: no automatic
  global-novelty claim) — the service rejects it at creation.
- status — hypothesis lifecycle (default ``open``).

Dropped: ``proposal`` (→ title+observation), ``evidence`` (→
supporting_evidence), ``prediction`` (→ predicted_outcome). The table
carries no rows in production (dead schema), so the restructure is safe;
downgrade restores the original three columns.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = "d40f0004f303"
down_revision = "c39f0003e202"
branch_labels = None
depends_on = None

JSONB = lambda: postgresql.JSONB(astext_type=sa.Text())  # noqa: E731


def upgrade() -> None:
    op.add_column("hypotheses", sa.Column("title", sa.Text(), nullable=False, server_default=""))
    op.add_column(
        "hypotheses", sa.Column("observation", sa.Text(), nullable=False, server_default="")
    )
    op.add_column(
        "hypotheses",
        sa.Column("falsification_test", sa.Text(), nullable=False, server_default=""),
    )
    op.add_column(
        "hypotheses",
        sa.Column("status", sa.String(length=32), nullable=False, server_default="open"),
    )
    op.add_column("hypotheses", sa.Column("mechanism", sa.Text(), nullable=True))
    op.add_column("hypotheses", sa.Column("project_relevance", sa.Text(), nullable=True))
    op.add_column("hypotheses", sa.Column("prior_art_search_scope", sa.Text(), nullable=True))
    op.add_column("hypotheses", sa.Column("predicted_outcome", sa.Text(), nullable=True))
    op.add_column("hypotheses", sa.Column("experiment_plan", sa.Text(), nullable=True))
    op.add_column("hypotheses", sa.Column("decision_rule", sa.Text(), nullable=True))
    op.add_column(
        "hypotheses", sa.Column("supporting_evidence", JSONB(), nullable=False, server_default="[]")
    )
    op.add_column(
        "hypotheses", sa.Column("counterevidence", JSONB(), nullable=False, server_default="[]")
    )
    op.add_column(
        "hypotheses",
        sa.Column("closest_known_prior_work", JSONB(), nullable=False, server_default="[]"),
    )
    op.create_index("ix_hypotheses_workspace_status", "hypotheses", ["workspace_id", "status"])
    op.drop_column("hypotheses", "proposal")
    op.drop_column("hypotheses", "evidence")
    op.drop_column("hypotheses", "prediction")


def downgrade() -> None:
    op.add_column("hypotheses", sa.Column("proposal", sa.Text(), nullable=False, server_default=""))
    op.add_column("hypotheses", sa.Column("evidence", JSONB(), nullable=False, server_default="[]"))
    op.add_column("hypotheses", sa.Column("prediction", sa.Text(), nullable=True))
    op.drop_index("ix_hypotheses_workspace_status", table_name="hypotheses")
    op.drop_column("hypotheses", "title")
    op.drop_column("hypotheses", "observation")
    op.drop_column("hypotheses", "falsification_test")
    op.drop_column("hypotheses", "status")
    op.drop_column("hypotheses", "mechanism")
    op.drop_column("hypotheses", "project_relevance")
    op.drop_column("hypotheses", "prior_art_search_scope")
    op.drop_column("hypotheses", "predicted_outcome")
    op.drop_column("hypotheses", "experiment_plan")
    op.drop_column("hypotheses", "decision_rule")
    op.drop_column("hypotheses", "supporting_evidence")
    op.drop_column("hypotheses", "counterevidence")
    op.drop_column("hypotheses", "closest_known_prior_work")
