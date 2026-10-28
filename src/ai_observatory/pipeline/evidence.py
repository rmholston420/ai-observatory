"""Pipeline core (Step 06, increment 2): import_and_parse + inspect_block.

Orchestrates the Step 05 local importer/evidence store and the Step 02
artifact spine + records facade. There is no parallel store here: bytes are
stored once, content-addressed, by ``ArtifactStore`` (spec 10), and every
record (source, document, version, parse run, block) is written through the
existing ``Records``/models in a single caller-managed transaction.

Invariants carried in from earlier steps:

- A version row is only committed once the artifact bytes are durably
  stored (Step 02 publish rule, spec 10.2).
- Re-importing identical bytes to the same source does not create a new
  version: the content digest is the natural key for version identity within
  a document (spec 8). Importing *changed* bytes to the same source creates
  a new version on the same document.
- Original evidence is preserved verbatim: block ``original_text`` is the
  exact original source text and every block locator resolves to byte spans
  in the stored artifact.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ai_observatory.db import Records
from ai_observatory.db.models import (
    ArtifactModel,
    ContentBlockModel,
    DocumentModel,
    DocumentVersionModel,
    ParseRunModel,
    SourceModel,
    WorkspaceModel,
    utcnow,
)
from ai_observatory.fetch.importer import ImportError, resolve_import_path
from ai_observatory.fetch.store import store_imported_bytes
from ai_observatory.parsing import get_profile, select_profile
from ai_observatory.parsing.base import ParsedDocument, ParseProfile

# Bounded parse surface (Step 08): a document that would cost more than this
# to parse is quarantined instead of parsed. Module-level defaults; the
# keyword parameters on ``import_and_parse`` allow tests to inject small
# limits without writing multi-MB fixtures.
MAX_PARSE_BYTES = 5 * 1024 * 1024
MAX_BLOCKS = 20000


class BlockNotFound(LookupError):
    """Raised when a block locator cannot be resolved to a stored block."""


@dataclass(frozen=True)
class ImportParseResult:
    """Outcome of one successful import + parse.

    ``quarantined``/``quarantine_reason`` make a size- or block-limit
    quarantine visible to the worker: the version and its parse-run row
    still exist (the run carries ``status="quarantined"``) but no content
    blocks were recorded for that run.
    """

    source_id: uuid.UUID
    document_id: uuid.UUID
    version_id: uuid.UUID
    artifact_id: uuid.UUID
    sha256: str
    block_count: int
    reused_version: bool
    quarantined: bool = False
    quarantine_reason: str | None = None


@dataclass(frozen=True)
class InspectBlockResult:
    """One block's original evidence, verbatim, plus its locator."""

    block_id: uuid.UUID
    kind: str
    text: str
    locator: dict[str, object]


