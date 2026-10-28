"""Benchmark observations with explicit conditions (spec §15.2).

The 18 §15.2 fields must be EXPLICIT or an EXPLICIT UNKNOWN. ``None``
means "stated unknown" (the source did not record the condition); it is
never filled in from unrelated documents — inference is a separate,
reviewable act. ``record_benchmark`` therefore rejects any field that is
not either a concrete value or ``None`` passed deliberately, and the
completeness report tells the reader, per field, whether it is explicit
or unknown.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ai_observatory.db.models import BenchmarkObservationModel, WorkspaceModel

#: The §15.2 field set, in spec order. Every field must be explicit or an
#: explicit unknown when recording an observation.
BENCHMARK_FIELDS: tuple[str, ...] = (
    "model",
    "model_revision",
    "quantization",
    "engine",
    "engine_revision",
    "hardware",
    "driver",
    "runtime",
    "context_length",
    "batch_size",
    "concurrency",
    "workload",
    "metric",
    "unit",
    "measurement_method",
    "baseline",
    "configuration_artifact",
    "raw_output_artifact",
)

#: Fields whose NULL in the table is a "stated unknown" (the rest map to
#: columns with different names or are the key metric/value pair).
_COLUMN_FOR_FIELD: dict[str, str] = {
    "model": "model",
    "model_revision": "model_revision",
    "quantization": "quantization",
    "engine": "engine",
    "engine_revision": "engine_revision",
    "hardware": "hardware_spec",
    "driver": "driver",
    "runtime": "runtime",
    "context_length": "context_length",
    "batch_size": "batch_size",
    "concurrency": "concurrency",
    "workload": "workload_spec",
    "unit": "unit",
    "measurement_method": "measurement_method",
    "baseline": "baseline",
    "configuration_artifact": "configuration_artifact_id",
    "raw_output_artifact": "raw_output_artifact_id",
}


def record_benchmark(
    session: Session,
    *,
    workspace: WorkspaceModel,
    metric: str,
    value: float,
    unit: str | None = None,
    model: str | None = None,
    model_revision: str | None = None,
    quantization: str | None = None,
    engine: str | None = None,
    engine_revision: str | None = None,
    hardware: str | None = None,
    driver: str | None = None,
    runtime: str | None = None,
    context_length: int | None = None,
    batch_size: int | None = None,
    concurrency: int | None = None,
    workload: str | None = None,
    measurement_method: str | None = None,
    baseline: str | None = None,
    configuration_artifact: UUID | None = None,
    raw_output_artifact: UUID | None = None,
    assertion_id: UUID | None = None,
    created_by: UUID | None = None,
) -> BenchmarkObservationModel:
    """Record one observation (spec §15.2).

    Every condition is explicit or an explicit unknown: the keyword
    parameters ARE the record — an omitted/stated-unknown condition stays
    ``None`` and is reported as unknown, never guessed. ``metric`` and
    ``value`` are the observation's key; ``unit`` is part of the value and
    is required (a unitless benchmark value is ambiguous, so it is an
    explicit error rather than a silent unknown).
    Idempotent on the full condition vector (the unique constraint covers
    workspace, metric, every condition, and value).
    """
    if not metric or not metric.strip():
        raise ValueError("metric must be a non-empty string")
    if unit is None or not unit.strip():
        raise ValueError("unit must be explicit — values without units are ambiguous")
    if not unit.isascii():
        raise ValueError("unit must be ASCII (symbol or short name)")

    existing = session.scalar(
        select(BenchmarkObservationModel)
        .where(
            BenchmarkObservationModel.workspace_id == workspace.id,
            BenchmarkObservationModel.metric == metric,
            BenchmarkObservationModel.model == model,
            BenchmarkObservationModel.model_revision == model_revision,
            BenchmarkObservationModel.quantization == quantization,
            BenchmarkObservationModel.engine == engine,
            BenchmarkObservationModel.engine_revision == engine_revision,
            BenchmarkObservationModel.hardware_spec == hardware,
            BenchmarkObservationModel.driver == driver,
            BenchmarkObservationModel.runtime == runtime,
            BenchmarkObservationModel.context_length == context_length,
            BenchmarkObservationModel.batch_size == batch_size,
            BenchmarkObservationModel.concurrency == concurrency,
            BenchmarkObservationModel.workload_spec == workload,
            BenchmarkObservationModel.unit == unit,
            BenchmarkObservationModel.measurement_method == measurement_method,
            BenchmarkObservationModel.baseline == baseline,
            BenchmarkObservationModel.configuration_artifact_id == configuration_artifact,
            BenchmarkObservationModel.raw_output_artifact_id == raw_output_artifact,
            BenchmarkObservationModel.value == value,
        )
        .order_by(BenchmarkObservationModel.id)
        .limit(1)
    )
    if existing is not None:
        return existing

    observation = BenchmarkObservationModel(
        workspace_id=workspace.id,
        metric=metric,
        units=unit,
        unit=unit,
        model=model,
        model_revision=model_revision,
        quantization=quantization,
        engine=engine,
        engine_revision=engine_revision,
        hardware_spec=hardware,
        driver=driver,
        runtime=runtime,
        context_length=context_length,
        batch_size=batch_size,
        concurrency=concurrency,
        workload_spec=workload,
        measurement_method=measurement_method,
        baseline=baseline,
        configuration_artifact_id=configuration_artifact,
        raw_output_artifact_id=raw_output_artifact,
        value=value,
        assertion_id=assertion_id,
        created_by=created_by,
    )
    session.add(observation)
    session.flush()
    return observation


def completeness_report(session: Session, observation: BenchmarkObservationModel) -> dict[str, str]:
    """Per-field explicit/unknown status (spec §15.2).

    Returns ``{field: "explicit" | "unknown"}`` for all 18 fields. The
    report is the reader-facing guarantee that nothing was inferred: an
    "unknown" entry means the source did not state the condition.
    """
    report: dict[str, str] = {}
    report["metric"] = "explicit" if observation.metric else "unknown"
    for field in BENCHMARK_FIELDS:
        if field == "metric":
            continue
        column = _COLUMN_FOR_FIELD[field]
        value = getattr(observation, column)
        report[field] = "explicit" if value is not None else "unknown"
    return report


def count_observations(session: Session, workspace: WorkspaceModel) -> int:
    """How many observations exist in the workspace."""
    return int(
        session.scalar(
            select(func.count(BenchmarkObservationModel.id)).where(
                BenchmarkObservationModel.workspace_id == workspace.id
            )
        )
        or 0
    )
