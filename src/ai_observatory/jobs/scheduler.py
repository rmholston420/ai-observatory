"""Stdlib-only durable scheduler for cron-style schedules (Step 07 task 1).

No cron library exists in the dependency matrix, so this module implements the
5-field cron subset the schedules table needs:

    minute hour day-of-month month day-of-week

per field: ``*``, single integers, ``a-b`` ranges, ``a,b,c`` lists, ``*/n``
and ``a-b/n`` steps. All datetimes are tz-aware UTC.

:func:`next_cron_run` returns the **strict** next slot after ``after`` on the
expression's grid (minute resolution). :func:`run_due_schedules` is one tick:
for every enabled schedule with ``next_run_at <= now`` it dispatches one job
per **missed slot** on the cron grid (not one job per outage window), keyed
``collect:{schedule_id}:{slot}``. The per-slot idempotency key is what makes
outage recovery automatic: a missed tick window fills on the next tick, and a
re-dispatch of an already-dispatched slot is a no-op.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from ai_observatory.db.models import JobModel, ScheduleModel
from ai_observatory.jobs.service import JobsService

_FIELD_NAMES = ("minute", "hour", "day_of_month", "month", "day_of_week")
_FIELD_RANGES: dict[str, tuple[int, int]] = {
    "minute": (0, 59),
    "hour": (0, 23),
    "day_of_month": (1, 31),
    "month": (1, 12),
    # cron: 0 and 7 are both Sunday
    "day_of_week": (0, 7),
}


def _parse_field(field: str, name: str) -> frozenset[int]:
    """Parse one cron field into the allowed values (``*`` = the full range)."""
    low, high = _FIELD_RANGES[name]

    def _value(token: str) -> int:
        value = int(token)
        if not low <= value <= high:
            raise ValueError(f"cron field {name}: {value} out of range {low}-{high}")
        return value

    def _part(part: str) -> frozenset[int]:
        base, step = part, 1
        if "/" in part:
            base, step_text = part.split("/", 1)
            step = int(step_text)
            if step < 1:
                raise ValueError(f"cron field {name}: step must be >= 1")
        if base == "*":
            start, end = low, high
        elif "-" in base:
            a, b = base.split("-", 1)
            start, end = _value(a), _value(b)
            if start > end:
                raise ValueError(f"cron field {name}: inverted range {base!r}")
        else:
            start = end = _value(base)
        return frozenset(range(start, end + 1, step))

    values = frozenset().union(*(_part(p) for p in field.split(",")))
    if name == "day_of_week" and 7 in values:
        # cron treats 7 as an alias for Sunday (0)
        values = (values - {7}) | {0}
    return values


CronFields = tuple[frozenset[int], frozenset[int], frozenset[int], frozenset[int], frozenset[int]]


def _parse_expr(expr: str) -> CronFields:
    parts = expr.split()
    if len(parts) != 5:
        raise ValueError(f"cron expression must have 5 fields, got {len(parts)}: {expr!r}")
    return tuple(_parse_field(p, name) for p, name in zip(parts, _FIELD_NAMES, strict=True))  # type: ignore[return-value]


def _is_restricted(field: str) -> bool:
    return field.strip() != "*"


def _slot_matches(
    minutes: frozenset[int],
    hours: frozenset[int],
    dom: frozenset[int],
    months: frozenset[int],
    dows: frozenset[int],
    cursor: datetime,
    *,
    dom_restricted: bool,
    dow_restricted: bool,
) -> bool:
    if cursor.minute not in minutes or cursor.hour not in hours or cursor.month not in months:
        return False
    dow = (cursor.weekday() + 1) % 7  # python Mon=0 -> cron Sun=0
    dom_ok = cursor.day in dom
    dow_ok = dow in dows
    # Standard cron: when BOTH dom and dow are restricted, either one matching
    # is enough; otherwise both must match.
    if dom_restricted and dow_restricted:
        return dom_ok or dow_ok
    return dom_ok and dow_ok


def next_cron_run(expr: str, after: datetime) -> datetime:
    """Strict next slot after ``after`` (UTC, minute resolution).

    ``after`` itself is never a slot: the result is always > ``after``.
    Raises ``ValueError`` for a malformed expression or when no slot exists
    within 5 years.
    """
    if after.tzinfo is None:
        after = after.replace(tzinfo=UTC)
    minutes, hours, dom, months, dows = _parse_expr(expr)
    dom_restricted = _is_restricted(expr.split()[2])
    dow_restricted = _is_restricted(expr.split()[4])

    cursor = (after + timedelta(minutes=1)).replace(second=0, microsecond=0)
    limit = after + timedelta(days=366 * 5)
    while cursor <= limit:
        if _slot_matches(
            minutes,
            hours,
            dom,
            months,
            dows,
            cursor,
            dom_restricted=dom_restricted,
            dow_restricted=dow_restricted,
        ):
            return cursor
        cursor += timedelta(minutes=1)
    raise ValueError(f"no cron slot within 5 years after {after!r} for {expr!r}")


def _slots_in(expr: str, start: datetime, end: datetime) -> list[datetime]:
    """Every slot of ``expr`` in the half-open interval [start, end)."""
    slots: list[datetime] = []
    slot = next_cron_run(expr, start - timedelta(minutes=1))
    while slot < end:
        slots.append(slot)
        slot = next_cron_run(expr, slot)
    return slots


def _collect_payload(schedule: ScheduleModel) -> dict[str, object]:
    """Job payload the collect worker handler expects for this schedule.

    ``source_id`` is None: the handler collects every enabled source in the
    schedule's workspace for the slot (a workspace-less schedule collects
    nothing and the handler reports that instead of guessing).
    """
    return {
        "source_id": None,
        "workspace_id": str(schedule.workspace_id) if schedule.workspace_id else None,
        "schedule_id": str(schedule.id),
        "schedule_name": schedule.name,
        "kind": schedule.job_kind,
    }


def run_due_schedules(
    session: Session,
    *,
    now: datetime,
    max_backfill: int = 200,
) -> dict[str, object]:
    """One scheduler tick: dispatch one job per missed slot for due schedules.

    For every enabled schedule with ``next_run_at <= now``:

    1. Enumerate the missed slots on the schedule's cron grid from
       ``next_run_at`` up to (not including) the next slot strictly after
       ``now``; dispatch one job per slot keyed
       ``collect:{schedule_id}:{slot}`` (idempotent across ticks).
    2. Stop at ``max_backfill`` jobs per schedule per tick; the report
       records truncation when the window was cut short.
    3. Advance the schedule: ``last_run_at`` = last dispatched slot,
       ``next_run_at`` = next slot strictly after ``now``.

    Commits. Returns a JSON-friendly report.
    """
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    service = JobsService(session)

    entries: list[dict[str, object]] = []
    total_dispatched = 0
    schedules = list(
        session.scalars(
            select(ScheduleModel)
            .where(ScheduleModel.enabled.is_(True))
            .where(ScheduleModel.next_run_at.is_not(None))
            .order_by(ScheduleModel.next_run_at, ScheduleModel.id)
        ).all()
    )
    for schedule in schedules:
        assert schedule.next_run_at is not None  # filtered above
        # SQLite returns naive datetimes; treat them as UTC.
        start = schedule.next_run_at
        if start.tzinfo is None:
            start = start.replace(tzinfo=UTC)
        if start > now:
            continue  # not due this tick
        next_after_now = next_cron_run(schedule.cron_expression, now)
        slots = _slots_in(schedule.cron_expression, start, next_after_now)
        if not slots:
            # Grid never lands between start and next_after_now (pathological);
            # advance anyway so the schedule cannot wedge.
            schedule.next_run_at = next_after_now
            continue

        dispatched: list[JobModel] = []
        truncated = False
        for slot in slots:
            if len(dispatched) >= max_backfill:
                truncated = True
                break
            key = f"collect:{schedule.id}:{slot.isoformat()}"
            job, _created = service.dispatch(
                schedule.job_kind,
                key,
                _collect_payload(schedule),
                workspace_id=schedule.workspace_id,
            )
            dispatched.append(job)

        schedule.last_run_at = slots[len(dispatched) - 1]
        schedule.next_run_at = next_after_now

        entries.append(
            {
                "id": str(schedule.id),
                "name": schedule.name,
                "job_kind": schedule.job_kind,
                "missed_slots": len(slots),
                "dispatched": len(dispatched),
                "truncated": truncated,
                "last_run_at": schedule.last_run_at.isoformat() if schedule.last_run_at else None,
                "next_run_at": schedule.next_run_at.isoformat() if schedule.next_run_at else None,
            }
        )
        total_dispatched += len(dispatched)

    session.commit()
    return {"now": now.isoformat(), "schedules": entries, "jobs_dispatched": total_dispatched}
