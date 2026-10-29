"""Offline unit tests for backup, restore drill, and retention (Step 21).

Covers the §27.4 manifest contents, §27.5 pause/resume consistency, the
§27.6 restore-drill checks (run against a SQLite session with a real seeded
world: published claim + resolvable evidence + scheduled collector), and the
tamper detection in ``verify_manifest_integrity``.

Offline: SQLite via ``tests.db_helpers.make_sqlite_engine``; ``pg_dump`` is
monkeypatched (the live drill exercises the real binary in inc 4).
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy import text as sa_text
from sqlalchemy.orm import Session
from tests.db_helpers import make_sqlite_engine

import ai_observatory.backup.service as backup_service
from ai_observatory.backup.restore import run_restore_drill
from ai_observatory.backup.service import (
    BackupError,
    create_backup,
    load_manifest,
    pause_schedules,
    resume_schedules,
    verify_manifest_integrity,
)
from ai_observatory.claims.ledger import add_assertion, create_claim, record_evidence
from ai_observatory.claims.publication import publish
from ai_observatory.db.models import (
    ContentBlockModel,
    DocumentModel,
    DocumentVersionModel,
    ParseRunModel,
    ProjectProfileModel,
    ScheduleModel,
    WorkspaceModel,
)
from ai_observatory.db.records import Records

_BLOCK_TEXT = "The engine sustained 312 tokens per second under the stated workload."


@pytest.fixture(autouse=True)
def _fake_pg_dump(monkeypatch: pytest.MonkeyPatch) -> None:
    """pg_dump is a live binary; unit tests write a stand-in dump file."""

    def _stub(_url: str, dest: Path) -> None:
        dest.write_bytes(b"PGDMP\nfake-dump-bytes")

    monkeypatch.setattr(backup_service, "_pg_dump", _stub)


@pytest.fixture()
def db(tmp_path) -> Iterator[Session]:
    engine, session_factory = make_sqlite_engine()
    session = session_factory()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture()
def artifact_root(tmp_path) -> Path:
    root = tmp_path / "artifacts"
    (root / "aa").mkdir(parents=True)
    (root / "aa" / "aa00").write_bytes(b"artifact-payload-1")
    (root / "bb").mkdir()
    (root / "bb" / "bb01").write_bytes(b"artifact-payload-2")
    (root / "bb" / "bb02.partial").write_bytes(b"in-progress")  # must be excluded
    return root


def _seed_world(db: Session, artifact_root: Path) -> tuple[WorkspaceModel, ContentBlockModel]:
    """Workspace + source + document + version + block + published claim + evidence."""
    ws = WorkspaceModel(name="ws-backup")
    db.add(ws)
    db.flush()
    records = Records(db, artifact_root)
    source = records.create_source(workspace=ws, connector_type="local", endpoint="file://t")
    artifact = records.store.put(b"doc bytes", media_type="text/plain")
    doc = DocumentModel(
        workspace_id=ws.id, source_id=source.id, stable_key="stable:bak", title="Doc"
    )
    db.add(doc)
    db.flush()
    version = DocumentVersionModel(
        workspace_id=ws.id,
        document_id=doc.id,
        raw_artifact_id=artifact.id,
        raw_digest=uuid.uuid4().hex,
    )
    db.add(version)
    db.flush()
    run = ParseRunModel(
        workspace_id=ws.id,
        input_version_id=version.id,
        parser_name="test",
        parser_version="1",
        config_hash="x" * 64,
    )
    db.add(run)
    db.flush()
    block = ContentBlockModel(
        parse_run_id=run.id, ordinal=0, block_kind="text", original_text=_BLOCK_TEXT, locator={}
    )
    db.add(block)
    db.flush()

    db.add(ProjectProfileModel(workspace_id=ws.id, name="default", repositories=[], interests=[]))
    db.flush()

    claim = create_claim(db, workspace=ws, claim_family="perf")
    assertion = add_assertion(
        db,
        workspace=ws,
        claim=claim,
        subject="engine",
        predicate="sustained",
        typed_object={"type": "literal", "value": "312 tokens per second"},
    )
    record_evidence(db, assertion=assertion, block=block, span="312 tokens per second")
    publish(db, ws, assertion_ids=[assertion.id])
    db.commit()
    return ws, block


class TestPauseResume:
    def test_pause_disables_all_and_resume_reenables_only_those(self, db: Session) -> None:
        ws = WorkspaceModel(name="ws")
        db.add(ws)
        db.flush()
        on = ScheduleModel(
            workspace_id=ws.id,
            name="s-on",
            cron_expression="0 * * * *",
            job_kind="collect-source",
            enabled=True,
        )
        db.add(on)
        off = ScheduleModel(
            workspace_id=ws.id,
            name="s-off",
            cron_expression="1 * * * *",
            job_kind="collect-source",
            enabled=False,
        )
        db.add(off)
        db.commit()

        changed = pause_schedules(db)
        db.refresh(on)
        db.refresh(off)
        assert changed == [on.id]
        assert on.enabled is False
        assert off.enabled is False  # untouched

        resume_schedules(db, changed)
        db.refresh(on)
        db.refresh(off)
        assert on.enabled is True
        assert off.enabled is False

    def test_resume_without_ids_is_noop(self, db: Session) -> None:
        ws = WorkspaceModel(name="ws")
        db.add(ws)
        db.flush()
        resume_schedules(db, [])
        db.commit()


class TestBackupManifest:
    def _back(self, db: Session, artifact_root: Path, tmp_path: Path) -> Path:
        dest = tmp_path / "backup"
        create_backup(
            dest_dir=dest,
            session=db,
            artifact_root=artifact_root,
            database_url="postgresql://u:pw@127.0.0.1:5432/db",
        )
        return dest

    def test_manifest_contents(self, db: Session, artifact_root: Path, tmp_path: Path) -> None:
        _seed_world(db, artifact_root)
        manifest = load_manifest(self._back(db, artifact_root, tmp_path) / "manifest.json")

        # §27.4: every artifact file listed with a hash; .partial excluded.
        # (The Records store adds its own hash-named files to the same root.)
        assert "aa/aa00" in manifest["artifacts"]
        assert "bb/bb01" in manifest["artifacts"]
        assert not any(".partial" in k for k in manifest["artifacts"])
        for meta in manifest["artifacts"].values():
            assert len(meta["sha256"]) == 64

        # §27.4: secrets stripped from config.
        assert manifest["config"]["storage"]["database_url"].endswith("***@127.0.0.1:5432/db")
        assert manifest["config"]["models"]["llm_api_key"] in ("", "***")

        # §27.4: row-count checkpoints match what we seeded.
        counts = manifest["row_counts"]
        assert counts["sources"] == 1
        assert counts["documents"] == 1
        assert counts["document_versions"] == 1
        assert counts["claims"] == 1
        assert counts["claim_evidence"] == 1

        # model profile manifest present (possibly empty) as a list.
        assert isinstance(manifest["model_profiles"], list)
        assert isinstance(manifest["source_policies"], list)
        assert manifest["db_dump"]["format"] == "custom"

    def test_schedules_stay_paused_until_resume(
        self, db: Session, artifact_root: Path, tmp_path: Path
    ) -> None:
        ws, _ = _seed_world(db, artifact_root)
        sched = ScheduleModel(
            workspace_id=ws.id,
            name="s-on",
            cron_expression="0 * * * *",
            job_kind="collect-source",
            enabled=True,
        )
        db.add(sched)
        db.commit()

        dest = tmp_path / "backup"
        result = create_backup(
            dest_dir=dest,
            session=db,
            artifact_root=artifact_root,
            database_url="postgresql://u:pw@127.0.0.1:5432/db",
        )
        db.refresh(sched)
        assert sched.enabled is False  # still paused on return
        assert result.paused_schedule_ids == [sched.id]

        resume_schedules(db, result.paused_schedule_ids)
        db.refresh(sched)
        assert sched.enabled is True

    def test_tampered_artifact_fails_integrity(
        self, db: Session, artifact_root: Path, tmp_path: Path
    ) -> None:
        """Tampering the BACKUP's artifact copy (not the source) fails integrity."""
        _seed_world(db, artifact_root)
        backup_dir = self._back(db, artifact_root, tmp_path)
        manifest_path = backup_dir / "manifest.json"
        report = verify_manifest_integrity(manifest_path)
        assert all(v["ok"] for v in report.values())

        # Tamper one artifact file IN THE BACKUP.
        (backup_dir / "artifacts" / "aa" / "aa00").write_bytes(b"corrupted")
        with pytest.raises(BackupError):
            verify_manifest_integrity(manifest_path)


