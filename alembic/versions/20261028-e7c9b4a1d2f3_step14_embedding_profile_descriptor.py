"""step14: full §17.4 embedding-profile descriptor on embedding_profiles

Revision ID: e7c9b4a1d2f3
Revises: c1d2e3f4a5b6
Create Date: 2026-10-28 19:15:00.000000

Spec §17.4 requires each embedding profile to pin the full set of
model/weights/tokenizer/normalization/pooling/instruction/metric/serving
fields, and §17.4's load-bearing rule is "never mix embeddings from
different profiles in one search operation." The Step 02
``embedding_profiles`` table only stored (model_profile_id, dimensions,
normalization, active); the remaining §17.4 fields had nowhere to live.

This revision adds a single ``descriptor`` JSONB column to
``embedding_profiles`` carrying the full §17.4 record (model_id,
weights_revision, tokenizer_revision, pooling, query_instruction,
document_instruction, maximum_tokens, distance_metric, serving_backend,
quantization). The existing ``model_profile_id`` / ``dimensions`` /
``normalization`` columns are untouched and remain the canonical, indexable
summary; ``descriptor`` is the authoritative detail carrier.

Downgrade drops the column.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

# revision identifiers, used by Alembic.
revision = "e7c9b4a1d2f3"
down_revision = "c1d2e3f4a5b6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "embedding_profiles",
        sa.Column("descriptor", JSONB(), nullable=False, server_default="{}"),
    )


def downgrade() -> None:
    op.drop_column("embedding_profiles", "descriptor")
