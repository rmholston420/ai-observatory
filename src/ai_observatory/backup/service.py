"""Backup, restore, and retention (spec §27.4–§27.6, Step 21).

Design (see ``ops/step21-plan.md``):
- Consistency (§27.5): a *coordinated* backup — schedules are paused (no new
  collection is dispatched) for the window between the ``pg_dump`` and the
  manifest write; artifacts are copied from the content-addressed, immutable
  store, so a plain file copy of them is safe (we never copy a *live* database
  directory — the DB comes from ``pg_dump`` custom format, a consistent point
  via WAL).
- Integrity manifest (§27.4): a JSON manifest listing the sha256 of the SQL
  dump and every artifact file, a secrets-stripped config snapshot, the
  model/prompt profile manifest, source policy records, and row-count
  checkpoints.
- Restore verification (§27.6): restore into a clean throwaway DB and assert
  migration state, artifact hashes, source/version counts, evidence
  resolution, snapshot retrieval, context-packet regeneration, revoked
  evidence staying inaccessible, and that no collection restarted.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import urllib.parse
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ai_observatory.db.models import (
    ClaimEvidenceModel,
    ClaimModel,
    DocumentModel,
    DocumentVersionModel,
    ModelProfileModel,
    ScheduleModel,
    SourceModel,
    SourcePolicyModel,
)

# Row-count checkpoints: (table, model). Kept explicit so the manifest is a
# stable, diffable contract (§27.6 "source/version counts").
_COUNT_CHECKS: tuple[tuple[str, Any], ...] = (
    ("sources", SourceModel),
    ("documents", DocumentModel),
    ("document_versions", DocumentVersionModel),
    ("claims", ClaimModel),
    ("claim_evidence", ClaimEvidenceModel),
)

MANIFEST_NAME = "manifest.json"
DB_DUMP_NAME = "db.dump"
ARTIFACTS_DIR = "artifacts"


class BackupError(RuntimeError):
    """A coordinated backup or restore could not complete cleanly."""


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# --- collection pause/resume (consistency) --------------------------------


def pause_schedules(session: Session) -> list[uuid.UUID]:
    """Disable every enabled schedule; return the ids we changed.

    The scheduler (``jobs.scheduler.run_due_schedules``) only dispatches from
    ``ScheduleModel.enabled.is_(True)``, so this is a hard pause on new
    collection. Publication and artifact cleanup are operator-triggered in this
    deployment, so they do not fire during the pause window.
    """
    changed: list[uuid.UUID] = []
    for sched in session.scalars(select(ScheduleModel).where(ScheduleModel.enabled.is_(True))):
        sched.enabled = False
        changed.append(sched.id)
    session.commit()
    return changed


def resume_schedules(session: Session, ids: list[uuid.UUID]) -> None:
    """Re-enable exactly the schedules :func:`pause_schedules` disabled."""
    if not ids:
        return
    for sched in session.scalars(select(ScheduleModel).where(ScheduleModel.id.in_(ids))):
        sched.enabled = True
    session.commit()


# --- config / manifest material -------------------------------------------


def _redact_url(database_url: str) -> str:
    """A database URL with the password blanked (§27.4)."""
    parts = urllib.parse.urlsplit(database_url)
    netloc = parts.netloc
    if "@" in netloc:
        # netloc = user:password@host[:port]; blank the password.
        userinfo, host = netloc.rsplit("@", 1)
        user = userinfo.split(":", 1)[0]
        netloc = f"{user}:***@{host}"
    return parts._replace(netloc=netloc).geturl()


def _secrets_stripped_config(database_url: str) -> dict[str, Any]:
    """A config snapshot with every secret value blanked (§27.4).

    Records the DB the backup was taken from (password redacted) plus the
    model endpoints (API key blanked), so a restore can be cross-checked
    without leaking credentials.
    """
    from ai_observatory.config.settings import get_settings

    s = get_settings()
    return {
        "storage": {
            "database_url": _redact_url(database_url),
            "artifact_root": str(s.storage.artifact_root),
        },
        "models": {
            "llm_base_url": s.models.llm_base_url,
            "llm_model": s.models.llm_model,
            "llm_api_key": "***" if s.models.llm_api_key.get_secret_value() else "",
            "embedding_base_url": s.models.embedding_base_url,
            "embedding_model": s.models.embedding_model,
        },
        "schema_version": 1,
    }


def _model_profile_manifest(session: Session) -> list[dict[str, Any]]:
    rows = session.scalars(select(ModelProfileModel).order_by(ModelProfileModel.name))
    return [
        {
            "id": str(r.id),
            "kind": r.kind,
            "name": r.name,
            "base_url": r.base_url,
            "model": r.model,
            "dimensions": r.dimensions,
            "active": r.active,
        }
        for r in rows
    ]


def _source_policies(session: Session) -> list[dict[str, Any]]:
    rows = session.scalars(select(SourcePolicyModel).order_by(SourcePolicyModel.source_id))
    return [
        {
            "source_id": str(r.source_id),
            "collection_allowed": r.collection_allowed,
            "retention_allowed": r.retention_allowed,
            "export_allowed": r.export_allowed,
            "rate_policy": r.rate_policy,
        }
        for r in rows
    ]


def _row_counts(session: Session) -> dict[str, int]:
    counts: dict[str, int] = {}
    for name, model in _COUNT_CHECKS:
        counts[name] = int(session.scalar(select(func.count()).select_from(model)) or 0)
    return counts


# --- coordinated backup ---------------------------------------------------


@dataclass
class BackupResult:
    dest_dir: Path
    manifest_path: Path
    manifest: dict[str, Any]
    paused_schedule_ids: list[uuid.UUID]


def create_backup(
    dest_dir: Path,
    session: Session,
    artifact_root: Path,
    database_url: str,
) -> BackupResult:
    """Run a coordinated backup into ``dest_dir`` and write the manifest.

    Pauses collection, takes a ``pg_dump`` (custom format), copies the
    immutable artifact store, snapshots config/profiles/policies, and writes
    ``manifest.json`` with integrity hashes. Schedules stay PAUSED on return —
    the caller must :func:`resume_schedules` (typically after a post-backup
    sanity check).
    """
    dest_dir = Path(dest_dir)
    artifacts_dest = dest_dir / ARTIFACTS_DIR
    artifacts_dest.mkdir(parents=True, exist_ok=True)

    paused = pause_schedules(session)
    try:
        # 1. DB dump (consistent point via WAL). pg_dump wants a plain
        #    postgresql:// URL, not the +psycopg driver scheme.
        dump_path = dest_dir / DB_DUMP_NAME
        _pg_dump(database_url, dump_path)

        # 2. Artifacts (immutable content-addressed files).
        _copy_artifacts(artifact_root, artifacts_dest)

        # 3. Config + profiles + policies + counts.
        config = _secrets_stripped_config(database_url)
        profiles = _model_profile_manifest(session)
        policies = _source_policies(session)
        counts = _row_counts(session)

        manifest = _build_manifest(
            dest_dir=dest_dir,
            dump_path=dump_path,
            artifact_root=artifacts_dest,
            config=config,
            profiles=profiles,
            policies=policies,
            counts=counts,
        )
    except BaseException:
        # Never leave collection paused on failure.
        resume_schedules(session, paused)
        raise

    manifest_path = dest_dir / MANIFEST_NAME
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    manifest["manifest_sha256"] = _sha256_file(manifest_path)
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return BackupResult(
        dest_dir=dest_dir,
        manifest_path=manifest_path,
        manifest=manifest,
        paused_schedule_ids=paused,
    )


def _pg_dump(database_url: str, dest: Path) -> None:
    """pg_dump -Fc, with the password passed via PGPASSWORD (no shell echo)."""
    parts = urllib.parse.urlsplit(database_url)
    # pg_dump wants a plain postgresql:// URL (it rejects the +psycopg form).
    plain = urllib.parse.urlunsplit(
        (parts.scheme.replace("+psycopg", ""), parts.netloc, parts.path, parts.query, "")
    )
    env = dict(os.environ)
    if parts.password:
        env["PGPASSWORD"] = parts.password
    proc = subprocess.run(
        ["pg_dump", "-Fc", "-f", str(dest), plain],
        env=env,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise BackupError(f"pg_dump failed: {proc.stderr.strip()[:500]}")


def _copy_artifacts(src_root: Path, dest_root: Path) -> int:
    """Copy the immutable artifact tree; return the number of files copied."""
    if not src_root.exists():
        return 0
    count = 0
    for path in sorted(src_root.rglob("*")):
        if not path.is_file() or path.name.endswith(".partial"):
            continue
        rel = path.relative_to(src_root)
        target = dest_root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
        count += 1
    return count


def _build_manifest(
    *,
    dest_dir: Path,
    dump_path: Path,
    artifact_root: Path,
    config: dict[str, Any],
    profiles: list[dict[str, Any]],
    policies: list[dict[str, Any]],
    counts: dict[str, int],
) -> dict[str, Any]:
    artifacts: dict[str, dict[str, Any]] = {}
    if artifact_root.exists():
        for path in sorted(artifact_root.rglob("*")):
            if not path.is_file() or path.name.endswith(".partial"):
                continue
            rel = path.relative_to(artifact_root).as_posix()
            artifacts[rel] = {"sha256": _sha256_file(path), "size_bytes": path.stat().st_size}
    return {
        "format": "ai-observatory-backup",
        "version": 1,
        "created_at": datetime.now(UTC).isoformat(),
        "db_dump": {
            "file": DB_DUMP_NAME,
            "sha256": _sha256_file(dump_path),
            "size_bytes": dump_path.stat().st_size,
            "format": "custom",
        },
        "artifacts": artifacts,
        "config": config,
        "model_profiles": profiles,
        "source_policies": policies,
        "row_counts": counts,
        "dest_dir": str(dest_dir),
    }


def load_manifest(manifest_path: Path) -> dict[str, Any]:
    data = json.loads(Path(manifest_path).read_text())
    if not isinstance(data, dict):
        raise BackupError(f"backup manifest is not a JSON object: {manifest_path}")
    return data


def verify_manifest_integrity(manifest_path: Path) -> dict[str, Any]:
    """Re-hash every file the manifest lists; raise on any mismatch.

    Returns a per-file report ``{relpath: {"ok": bool}}``. This is the
    "evidence hashes match" + "artifacts" half of the restore drill.
    """
    manifest = load_manifest(manifest_path)
    base = Path(manifest.get("dest_dir", manifest_path.parent))
    report: dict[str, Any] = {}

    dump = manifest["db_dump"]
    dump_path = base / dump["file"]
    report[dump["file"]] = {
        "ok": dump_path.exists() and _sha256_file(dump_path) == dump["sha256"],
    }
    artifacts_base = base / ARTIFACTS_DIR
    for rel, meta in manifest.get("artifacts", {}).items():
        p = artifacts_base / rel
        report[rel] = {"ok": p.exists() and _sha256_file(p) == meta["sha256"]}
    if not all(v["ok"] for v in report.values()):
        bad = [k for k, v in report.items() if not v["ok"]]
        raise BackupError(f"manifest integrity check failed for: {bad[:10]}")
    return report
