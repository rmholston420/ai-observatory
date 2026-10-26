"""step03 auth: token rotation family + audit decision fields

Revision ID: f00d1e2a3b4c
Revises: c83ce720201b
Create Date: 2026-10-26 09:55:00.000000

Adds:
- ``principal_tokens.family_id`` + ``last_rotated_at`` (rotation lineage,
  Step 03 task 6: rotate without downtime, revoke the whole family).
- ``audit_events.token_id`` + ``scope`` + ``outcome`` (+ CHECK constraint):
  every auth decision (allow and deny) is recorded, Step 03 tasks 1/2/4.
- Indexes on the two query paths used by the auth layer.
"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = 'f00d1e2a3b4c'
down_revision = 'c83ce720201b'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        'principal_tokens',
        sa.Column('family_id', sa.UUID(), nullable=True),
    )
    op.add_column(
        'principal_tokens',
        sa.Column('last_rotated_at', sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        'audit_events',
        sa.Column('token_id', sa.UUID(), nullable=True),
    )
    op.add_column(
        'audit_events',
        sa.Column('scope', sa.String(length=64), nullable=False, server_default=''),
    )
    op.add_column(
        'audit_events',
        sa.Column('outcome', sa.String(length=16), nullable=False, server_default='allow'),
    )
    op.create_foreign_key(
        'fk_audit_events_token_id_principal_tokens',
        'audit_events',
        'principal_tokens',
        ['token_id'],
        ['id'],
    )
    op.create_check_constraint(
        'ck_audit_events_outcome',
        'audit_events',
        "outcome IN ('allow', 'deny')",
    )
    op.create_index('ix_audit_events_workspace_at', 'audit_events', ['workspace_id', 'at'])
    op.create_index('ix_principal_tokens_principal', 'principal_tokens', ['principal_id'])


def downgrade() -> None:
    op.drop_index('ix_principal_tokens_principal', table_name='principal_tokens')
    op.drop_index('ix_audit_events_workspace_at', table_name='audit_events')
    op.drop_constraint('ck_audit_events_outcome', 'audit_events', type_='check')
    op.drop_constraint('fk_audit_events_token_id_principal_tokens', 'audit_events', type_='foreignkey')
    op.drop_column('audit_events', 'outcome')
    op.drop_column('audit_events', 'scope')
    op.drop_column('audit_events', 'token_id')
    op.drop_column('principal_tokens', 'last_rotated_at')
    op.drop_column('principal_tokens', 'family_id')