def import_and_parse(
    session: Session,
    records: Records,
    *,
    workspace: WorkspaceModel,
    source: SourceModel,
    target: str | Path,
    allowed_roots: list[Path],
    title: str | None = None,
    media_type: str | None = None,
    parser_profile: str | None = None,
    max_parse_bytes: int = MAX_PARSE_BYTES,
    max_blocks: int = MAX_BLOCKS,
) -> ImportParseResult:
    """Import a local file as evidence and parse it into blocks.

    Pipeline: resolve under allowed roots -> store bytes as evidence (Step 05
    importer + artifact spine, recorded in ``fetch_observations``) -> dedupe by
    content digest (same bytes, same document => same version) -> parse into
    blocks -> record document + version + parse run + blocks (Step 02 spine).

    Profile selection: ``parser_profile`` (a registry name) wins when given
    and an unknown name propagates as ``KeyError`` (fail loudly, registry
    contract); otherwise ``select_profile(media_type)`` decides (HTML media
    types -> HTML profile, everything else -> Markdown profile). A name no
    built-in provides triggers the lazy parser-plugin load
    (``AIO_PARSER_PLUGINS``, once per process) before re-trying the registry.

    Parser upgrades create NEW parse runs: when the version already exists,
    a completed parse run on it whose config_hash matches the selected
    profile's skips the work (idempotent re-import). Otherwise — the profile
    changed, or the previous run failed/was quarantined — the parse runs
    again and a NEW parse run + its blocks are recorded on the same version
    (multiple runs per version are normal; old runs are never deleted).

    Quarantine bounds the parse surface: over ``max_parse_bytes``, or a
    profile ``ValueError`` (undecodable bytes), or more than ``max_blocks``
    blocks -> the parse is not used, a ``status="quarantined"`` parse run is
    recorded (with no blocks), and the result carries ``quarantined=True`` +
    ``quarantine_reason``. These conditions never raise. The artifact bytes
    stay verified in the store: the parse-run row is the parseability record.

    The caller commits the transaction; an interrupted pipeline leaves no
    committed version referencing an unpublished artifact.

    Raises:
        ImportError: the path is outside every allowed root (recorded as a
            fetch observation by the Step 05 store; nothing is stored).
        KeyError: ``parser_profile`` names an unknown parser profile.
        ValueError: the parsed bytes do not hash to the stored artifact.
    """
    # 1+2: local import under allowed roots -> store bytes as evidence.
    stored = store_imported_bytes(
        session,
        source,
        target=target,
        allowed_roots=allowed_roots,
        store=records.store,
        media_type=media_type,
    )
    if not stored.ok or stored.artifact_id is None or stored.sha256 is None:
        # store_imported_bytes recorded the refusal in fetch_observations;
        # re-raise the original refusal so callers can react (no I/O was
        # performed and nothing was stored as evidence).
        raise ImportError(stored.reason or "import_refused")

    # Re-read the durable bytes to parse: the stored artifact is the source
    # of truth (never the original path again).
    artifact_row = session.scalar(
        select(ArtifactModel).where(ArtifactModel.id == stored.artifact_id)
    )
    if artifact_row is None:
        raise ImportError("stored artifact row missing after import")
    body = records.store.read(artifact_row)

    # Derive a stable document key from the canonical path (stable per
    # source file, independent of content) so changed bytes map to the same
    # document while identical bytes stay idempotent.
    canonical = resolve_import_path(target, allowed_roots)
    stable_key = f"file://{canonical}"

    # 3: find or create the document for this source file.
    doc = records.get_document(workspace, stable_key)
    if doc is None:
        doc = records.create_document(
            workspace, source, stable_key=stable_key, title=title or canonical.name
        )

    # Profile for this call: an explicit registry name wins (KeyError
    # propagates — no silent fallback); otherwise the media type decides.
    if parser_profile is not None:
        profile = _resolve_parser_profile(parser_profile)
    else:
        profile = select_profile(media_type)

    # 4: dedupe by content digest within the document (spec 8).
    existing = session.scalar(
        select(DocumentVersionModel).where(
            DocumentVersionModel.document_id == doc.id,
            DocumentVersionModel.raw_digest == stored.sha256,
        )
    )
    reused_version = existing is not None
    if existing is not None:
        # Parser-upgrade rule: skip work only when this exact profile
        # already completed a parse run on the version.
        matching = _completed_run_for(session, existing.id, profile.config_hash)
        if matching is not None:
            return ImportParseResult(
                source_id=source.id,
                document_id=doc.id,
                version_id=existing.id,
                artifact_id=stored.artifact_id,
                sha256=stored.sha256,
                block_count=_block_count_for_run(session, matching.id),
                reused_version=True,
            )
        # Profile changed (or the previous run failed): parse again below
        # and record a NEW run on the same version; old runs are kept.
        version = existing
    else:
        # 5: publish the version (idempotent) — bytes are durable first.
        version = records.publish_version(doc, raw_bytes=body, media_type=media_type)

    # 6: bounded parse surface — quarantine instead of parsing/using.
    if len(body) > max_parse_bytes:
        _quarantine_parse_run(session, workspace, version, profile, "size-limit")
        return ImportParseResult(
            source_id=source.id,
            document_id=doc.id,
            version_id=version.id,
            artifact_id=stored.artifact_id,
            sha256=stored.sha256,
            block_count=0,
            reused_version=reused_version,
            quarantined=True,
            quarantine_reason="size-limit",
        )
    try:
        parsed: ParsedDocument = profile.parse(body, media_type=media_type)
    except ValueError as exc:
        _quarantine_parse_run(session, workspace, version, profile, f"undecodable: {exc}")
        return ImportParseResult(
            source_id=source.id,
            document_id=doc.id,
            version_id=version.id,
            artifact_id=stored.artifact_id,
            sha256=stored.sha256,
            block_count=0,
            reused_version=reused_version,
            quarantined=True,
            quarantine_reason="undecodable",
        )
    if len(parsed.blocks) > max_blocks:
        _quarantine_parse_run(session, workspace, version, profile, "block-limit")
        return ImportParseResult(
            source_id=source.id,
            document_id=doc.id,
            version_id=version.id,
            artifact_id=stored.artifact_id,
            sha256=stored.sha256,
            block_count=0,
            reused_version=reused_version,
            quarantined=True,
            quarantine_reason="block-limit",
        )

    # The parsed bytes must hash to the stored artifact (no silent divergence).
    if hashlib.sha256(body).hexdigest() != stored.sha256:
        raise ValueError(
            "parsed bytes do not match stored artifact: "
            f"{hashlib.sha256(body).hexdigest()} != {stored.sha256}"
        )

    # 7: record a parse run (new even on a reused version) + its blocks.
    prun = ParseRunModel(
        workspace_id=workspace.id,
        input_version_id=version.id,
        parser_name=parsed.profile_name,
        parser_version=parsed.profile_version,
        config_hash=parsed.config_hash,
        status="completed",
        started_at=utcnow(),
        finished_at=utcnow(),
    )
    session.add(prun)
    session.flush()
    for block in parsed.blocks:
        session.add(
            ContentBlockModel(
                parse_run_id=prun.id,
                ordinal=block.ordinal,
                block_kind=block.block_kind,
                original_text=block.original_text,  # verbatim original evidence
                locator=dict(block.locator),
                language=block.language,
            )
        )
    session.flush()

    return ImportParseResult(
        source_id=source.id,
        document_id=doc.id,
        version_id=version.id,
        artifact_id=stored.artifact_id,
        sha256=stored.sha256,
        block_count=len(parsed.blocks),
        reused_version=reused_version,
    )


