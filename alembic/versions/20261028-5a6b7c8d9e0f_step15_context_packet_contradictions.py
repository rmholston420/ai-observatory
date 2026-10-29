"""step 15 inc 3: context packets carry contradictions (uncertainty kept whole)

§18.4: a packet carries facts, applicability, evidence, uncertainty, and
warnings. Contradictions touching admitted assertions are uncertainty —
kept whole, never trimmed. They were token-accounted but had nowhere to be
persisted; add the dedicated column so rendering (JSON + Markdown) is a
pure function of the stored row.

Revision ID: 5a6b7c8d9e0f
Revises: e7c9b4a1d2f3
Create Date: 2026-10-28
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "5a6b7c8d9e0f"
down_revision = "e7c9b4a1d2f3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "context_packets",
        sa.Column(
            "contradictions",
            JSONB(),
            nullable=False,
            server_default="[]",
        ),
    )


def downgrade() -> None:
    op.drop_column("context_packets", "contradictions")
