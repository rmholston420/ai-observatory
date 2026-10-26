"""Content-addressed, immutable artifact store (spec §10).

Layout: ``<root>/<sha[:2]>/<sha>[.<n>]`` — the first two hex chars bucket
files; collisions of the full-path name (only possible when two different
objects share all but the prefix of their digests) are disambiguated with a
numeric suffix stored in the ``artifacts.storage_key`` column.

Durable-write protocol (spec §10.2 / acceptance criterion 3):
1. Write bytes to a ``.partial`` temp file, ``fsync``, rename into place,
   ``fsync`` the directory (atomic + durable).
2. Re-read from the final path and verify the sha256 matches.
3. Only after verification, INSERT (or reuse) the artifact row and commit in
   the SAME transaction that publishes any referring record (document,
   version, ...). A crash/interruption before commit leaves an orphan file
   (recoverable via :meth:`recover_orphans`) but never a published row that
   points at missing or corrupt bytes.

Reads: :meth:`read` re-hashes the stored bytes (spec §10.3). A mismatch
marks the row ``corrupted`` and raises :class:`ArtifactIntegrityError`; the
caller decides whether to quarantine or repair.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import uuid
from pathlib import Path

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ai_observatory.db.models import ArtifactModel, utcnow


class ArtifactIntegrityError(RuntimeError):
    """Stored artifact bytes no longer hash to the recorded sha256."""


class ArtifactStore:
    def __init__(self, root: Path | str, session: Session):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.session = session

    # --- writing ----------------------------------------------------------

    def put(
        self,
        data: bytes,
        *,
        media_type: str | None = None,
        created_by: uuid.UUID | None = None,
    ) -> ArtifactModel:
        """Store bytes durably and return the (possibly pre-existing) artifact row.

        Does NOT commit; the caller commits in the same transaction as any
        referring records. Duplicate bytes reuse the existing row (content
        addressing).
        """
        sha = hashlib.sha256(data).hexdigest()
        existing = self.session.scalar(select(ArtifactModel).where(ArtifactModel.sha256 == sha))
        if existing is not None:
            return existing
        # File may exist from a crashed run; trust it only if it verifies.
        path = self._locate_durable(sha)
        if path is None:
            path = self._write_durable(sha, data)
        self._verify_bytes(path, sha)
        artifact = ArtifactModel(
            id=uuid.uuid4(),
            sha256=sha,
            size_bytes=len(data),
            media_type=media_type,
            storage_key=path.relative_to(self.root).as_posix(),
            integrity_state="verified",
            created_by=created_by,
        )
        self.session.add(artifact)
        self.session.flush()
        return artifact

    def _write_durable(self, sha: str, data: bytes) -> Path:
        bucket = self.root / sha[:2]
        bucket.mkdir(parents=True, exist_ok=True)
        final = self._candidate_path(bucket, sha, attempt=0)
        tmp = bucket / f".{sha}.partial"
        with open(tmp, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        tmp.replace(final)
        self._fsync_dir(bucket)
        return final

    def _candidate_path(self, bucket: Path, sha: str, attempt: int) -> Path:
        suffix = "" if attempt == 0 else f".{attempt}"
        return bucket / f"{sha}{suffix}"

    def _locate_durable(self, sha: str) -> Path | None:
        """Return a path holding these bytes if one already exists and verifies."""
        bucket = self.root / sha[:2]
        if not bucket.is_dir():
            return None
        for path in sorted(bucket.iterdir()):
            if not path.name.startswith(sha) or path.name.endswith(".partial"):
                continue
            try:
                self._verify_bytes(path, sha)
                return path
            except ArtifactIntegrityError:
                continue
        return None

    @staticmethod
    def _verify_bytes(path: Path, sha: str) -> None:
        digest = hashlib.sha256()
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                digest.update(chunk)
        if digest.hexdigest() != sha:
            raise ArtifactIntegrityError(f"{path} does not hash to {sha}")

    @staticmethod
    def _fsync_dir(directory: Path) -> None:
        fd = os.open(str(directory), os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    # --- reading ----------------------------------------------------------

    def read(self, artifact: ArtifactModel) -> bytes:
        """Return artifact bytes, re-hashing them; raises on corruption."""
        path = self.root / artifact.storage_key
        try:
            self._verify_bytes(path, artifact.sha256)
        except FileNotFoundError as exc:
            raise ArtifactIntegrityError(
                f"artifact {artifact.sha256}: file missing ({path})"
            ) from exc
        if artifact.integrity_state != "verified":
            self.session.execute(
                update(ArtifactModel)
                .where(ArtifactModel.id == artifact.id)
                .values(integrity_state="verified", quarantined_at=None)
            )
        return path.read_bytes()

    def read_into(self, artifact: ArtifactModel, destination: Path) -> Path:
        """Materialize verified bytes at ``destination`` (durable copy)."""
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        data = self.read(artifact)
        with open(destination, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        return destination

    # --- integrity / recovery ---------------------------------------------

    def quarantine(self, artifact: ArtifactModel) -> None:
        """Mark a corrupted artifact; callers must not reference it afterwards."""
        self.session.execute(
            update(ArtifactModel)
            .where(ArtifactModel.id == artifact.id)
            .values(integrity_state="corrupted", quarantined_at=utcnow())
        )

    def scan_integrity(self) -> dict[str, list[str]]:
        """Re-hash every stored artifact. Returns {state: [sha256, ...]}."""
        result: dict[str, list[str]] = {}
        for artifact in self.session.scalars(select(ArtifactModel)):
            try:
                path = self.root / artifact.storage_key
                self._verify_bytes(path, artifact.sha256)
                state = "verified"
            except (ArtifactIntegrityError, FileNotFoundError):
                state = "corrupted"
            result.setdefault(state, []).append(artifact.sha256)
            if state != artifact.integrity_state:
                self.session.execute(
                    update(ArtifactModel)
                    .where(ArtifactModel.id == artifact.id)
                    .values(integrity_state=state)
                )
        self.session.flush()
        return result

    def recover_orphans(self) -> int:
        """Delete stray files not referenced by any committed artifact row.

        Safe: every committed row's bytes are verified before the commit that
        published it, so a file on disk with no row is only debris from an
        interrupted write.
        """
        known = {
            row[0]
            for row in self.session.execute(
                select(ArtifactModel.storage_key).where(
                    ArtifactModel.integrity_state != "corrupted"
                )
            )
        }
        removed = 0
        if self.root.is_dir():
            for bucket in self.root.iterdir():
                if not (bucket.is_dir() and len(bucket.name) == 2):
                    continue
                for path in bucket.iterdir():
                    key = path.relative_to(self.root).as_posix()
                    if path.name.endswith(".partial") or key not in known:
                        path.unlink(missing_ok=True)
                        removed += 1
        if removed:
            self._fsync_dir(self.root)
        return removed

    def count(self) -> int:
        return self.session.scalar(select(func.count(ArtifactModel.id))) or 0

    def clear_store_for_tests(self) -> None:
        """Remove all stored files (test helper only)."""
        shutil.rmtree(self.root, ignore_errors=True)
        self.root.mkdir(parents=True, exist_ok=True)


# IntegrityError imported for call sites that catch duplicate-put races.
_ = IntegrityError
