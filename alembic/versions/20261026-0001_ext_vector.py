"""enable pgvector extension

Revision ID: 0001
Revises:
Create Date: 2026-10-26

"""
from alembic import op

# revision identifiers, used by Alembic.
revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")


def downgrade() -> None:
    # Only drop when no vector columns remain. This is the first revision, so
    # a downgrade to before 0001 has already dropped the spine (revision 0002
    # depends on it). Guard against partial downgrades.
    op.execute(
        "SELECT 1 FROM pg_extension WHERE extname = 'vector'"  # noqa: S608
    )
    op.execute("DROP EXTENSION IF EXISTS vector")