def _resolve_parser_profile(name: str) -> ParseProfile:
    """Resolve an explicit ``parser_profile`` registry name.

    Built-in names resolve directly. A name no built-in provides triggers the
    LAZY plugin load (``AIO_PARSER_PLUGINS`` scanned once per process, only on
    this first non-built-in selection) and then resolves from the registry;
    the KeyError contract is unchanged — a name still unknown after the
    plugin load fails loudly.
    """
    try:
        return get_profile(name)
    except KeyError:
        from ai_observatory.parsing.plugins import load_plugin_profiles

        load_plugin_profiles()
        return get_profile(name)


def _completed_run_for(
    session: Session, version_id: uuid.UUID, config_hash: str
) -> ParseRunModel | None:
    """The newest COMPLETED parse run of ``version_id`` for one profile config.

    A non-completed run (failed, quarantined) never counts as a match: the
    document must be parsed again.
    """
    return session.scalar(
        select(ParseRunModel)
        .where(
            ParseRunModel.input_version_id == version_id,
            ParseRunModel.status == "completed",
            ParseRunModel.config_hash == config_hash,
        )
        .order_by(ParseRunModel.created_at.desc())
        .limit(1)
    )


def _quarantine_parse_run(
    session: Session,
    workspace: WorkspaceModel,
    version: DocumentVersionModel,
    profile: ParseProfile,
    reason: str,
) -> ParseRunModel:
    """Record a quarantined parse run (the parseability record; no blocks).

    The artifact itself is left alone: quarantine here is about parseability,
    not byte integrity, so ``ArtifactStore.quarantine`` is deliberately NOT
    called on the stored bytes.
    """
    run = ParseRunModel(
        workspace_id=workspace.id,
        input_version_id=version.id,
        parser_name=profile.name,
        parser_version=profile.version,
        config_hash=profile.config_hash,
        status="quarantined",
        error=reason,
        started_at=utcnow(),
        finished_at=utcnow(),
    )
    session.add(run)
    session.flush()
    return run


def _block_count_for_run(session: Session, parse_run_id: uuid.UUID) -> int:
    count = session.scalar(
        select(func.count())
        .select_from(ContentBlockModel)
        .where(ContentBlockModel.parse_run_id == parse_run_id)
    )
    return int(count or 0)