def _seed_alembic(db: Session) -> None:
    """Simulate a post-migration restore (alembic_version present)."""
    db.execute(sa_text("create table if not exists alembic_version (version_num text)"))
    db.execute(sa_text("insert into alembic_version values ('e51a0005a404')"))
    db.commit()


class TestRestoreDrill:
    def test_all_checks_pass_on_seeded_world(self, db: Session, artifact_root: Path) -> None:
        ws, _ = _seed_world(db, artifact_root)
        _seed_alembic(db)
        sched = ScheduleModel(
            workspace_id=ws.id,
            name="s-on",
            cron_expression="0 * * * *",
            job_kind="collect-source",
            enabled=True,
        )
        db.add(sched)
        db.commit()
        paused = pause_schedules(db)

        manifest = {
            "row_counts": {
                "sources": 1,
                "documents": 1,
                "document_versions": 1,
                "claims": 1,
                "claim_evidence": 1,
            },
        }
        report = run_restore_drill(db, manifest, paused_ids=paused)
        assert report.ok, report.errors
        for name in (
            "workspace",
            "counts",
            "evidence_resolution",
            "snapshot",
            "context_packet",
            "revoked_inaccessible",
            "no_collection",
        ):
            assert report.checks[name] is True, f"{name}: {report.errors}"
        assert report.details["evidence_resolution"]["missing_refs"] == 0
        assert report.details["snapshot"]["assertions"] == 1

    def test_migration_check_reads_alembic_version(self, db: Session, artifact_root: Path) -> None:
        ws, _ = _seed_world(db, artifact_root)
        db.execute(sa_text("create table if not exists alembic_version (version_num text)"))
        db.execute(sa_text("insert into alembic_version values ('e51a0005a404')"))
        db.commit()

        report = run_restore_drill(db, {"row_counts": {}})
        assert report.checks["migration"] is True
        assert report.details["migration"]["alembic_version"] == ["e51a0005a404"]

    def test_count_mismatch_fails(self, db: Session, artifact_root: Path) -> None:
        ws, _ = _seed_world(db, artifact_root)
        _seed_alembic(db)
        report = run_restore_drill(db, {"row_counts": {"sources": 5}})
        assert report.checks["counts"] is False
        assert any("counts" in e for e in report.errors)

    def test_dangling_evidence_fails(self, db: Session, artifact_root: Path) -> None:
        from ai_observatory.db.models import ClaimEvidenceModel

        ws, block = _seed_world(db, artifact_root)
        _seed_alembic(db)
        ev = db.scalar(select(ClaimEvidenceModel).limit(1))
        assert ev is not None
        # Dangle the reference without tripping the FK: raw UPDATE with PRAGMA off.
        from sqlalchemy import text as _t

        db.execute(_t("pragma foreign_keys=off"))
        db.execute(
            _t("update claim_evidence set block_id = :bad where id = :eid"),
            {"bad": uuid.uuid4().hex, "eid": ev.id.hex},
        )
        db.commit()
        db.expire_all()
        report = run_restore_drill(db, {"row_counts": {}})
        assert report.checks["evidence_resolution"] is False

    def test_collection_restart_fails(self, db: Session, artifact_root: Path) -> None:
        """A paused schedule that re-enables after restore = collection restarted."""
        ws, _ = _seed_world(db, artifact_root)
        _seed_alembic(db)
        sched = ScheduleModel(
            workspace_id=ws.id,
            name="s-on",
            cron_expression="0 * * * *",
            job_kind="collect-source",
            enabled=True,
        )
        db.add(sched)
        db.commit()
        paused = pause_schedules(db)
        sched.enabled = True  # simulate the restart
        db.commit()
        report = run_restore_drill(db, {"row_counts": {}}, paused_ids=paused)
        assert report.checks["no_collection"] is False


class TestManifestFileRoundtrip:
    def test_manifest_is_written_and_loadable(
        self, db: Session, artifact_root: Path, tmp_path: Path
    ) -> None:
        _seed_world(db, artifact_root)
        dest = tmp_path / "backup"
        create_backup(
            dest_dir=dest,
            session=db,
            artifact_root=artifact_root,
            database_url="postgresql://u:pw@127.0.0.1:5432/db",
        )
        raw = json.loads((dest / "manifest.json").read_text())
        assert raw["format"] == "ai-observatory-backup"
        assert raw["version"] == 1
        assert (dest / "db.dump").exists()
