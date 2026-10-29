"""§20.5 Markdown export — the ``wiki/`` tree.

Layout (spec §20.5)::

    wiki/
      topics/      one .md per published page (latest version + human notes)
      entities/    one .md per entity (names + assigned concepts)
      research/    one .md per change set (proposal + approval state)
      changes/     pages.md — the page revision log
      manifests/   one .json per page (support manifest + snapshot metadata)

Every file carries the stable ID and snapshot metadata (workspace id,
publication revision, export timestamp). **The export is a view, not the
sole authoritative database** — files are regenerated, never edited by
hand, and say so in their header.

Human notes (§20.3) appear ONLY in a clearly delimited trailing block on
the topic page — the generated body never embeds note text.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ai_observatory.db.models import (
    ArtifactModel,
    ChangeSetModel,
    EntityModel,
    EntityNameModel,
    PublicationRevisionModel,
    TaxonomyAssignmentModel,
    TaxonomyConceptModel,
    TopicPageModel,
    TopicPageNoteModel,
    TopicPageVersionModel,
    WorkspaceModel,
)
from ai_observatory.db.records import Records

_HUMAN_NOTES_DELIMITER = "\n---\n\n<!-- human notes (separate from generated content) -->\n"


def _slug(title: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", title.casefold()).strip("-")
    return slug or "untitled"


@dataclass
class ExportReport:
    """What was written (flush-free; pure filesystem side effect)."""

    root: Path
    topics: list[str] = field(default_factory=list)
    entities: list[str] = field(default_factory=list)
    research: list[str] = field(default_factory=list)
    manifests: list[str] = field(default_factory=list)
    snapshot: dict[str, Any] = field(default_factory=dict)


def _snapshot(session: Session, *, workspace: WorkspaceModel, now: datetime) -> dict[str, Any]:
    """Stable snapshot metadata for export headers (view, not truth)."""
    revision = session.scalar(
        select(func.max(PublicationRevisionModel.revision)).where(
            PublicationRevisionModel.workspace_id == workspace.id
        )
    )
    return {
        "workspace_id": str(workspace.id),
        "publication_revision": revision,
        "exported_at": now.isoformat(),
    }


def _header(title: str, stable_id: str, snapshot: dict[str, Any]) -> str:
    return (
        f"# {title}\n\n"
        f"<!-- stable id: {stable_id} | snapshot: "
        f"workspace={snapshot['workspace_id']} "
        f"publication_revision={snapshot['publication_revision']} "
        f"exported_at={snapshot['exported_at']} -->\n\n"
        f"_Exported view — authoritative data lives in the database. "
        f"Regenerated on export; do not hand-edit._\n"
    )


def export_wiki(
    session: Session,
    records: Records,
    *,
    workspace: WorkspaceModel,
    out_dir: Path,
    now: datetime | None = None,
) -> ExportReport:
    """Render the §20.5 ``wiki/`` tree under ``out_dir`` (idempotent)."""
    now = now or datetime.now(UTC)
    snapshot = _snapshot(session, workspace=workspace, now=now)
    root = out_dir / "wiki"
    for sub in ("topics", "entities", "research", "changes", "manifests"):
        (root / sub).mkdir(parents=True, exist_ok=True)
    report = ExportReport(root=root, snapshot=snapshot)

    # ---- topics/ + manifests/ -------------------------------------------------
    pages = list(
        session.scalars(
            select(TopicPageModel)
            .where(TopicPageModel.workspace_id == workspace.id)
            .order_by(TopicPageModel.title)
        )
    )
    change_log_lines: list[str] = []
    for page in pages:
        latest = session.scalar(
            select(TopicPageVersionModel)
            .where(TopicPageVersionModel.topic_page_id == page.id)
            .order_by(TopicPageVersionModel.revision.desc())
            .limit(1)
        )
        if latest is None:
            continue
        content_artifact = session.get(ArtifactModel, latest.content_artifact_id)
        if content_artifact is None:  # pragma: no cover — FK integrity
            continue
        body = records.store.read(content_artifact).decode("utf-8")

        notes = list(
            session.scalars(
                select(TopicPageNoteModel)
                .where(TopicPageNoteModel.topic_page_id == page.id)
                .order_by(TopicPageNoteModel.section, TopicPageNoteModel.id)
            )
        )
        if notes:
            note_lines = ["## Human notes\n"]
            for n in notes:
                note_lines.append(
                    f"- **{n.section}**: {n.note} (note {str(n.id)[:8]}, "
                    f"updated {n.updated_at.isoformat()})"
                )
            body = body.rstrip() + _HUMAN_NOTES_DELIMITER + "\n".join(note_lines) + "\n"

        fname = f"{_slug(page.title)}.md"
        (root / "topics" / fname).write_text(
            _header(page.title, f"page:{page.id}", snapshot) + "\n" + body,
            encoding="utf-8",
        )
        report.topics.append(fname)

        manifest = dict(latest.supporting_claims or {})
        manifest["snapshot"] = snapshot
        manifest["page_id"] = str(page.id)
        manifest["title"] = page.title
        manifest["latest_revision"] = latest.revision
        manifest["latest_created_at"] = latest.created_at.isoformat()
        mfname = f"{_slug(page.title)}.json"
        (root / "manifests" / mfname).write_text(
            json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8"
        )
        report.manifests.append(mfname)

        # changes/ log rows (all revisions, newest first)
        versions = list(
            session.scalars(
                select(TopicPageVersionModel)
                .where(TopicPageVersionModel.topic_page_id == page.id)
                .order_by(TopicPageVersionModel.revision.desc())
            )
        )
        for v in versions:
            change_log_lines.append(
                f"- {v.created_at.isoformat()} | `{_slug(page.title)}` "
                f"(page {str(page.id)[:8]}) | revision {v.revision} | "
                f"{len((v.supporting_claims or {}).get('claims', []))} supporting claims"
            )

    (root / "changes" / "pages.md").write_text(
        _header("Page change log", "changes:pages", snapshot)
        + ("\n".join(change_log_lines) if change_log_lines else "_no published pages_")
        + "\n",
        encoding="utf-8",
    )

    # ---- entities/ ------------------------------------------------------------
    entities = list(
        session.scalars(select(EntityModel).where(EntityModel.workspace_id == workspace.id))
    )
    for entity in entities:
        names = list(
            session.scalars(select(EntityNameModel).where(EntityNameModel.entity_id == entity.id))
        )
        preferred = next(
            (nm for nm in names if nm.preferred),
            next(iter(names), None),
        )
        title = f"{preferred.name} ({entity.entity_type})" if preferred else entity.entity_type
        assignments = list(
            session.scalars(
                select(TaxonomyAssignmentModel).where(
                    TaxonomyAssignmentModel.target_kind == "entity",
                    TaxonomyAssignmentModel.target_id == entity.id,
                )
            )
        )
        lines = [
            _header(title, f"entity:{entity.id}", snapshot),
            f"- type: {entity.entity_type}",
        ]
        if names:
            lines.append("- names:")
            for nm in names:
                mark = " *(preferred)*" if nm.preferred else ""
                lines.append(f"  - {nm.name}{mark}" + (f" [{nm.language}]" if nm.language else ""))
        if assignments:
            lines.append("- assigned concepts:")
            for a in assignments:
                concept = session.get(TaxonomyConceptModel, a.concept_id)
                label = concept.label if concept else str(a.concept_id)[:8]
                lines.append(f"  - {label} (concept {str(a.concept_id)[:8]})")
        if not names and not assignments:
            lines.append("- _no admitted names or assignments yet_")
        ename = f"{_slug(preferred.name if preferred else entity.entity_type)}.md"
        (root / "entities" / ename).write_text("\n".join(lines) + "\n", encoding="utf-8")
        report.entities.append(ename)

    # ---- research/ ------------------------------------------------------------
    change_sets = list(
        session.scalars(
            select(ChangeSetModel)
            .where(ChangeSetModel.workspace_id == workspace.id)
            .order_by(ChangeSetModel.created_at)
        )
    )
    for cs in change_sets:
        lines = [
            _header(f"Change set {str(cs.id)[:8]}", f"change-set:{cs.id}", snapshot),
            f"- approval state: {cs.approval_state}",
            f"- proposed at: {cs.created_at.isoformat()}",
            "",
            "## Proposed changes",
            "",
            "```json",
            json.dumps(cs.proposed_changes, indent=2, sort_keys=True, default=str),
            "```",
        ]
        if cs.validation is not None:
            lines += [
                "",
                "## Validation",
                "",
                "```json",
                json.dumps(cs.validation, indent=2, sort_keys=True, default=str),
                "```",
            ]
        cname = f"change-set-{str(cs.id)[:8]}.md"
        (root / "research" / cname).write_text("\n".join(lines) + "\n", encoding="utf-8")
        report.research.append(cname)

    return report
