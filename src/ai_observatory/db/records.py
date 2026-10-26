"""Record facades (Step 02 tasks 2.2 / 2.4).

Small, explicit operations for the Step-02 records: workspaces, principals,
sources (+ policy/connector state), documents (+ locations), and document
versions linked to artifacts. All operations are transactional through the
caller's session; :meth:`publish_version` implements the acceptance rule that
a version row is only ever committed after its artifact bytes are durably
stored and verified.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ai_observatory.db.artifacts import ArtifactStore
from ai_observatory.db.models import (
    ArtifactModel,
    DocumentLocationModel,
    DocumentModel,
    DocumentVersionModel,
    PrincipalModel,
    SourceModel,
    SourcePolicyModel,
    WorkspaceModel,
)


class Records:
    def __init__(self, session: Session, artifact_root: Path | str):
        self.session = session
        self.store = ArtifactStore(artifact_root, session)

    # --- workspaces & principals ------------------------------------------

    def create_workspace(
        self,
        name: str,
        *,
        description: str | None = None,
        created_by: uuid.UUID | None = None,
    ) -> WorkspaceModel:
        ws = WorkspaceModel(name=name, description=description, created_by=created_by)
        self.session.add(ws)
        self.session.flush()
        return ws

    def get_workspace(self, name: str) -> WorkspaceModel | None:
        return self.session.scalar(select(WorkspaceModel).where(WorkspaceModel.name == name))

    def create_principal(
        self,
        workspace: WorkspaceModel,
        *,
        kind: str,
        display_name: str,
        created_by: uuid.UUID | None = None,
    ) -> PrincipalModel:
        principal = PrincipalModel(
            workspace_id=workspace.id,
            kind=kind,
            display_name=display_name,
            created_by=created_by,
        )
        self.session.add(principal)
        self.session.flush()
        return principal

    # --- sources ------------------------------------------------------------

    def create_source(
        self,
        workspace: WorkspaceModel,
        *,
        connector_type: str,
        endpoint: str,
        publisher: str | None = None,
        configured_languages: Sequence[str] | None = None,
        policy: dict[str, Any] | None = None,
        created_by: uuid.UUID | None = None,
    ) -> SourceModel:
        source = SourceModel(
            workspace_id=workspace.id,
            connector_type=connector_type,
            endpoint=endpoint,
            publisher=publisher,
            configured_languages=list(configured_languages or []),
            policy=dict(policy or {}),
            created_by=created_by,
        )
        self.session.add(source)
        self.session.flush()
        self.session.add(
            SourcePolicyModel(source_id=source.id)
        )  # default policy row (collection/retention/export allowed)
        self.session.flush()
        return source

    # --- documents & versions -----------------------------------------------

    def create_document(
        self,
        workspace: WorkspaceModel,
        source: SourceModel,
        *,
        stable_key: str,
        canonical_identifiers: Sequence[str] | None = None,
        title: str | None = None,
        created_by: uuid.UUID | None = None,
    ) -> DocumentModel:
        document = DocumentModel(
            workspace_id=workspace.id,
            source_id=source.id,
            stable_key=stable_key,
            canonical_identifiers=list(canonical_identifiers or []),
            title=title,
            created_by=created_by,
        )
        self.session.add(document)
        self.session.flush()
        return document

    def get_document(self, workspace: WorkspaceModel, stable_key: str) -> DocumentModel | None:
        return self.session.scalar(
            select(DocumentModel)
            .where(
                DocumentModel.workspace_id == workspace.id,
                DocumentModel.source_id.is_not(None),
                DocumentModel.stable_key == stable_key,
            )
            .limit(1)
        )

    def add_location(
        self,
        document: DocumentModel,
        *,
        url: str | None = None,
        external_identifier: str | None = None,
        kind: str = "url",
    ) -> DocumentLocationModel:
        location = DocumentLocationModel(
            document_id=document.id,
            url=url,
            external_identifier=external_identifier,
            kind=kind,
            last_valid_at=None if url is None else _utcnow(),
        )
        self.session.add(location)
        self.session.flush()
        return location

    def publish_version(
        self,
        document: DocumentModel,
        *,
        raw_bytes: bytes,
        source_published_at: datetime | None = None,
        source_modified_at: datetime | None = None,
        media_type: str | None = None,
        created_by: uuid.UUID | None = None,
    ) -> DocumentVersionModel:
        """Store raw bytes durably, verify, then link a version row.

        The artifact row and the version row are added to the caller's
        session but NOT committed here; the caller commits (e.g. via
        ``session_scope``). If anything raises before commit, nothing is
        published and no dangling reference exists (acceptance criterion 3).
        Duplicate raw digests on the same document are idempotent.
        """
        import hashlib

        digest = hashlib.sha256(raw_bytes).hexdigest()
        existing = self.session.scalar(
            select(DocumentVersionModel).where(
                DocumentVersionModel.document_id == document.id,
                DocumentVersionModel.raw_digest == digest,
            )
        )
        if existing is not None:
            return existing
        artifact = self.store.put(raw_bytes, media_type=media_type, created_by=created_by)
        version = DocumentVersionModel(
            workspace_id=document.workspace_id,
            document_id=document.id,
            raw_artifact_id=artifact.id,
            raw_digest=digest,
            source_published_at=source_published_at,
            source_modified_at=source_modified_at,
            created_by=created_by,
        )
        self.session.add(version)
        self.session.flush()
        return version

    # --- integrity helpers ----------------------------------------------------

    def verify_all(self) -> dict[str, list[str]]:
        """Re-hash every artifact on disk (spec §10.3)."""
        return self.store.scan_integrity()

    def verify_artifact(self, artifact: ArtifactModel) -> bool:
        """Return True when stored bytes still match the recorded sha256."""
        from ai_observatory.db.artifacts import ArtifactIntegrityError

        try:
            self.store.read(artifact)
            return True
        except ArtifactIntegrityError:
            return False


def _utcnow() -> datetime:
    from ai_observatory.db.models import utcnow

    return utcnow()
