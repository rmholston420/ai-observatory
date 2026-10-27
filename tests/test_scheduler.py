"""Offline scheduler tests: stdlib cron parsing + due-slot backfill.

SQLite, no network. Verifies ``next_cron_run`` known-answer cases and the
scheduler tick: single due slot, idempotent re-tick, outage backfill (one
job per missed slot with distinct per-slot idempotency keys), and
``max_backfill`` truncation.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import select
from tests.db_helpers import make_sqlite_engine

from ai_observatory.db.models import JobModel, ScheduleModel
from ai_observatory.db.records import Records
from ai_observatory.jobs.scheduler import next_cron_run, run_due_schedules


def _dt(*args: int) -> datetime:
    return datetime(*args, tzinfo=UTC)


# --- next_cron_run known-answer cases ---------------------------------------


def test_next_cron_run_every_minute() -> None:
    assert next_cron_run("* * * * *", _dt(2026, 1, 1, 10, 3, 45)) == _dt(2026, 1, 1, 10, 4)


def test_next_cron_run_step15() -> None:
    assert next_cron_run("*/15 * * * *", _dt(2026, 1, 1, 10, 3)) == _dt(2026, 1, 1, 10, 15)
    assert next_cron_run("*/15 * * * *", _dt(2026, 1, 1, 10, 15)) == _dt(2026, 1, 1, 10, 30)
    assert next_cron_run("*/15 * * * *", _dt(2026, 1, 1, 10, 59)) == _dt(2026, 1, 1, 11, 0)


def test_next_cron_run_month_rollover() -> None:
    # midnight daily at 23:00 on Jan 31 rolls into Feb 1
    assert next_cron_run("0 0 * * *", _dt(2026, 1, 31, 23, 0)) == _dt(2026, 2, 1, 0, 0)
    # strict: Jan 31 00:00 itself is not a slot
    assert next_cron_run("0 0 31 * *", _dt(2026, 1, 31, 0, 0)) == _dt(2026, 3, 31, 0, 0)
    # Feb 2026 has no 29th (not a leap year)
    assert next_cron_run("0 0 29 2 *", _dt(2026, 1, 1, 0, 0)) == _dt(2028, 2, 29, 0, 0)


def test_next_cron_run_list_and_range() -> None:
    # minute list: 5,20,50
    assert next_cron_run("5,20,50 * * * *", _dt(2026, 3, 1, 0, 6)) == _dt(2026, 3, 1, 0, 20)
    # hour range 9-17
    assert next_cron_run("0 9-17 * * *", _dt(2026, 3, 1, 17, 30)) == _dt(2026, 3, 2, 9, 0)
    # range with step: minutes 10-30 stepping 7 -> 10,17,24,31(no) => 10,17,24
    assert next_cron_run("10-30/7 * * * *", _dt(2026, 3, 1, 0, 25)) == _dt(2026, 3, 1, 1, 10)
    # month list with dow: first Monday of ... plain dow list
    # Monday 2026-03-02 03:30
    assert next_cron_run("30 3 * * 1", _dt(2026, 2, 27, 0, 0)) == _dt(2026, 3, 2, 3, 30)


def test_next_cron_run_day_of_week_7_is_sunday() -> None:
    # Sunday 2026-03-01 06:00
    assert next_cron_run("0 6 * * 7", _dt(2026, 2, 26, 0, 0)) == _dt(2026, 3, 1, 6, 0)
    assert next_cron_run("0 6 * * 0", _dt(2026, 2, 26, 0, 0)) == _dt(2026, 3, 1, 6, 0)


def test_next_cron_run_invalid_expressions() -> None:
    with pytest.raises(ValueError):
        next_cron_run("* * * *", _dt(2026, 1, 1))
    with pytest.raises(ValueError):
        next_cron_run("60 * * * *", _dt(2026, 1, 1))
    with pytest.raises(ValueError):
        next_cron_run("*/0 * * * *", _dt(2026, 1, 1))
    with pytest.raises(ValueError):
        next_cron_run("5-1 * * * *", _dt(2026, 1, 1))


@pytest.fixture
def env():
    engine, factory = make_sqlite_engine()
    session = factory()
    records = Records(session, artifact_root="/tmp/ao_sched_test_artifacts")
    workspace = records.create_workspace("sched-test-ws")
    source = records.create_source(
        workspace, connector_type="rss-atom", endpoint="https://example.com/f.xml"
    )
    yield records, session, workspace, source
    session.close()
    engine.dispose()


def _schedule(
    session, workspace, *, name: str, cron: str, next_run_at: datetime, enabled: bool = True
) -> ScheduleModel:
    sched = ScheduleModel(
        workspace_id=workspace.id,
        name=name,
        cron_expression=cron,
        job_kind="collect-source",
        enabled=enabled,
        next_run_at=next_run_at,
    )
    session.add(sched)
    session.commit()
    return sched


def _jobs(session, workspace) -> list[JobModel]:
    return list(
        session.scalars(select(JobModel).where(JobModel.workspace_id == workspace.id)).all()
    )


def test_run_due_single_slot(env) -> None:
    _records, session, workspace, _source = env
    sched = _schedule(
        session, workspace, name="s1", cron="*/15 * * * *", next_run_at=_dt(2026, 1, 1, 10, 0)
    )
    report = run_due_schedules(session, now=_dt(2026, 1, 1, 10, 0, 30))
    entry = report["schedules"][0]
    assert entry["dispatched"] == 1 and entry["truncated"] is False
    jobs = _jobs(session, workspace)
    assert len(jobs) == 1
    assert jobs[0].idempotency_key == f"collect:{sched.id}:2026-01-01T10:00:00+00:00"
    assert jobs[0].status == "pending"
    # schedule advanced past now
    assert sched.last_run_at == _dt(2026, 1, 1, 10, 0)
    assert sched.next_run_at == _dt(2026, 1, 1, 10, 15)


def test_run_due_not_due_until_next_run_at(env) -> None:
    _records, session, workspace, _source = env
    _schedule(session, workspace, name="s1", cron="0 * * * *", next_run_at=_dt(2026, 1, 1, 10, 0))
    report = run_due_schedules(session, now=_dt(2026, 1, 1, 9, 30))
    assert report["schedules"] == [] and report["jobs_dispatched"] == 0
    assert _jobs(session, workspace) == []


def test_run_due_disabled_schedule_skipped(env) -> None:
    _records, session, workspace, _source = env
    _schedule(
        session,
        workspace,
        name="s1",
        cron="* * * * *",
        next_run_at=_dt(2026, 1, 1, 10, 0),
        enabled=False,
    )
    report = run_due_schedules(session, now=_dt(2026, 1, 1, 10, 5))
    assert report["schedules"] == []
    assert _jobs(session, workspace) == []


def test_run_due_idempotent_retick(env) -> None:
    _records, session, workspace, _source = env
    _schedule(
        session, workspace, name="s1", cron="*/15 * * * *", next_run_at=_dt(2026, 1, 1, 10, 0)
    )
    first = run_due_schedules(session, now=_dt(2026, 1, 1, 10, 31))
    assert first["jobs_dispatched"] == 3
    # second tick at the same time: schedule already advanced, nothing due
    second = run_due_schedules(session, now=_dt(2026, 1, 1, 10, 31))
    assert second["jobs_dispatched"] == 0
    # even a tick just before the new next_run_at dispatches nothing
    third = run_due_schedules(session, now=_dt(2026, 1, 1, 10, 44))
    assert third["jobs_dispatched"] == 0
    jobs = _jobs(session, workspace)
    assert len(jobs) == 3
    keys = {j.idempotency_key for j in jobs}
    assert len(keys) == 3


def test_run_due_outage_backfill(env) -> None:
    _records, session, workspace, _source = env
    sched = _schedule(
        session, workspace, name="s1", cron="*/15 * * * *", next_run_at=_dt(2026, 1, 1, 10, 0)
    )
    # three slots missed (10:00, 10:15, 10:30), tick lands at 10:31
    report = run_due_schedules(session, now=_dt(2026, 1, 1, 10, 31))
    entry = report["schedules"][0]
    assert entry["missed_slots"] == 3
    assert entry["dispatched"] == 3 and entry["truncated"] is False

    jobs = _jobs(session, workspace)
    assert len(jobs) == 3
    # distinct per-slot keys, each naming its own slot
    assert {j.idempotency_key for j in jobs} == {
        f"collect:{sched.id}:2026-01-01T10:00:00+00:00",
        f"collect:{sched.id}:2026-01-01T10:15:00+00:00",
        f"collect:{sched.id}:2026-01-01T10:30:00+00:00",
    }
    # payload carries the workspace for the worker handler
    assert all(j.payload.get("workspace_id") == str(workspace.id) for j in jobs)

    # schedule advanced; the slot grid resumes after now
    assert sched.last_run_at == _dt(2026, 1, 1, 10, 30)
    assert sched.next_run_at == _dt(2026, 1, 1, 10, 45)

    # recovery: a later tick must NOT re-dispatch the backfilled slots —
    # only the two grid slots after the outage (10:45, 11:00) are new
    follow = run_due_schedules(session, now=_dt(2026, 1, 1, 11, 0, 10))
    assert follow["schedules"][0]["dispatched"] == 2
    assert {j.idempotency_key for j in _jobs(session, workspace)} == {
        f"collect:{sched.id}:2026-01-01T10:00:00+00:00",
        f"collect:{sched.id}:2026-01-01T10:15:00+00:00",
        f"collect:{sched.id}:2026-01-01T10:30:00+00:00",
        f"collect:{sched.id}:2026-01-01T10:45:00+00:00",
        f"collect:{sched.id}:2026-01-01T11:00:00+00:00",
    }
    assert len(_jobs(session, workspace)) == 5


def test_run_due_max_backfill_truncation(env) -> None:
    _records, session, workspace, _source = env
    sched = _schedule(
        session, workspace, name="s1", cron="* * * * *", next_run_at=_dt(2026, 1, 1, 10, 0)
    )
    # six slots due (10:00..10:05) but only 2 backfilled this tick
    report = run_due_schedules(session, now=_dt(2026, 1, 1, 10, 5), max_backfill=2)
    entry = report["schedules"][0]
    assert entry["missed_slots"] == 6
    assert entry["dispatched"] == 2 and entry["truncated"] is True
    assert report["jobs_dispatched"] == 2

    jobs = _jobs(session, workspace)
    assert len(jobs) == 2
    assert {j.idempotency_key for j in jobs} == {
        f"collect:{sched.id}:2026-01-01T10:00:00+00:00",
        f"collect:{sched.id}:2026-01-01T10:01:00+00:00",
    }

    # the remaining slots fill on the next tick (no duplicates, no gaps)
    follow = run_due_schedules(session, now=_dt(2026, 1, 1, 10, 9))
    assert follow["schedules"][0]["dispatched"] == 4
    all_jobs = _jobs(session, workspace)
    assert len(all_jobs) == 6
    assert len({j.idempotency_key for j in all_jobs}) == 6
