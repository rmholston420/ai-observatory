"""step11 increment 2: explicit §15.2 benchmark fields + contradiction proposals

Revision ID: c1d2e3f4a5b6
Revises: b3c4d5e6f7a8
Create Date: 2026-10-28 15:30:00.000000

Adds the spec §15.2 explicit-field set to ``benchmark_observations``.
The Step 02 table stored coarse JSONB payloads (hardware/software/...); §15.2
requires each of the 18 condition fields to be EXPLICIT or an EXPLICIT
UNKNOWN — never inferred. Explicit NULL means "stated unknown" (the document
says the condition was not recorded); the legacy JSONB columns remain as the
free-form detail carrier and are untouched.

``uq_benchmark_observations_fields`` enforces one observation per exact
condition vector (including the metric), so re-recording the same observation
is idempotent and a single row cannot silently carry two condition sets.

Adds ``contradiction_proposals`` (spec §15.6): deterministic, LLM-free
proposals that a pair of assertions under the same subject + predicate
disagree (their typed objects differ). Classification of the disagreement:
``real`` (the recorded conditions overlap and agree — same context, so the
conflicting objects are a genuine contradiction), ``condition_dependent``
(the recorded conditions differ — the disagreement is attributable to the
conditions, e.g. a different model/quantization), or ``unmatched`` (no shared
recorded conditions either way — it stays a visible proposal and is never
auto-resolved). Both claims are always preserved: a proposal never mutates
either assertion, and ``resolution_status`` moves off ``pending`` only via
``decide_contradiction`` with an explicit rationale (spec §15.6 step 6). A
later disagreement is NOT automatically temporal supersession.

Downgrade drops the new table and the new columns/constraint.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

# revision identifiers, used by Alembic.
revision = 'c1d2e3f4a5b6'
down_revision = 'b3c4d5e6f7a8'
branch_labels = None
depends_on = None

# (column name, type) in §15.2 order.
_FIELD_COLUMNS: tuple[tuple[str, sa.Column], ...] = (
    ('model', sa.Column('model', sa.String(255), nullable=True)),
    ('model_revision', sa.Column('model_revision', sa.String(255), nullable=True)),
    ('quantization', sa.Column('quantization', sa.String(64), nullable=True)),
    ('engine', sa.Column('engine', sa.String(255), nullable=True)),
    ('engine_revision', sa.Column('engine_revision', sa.String(255), nullable=True)),
    ('hardware_spec', sa.Column('hardware_spec', sa.String(255), nullable=True)),
    ('driver', sa.Column('driver', sa.String(255), nullable=True)),
    ('runtime', sa.Column('runtime', sa.String(255), nullable=True)),
    ('context_length', sa.Column('context_length', sa.Integer, nullable=True)),
    ('batch_size', sa.Column('batch_size', sa.Integer, nullable=True)),
    ('concurrency', sa.Column('concurrency', sa.Integer, nullable=True)),
    ('workload_spec', sa.Column('workload_spec', sa.String(255), nullable=True)),
    ('unit', sa.Column('unit', sa.String(64), nullable=True)),
    ('measurement_method', sa.Column('measurement_method', sa.Text, nullable=True)),
    ('baseline', sa.Column('baseline', sa.Text, nullable=True)),
    ('configuration_artifact_id', sa.Column('configuration_artifact_id', sa.Uuid(), nullable=True)),
    ('raw_output_artifact_id', sa.Column('raw_output_artifact_id', sa.Uuid(), nullable=True)),
    ('value', sa.Column('value', sa.Float(), nullable=True)),
    (
        'assertion_id',
        sa.Column(
            'assertion_id',
            sa.Uuid(),
            sa.ForeignKey('claim_assertions.id', ondelete='CASCADE'),
            nullable=True,
        ),
    ),
)


def upgrade() -> None:
    for _name, column in _FIELD_COLUMNS:
        op.add_column('benchmark_observations', column)
    # NULLS NOT DISTINCT: an EXPLICIT UNKNOWN (NULL) must compare equal to
    # another explicit unknown — the §15.2 idempotency guarantee is that
    # "the source did not record it" is a stated condition, not a wildcard.
    # Postgres 15+; the observatory DB is PG 16.
    op.create_unique_constraint(
        'uq_benchmark_observations_fields',
        'benchmark_observations',
        [
            'workspace_id',
            'metric',
            'model',
            'model_revision',
            'quantization',
            'engine',
            'engine_revision',
            'hardware_spec',
            'driver',
            'runtime',
            'context_length',
            'batch_size',
            'concurrency',
            'workload_spec',
            'unit',
            'measurement_method',
            'baseline',
            'configuration_artifact_id',
            'raw_output_artifact_id',
            'value',
        ],
        postgresql_nulls_not_distinct=True,
    )
    op.create_table(
        'contradiction_proposals',
        sa.Column('id', sa.Uuid(), primary_key=True),
        sa.Column(
            'workspace_id',
            sa.Uuid(),
            sa.ForeignKey('workspaces.id', ondelete='RESTRICT'),
            nullable=False,
        ),
        sa.Column(
            'assertion_a_id',
            sa.Uuid(),
            sa.ForeignKey('claim_assertions.id', ondelete='CASCADE'),
            nullable=False,
        ),
        sa.Column(
            'assertion_b_id',
            sa.Uuid(),
            sa.ForeignKey('claim_assertions.id', ondelete='CASCADE'),
            nullable=False,
        ),
        sa.Column('subject', sa.Text(), nullable=False),
        sa.Column('predicate', sa.Text(), nullable=False),
        sa.Column('classification', sa.String(32), nullable=False),
        sa.Column('evidence', JSONB(), nullable=False),
        sa.Column('resolution_status', sa.String(32), nullable=False, server_default='pending'),
        sa.Column('resolution_rationale', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('created_by', sa.Uuid(), nullable=True),
        sa.Column('schema_version', sa.Integer(), nullable=False),
    )
    op.create_unique_constraint(
        'uq_contradiction_pair',
        'contradiction_proposals',
        ['assertion_a_id', 'assertion_b_id'],
    )


def downgrade() -> None:
    op.drop_constraint('uq_contradiction_pair', 'contradiction_proposals', type_='unique')
    op.drop_table('contradiction_proposals')
    op.drop_constraint('uq_benchmark_observations_fields', 'benchmark_observations', type_='unique')
    for _name, _column in reversed(_FIELD_COLUMNS):
        op.drop_column('benchmark_observations', _name)