def inspect_block(
    session: Session,
    records: Records,
    *,
    workspace: WorkspaceModel,
    document_id: uuid.UUID,
    locator: str | dict[str, object],
) -> InspectBlockResult:
    """Resolve a block by locator -> original text + locator (verbatim).

    ``locator`` is either a dict (line/byte span keys) or the JSON string
    form of one. The block must belong to a version of ``document_id`` in
    ``workspace``; otherwise :class:`BlockNotFound` is raised.

    The returned ``text`` is the exact stored original evidence, and the
    locator's ``text_sha256``/byte spans resolve against the stored artifact
    (see ``resolve_locator``).
    """
    if isinstance(locator, str):
        parsed_locator: dict[str, object] = json.loads(locator)
        locator = parsed_locator

    document = session.scalar(
        select(DocumentModel).where(
            DocumentModel.id == document_id,
            DocumentModel.workspace_id == workspace.id,
        )
    )
    if document is None:
        raise BlockNotFound(f"document {document_id} not found in workspace {workspace.id}")

    version_ids = [
        v.id
        for v in session.scalars(
            select(DocumentVersionModel).where(DocumentVersionModel.document_id == document.id)
        )
    ]
    run_ids = [
        r.id
        for r in session.scalars(
            select(ParseRunModel).where(ParseRunModel.input_version_id.in_(version_ids))
        )
    ]
    if not run_ids:
        raise BlockNotFound(f"document {document_id} has no parse runs to inspect")
    rows = session.scalars(
        select(ContentBlockModel)
        .where(ContentBlockModel.parse_run_id.in_(run_ids))
        .order_by(ContentBlockModel.parse_run_id, ContentBlockModel.ordinal)
    ).all()

    match = _match_locator(rows, locator)
    if match is None:
        raise BlockNotFound(f"no block in document {document_id} matches locator {locator!r}")
    return InspectBlockResult(
        block_id=match.id,
        kind=match.block_kind,
        text=match.original_text,
        locator=dict(match.locator or {}),
    )


def _match_locator(
    rows: Sequence[ContentBlockModel], locator: dict[str, object]
) -> ContentBlockModel | None:
    """Find the block whose locator matches (all given keys must agree)."""
    for row in rows:
        stored = dict(row.locator or {})
        if all(stored.get(k) == v for k, v in locator.items() if k != "sha256"):
            if "sha256" in locator and stored.get("sha256") != locator["sha256"]:
                continue
            return row
    return None


def resolve_locator(
    records: Records,
    *,
    artifact_id: uuid.UUID,
    locator: dict[str, object],
) -> str:
    """Resolve a block locator back to the exact original text.

    Reads the stored artifact and slices the byte span [byte_start, byte_end);
    the slice must match ``locator["text_sha256"]`` and decode to the recorded
    text. This is the verification that locators resolve to byte/line spans of
    the preserved evidence.
    """
    body = records.store.read(_artifact_row(records, artifact_id))
    start = _as_int(locator["byte_start"])
    end = _as_int(locator["byte_end"])
    span = body[start:end]
    recorded_sha = locator.get("text_sha256")
    if recorded_sha is not None and hashlib.sha256(span).hexdigest() != recorded_sha:
        raise BlockNotFound("locator byte span does not match stored text sha256")
    text = span.decode("utf-8")
    if (
        "text_sha256" in locator
        and hashlib.sha256(text.encode("utf-8")).hexdigest() != locator["text_sha256"]
    ):
        raise BlockNotFound("decoded locator text does not match stored text sha256")
    return text


def _artifact_row(records: Records, artifact_id: uuid.UUID) -> ArtifactModel:
    row = records.session.scalar(select(ArtifactModel).where(ArtifactModel.id == artifact_id))
    if row is None:
        raise BlockNotFound(f"artifact {artifact_id} not found")
    return row


def _as_int(value: object) -> int:
    """Coerce a JSON locator value to ``int`` (accepts int or numeric str)."""
    if isinstance(value, bool):
        raise BlockNotFound(f"locator value is not an integer: {value!r}")
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError as exc:
            raise BlockNotFound(f"locator value is not an integer: {value!r}") from exc
    raise BlockNotFound(f"locator value is not an integer: {value!r}")
