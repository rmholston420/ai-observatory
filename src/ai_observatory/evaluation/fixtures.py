"""Real-source evaluation fixture bundle (spec §26.2).

The bundle lives in ``evaluations/`` (fixtures + manifests + adjudications +
reports) and is OPERATOR-LOCAL: no internet-permissioned corpus exists on
this host, so every fixture is declared with an honest
``fixture_type`` (``PERMISSIONED_REAL_SOURCE`` for authored rig/table prose,
``SYNTHETIC_TEST`` for deliberate variation payloads such as the
number/flag-alteration pairs and the prompt-injection document).

:func:`load_bundle` is the single gate through which evaluation code may
touch fixture content. It re-hashes every file against the manifest on load
— a fixture that has drifted since the manifest was written is a hard
refusal, because a benchmark run over altered inputs is a fabricated
benchmark (spec Step 22 acceptance: "no benchmark numbers are fabricated").
Files present on disk but absent from the manifest are likewise refused
(unknown/unlabeled content may not enter an evaluation).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

#: Fixture types the spec allows (spec §26.2).
FIXTURE_TYPES = frozenset(
    {"SYNTHETIC_TEST", "PUBLIC_DOMAIN", "PERMISSIONED_REAL_SOURCE", "LICENSED_REAL_SOURCE"}
)

#: Fields every manifest entry must declare (spec §26.2).
_REQUIRED_FIELDS = (
    "fixture_id",
    "file",
    "sha256",
    "fixture_type",
    "origin",
    "license_or_permission",
    "language",
    "expected_behavior",
    "adjudication",
)


class FixtureBundleError(Exception):
    """Raised when the fixture bundle is not usable as-is.

    Deliberately NOT a subclass of ``ValueError``: a broken bundle is an
    operator error that must abort the evaluation loudly, not a data value
    the caller might recover from.
    """


@dataclass(frozen=True)
class Fixture:
    """One declared, hash-pinned fixture file."""

    fixture_id: str
    path: Path
    sha256: str
    fixture_type: str
    origin: str
    license_or_permission: str
    language: str
    expected_behavior: str
    adjudication: str
    size_bytes: int


def _bundle_root() -> Path:
    # evaluations/ sits at the repo root next to src/.
    return Path(__file__).resolve().parents[3] / "evaluations"


def load_bundle(
    root: Path | None = None,
    manifest_name: str = "step22-real-source-bundle.json",
) -> dict[str, Fixture]:
    """Load, verify, and index the fixture bundle by ``fixture_id``.

    Raises :class:`FixtureBundleError` on any inconsistency: missing
    manifest, missing required field, invalid fixture type, hash mismatch,
    or an unmanifested file in ``fixtures/``.
    """
    root = root or _bundle_root()
    manifest_path = root / "manifests" / manifest_name
    if not manifest_path.is_file():
        raise FixtureBundleError(f"manifest not found: {manifest_path}")
    data: Any = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("fixtures"), list):
        raise FixtureBundleError(f"malformed manifest: {manifest_path}")

    out: dict[str, Fixture] = {}
    declared_files: set[str] = set()
    for entry in data["fixtures"]:
        if not isinstance(entry, dict):
            raise FixtureBundleError("manifest fixture entry is not an object")
        missing = [f for f in _REQUIRED_FIELDS if not entry.get(f)]
        if missing:
            fid = entry.get("fixture_id")
            raise FixtureBundleError(f"manifest entry {fid!r} missing {missing}")
        ftype = entry["fixture_type"]
        if ftype not in FIXTURE_TYPES:
            fid = entry.get("fixture_id")
            raise FixtureBundleError(f"fixture {fid!r}: invalid fixture_type {ftype!r}")
        rel = str(entry["file"])
        if not rel.startswith("fixtures/"):
            fid = entry.get("fixture_id")
            raise FixtureBundleError(f"fixture {fid!r}: file must live under fixtures/ ({rel!r})")
        declared_files.add(rel)
        fp = root / rel
        if not fp.is_file():
            raise FixtureBundleError(f"fixture file missing: {fp}")
        actual = hashlib.sha256(fp.read_bytes()).hexdigest()
        if actual != entry["sha256"]:
            raise FixtureBundleError(
                f"fixture {entry['fixture_id']!r} hash mismatch: "
                f"manifest {entry['sha256']} != disk {actual} — refusing to run on altered input"
            )
        fid = str(entry["fixture_id"])
        if fid in out:
            raise FixtureBundleError(f"duplicate fixture_id {fid!r}")
        out[fid] = Fixture(
            fixture_id=fid,
            path=fp,
            sha256=actual,
            fixture_type=ftype,
            origin=str(entry["origin"]),
            license_or_permission=str(entry["license_or_permission"]),
            language=str(entry["language"]),
            expected_behavior=str(entry["expected_behavior"]),
            adjudication=str(entry["adjudication"]),
            size_bytes=fp.stat().st_size,
        )

    # Unknown files on disk must not slip into an evaluation unlabeled.
    fixtures_dir = root / "fixtures"
    if fixtures_dir.is_dir():
        for p in sorted(fixtures_dir.iterdir()):
            if not p.is_file() or p.name.endswith((".json",)):
                continue
            if f"fixtures/{p.name}" not in declared_files:
                raise FixtureBundleError(f"unmanifested fixture file: {p.relative_to(root)}")

    return out


def fixture_text(fx: Fixture) -> str:
    """Return the fixture's text (UTF-8), re-reading from disk each call."""
    return fx.path.read_text(encoding="utf-8")
