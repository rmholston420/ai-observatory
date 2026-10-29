"""Shared fixtures for integration tests (real PostgreSQL at 172.17.0.1:8402).

These tests are marked ``db`` and are excluded from the offline suite
(``make test-unit``). Run them with ``make test-db``. The DB URL is captured
at import time because the autouse ``clean_aio_env`` fixture strips ``AIO_*``
variables per test. Tests are re-runnable: each uses a unique namespace and
the ``cleanup`` fixture deletes every row it creates.
"""

from __future__ import annotations

import hashlib
import os
import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from ai_observatory.config.settings import Settings, StorageSection
from ai_observatory.db import Records, make_session_factory
from ai_observatory.db.engine import create_engine_from_settings
from ai_observatory.db.models import (
    AuditEventModel,
    BenchmarkObservationModel,
    ChangeSetModel,
    ClaimAssertionModel,
    ClaimEvidenceModel,
    ClaimModel,
    ContentBlockModel,
    ContextPacketModel,
    ContradictionProposalModel,
    DocumentLocationModel,
    DocumentModel,
    DocumentVersionModel,
    EntityModel,
    EntityNameModel,
    EntityRelationshipModel,
    EntityResolutionProposalModel,
    EventClusterMemberModel,
    ExternalIdentityModel,
    GlossaryEntryModel,
    InvalidationEventModel,
    JobAttemptModel,
    JobModel,
    NearDuplicateCandidateModel,
    OriginEvidenceModel,
    OriginGroupModel,
    OriginLinkModel,
    ParseRunModel,
    PrincipalModel,
    PrincipalTokenModel,
    ProjectProfileModel,
    PublicationRevisionModel,
    PublishedEffectModel,
    RevocationModel,
    SourceModel,
    SourcePolicyModel,
    TaxonomyAssignmentModel,
    TaxonomyChangeProposalModel,
    TaxonomyConceptModel,
    TranslatedBlockModel,
    TranslationAlignmentModel,
    TranslationFindingModel,
    TranslationRunModel,
    WorkspaceModel,
)  # noqa: F401 (models listed for cleanup visibility)

# Captured before clean_aio_env strips AIO_* vars (import time, collection phase).
_DB_URL = os.environ.get("AIO_DATABASE_URL")


@pytest.fixture(scope="module")
def db_engine():
    if not _DB_URL:
        pytest.fail("AIO_DATABASE_URL must be set to run db integration tests")
    settings = Settings(storage=StorageSection(database_url=_DB_URL))
    eng = create_engine_from_settings(settings)
    yield eng
    eng.dispose()


@pytest.fixture
def db_session(db_engine) -> Session:
    session = make_session_factory(db_engine)()
    yield session
    session.rollback()
    session.close()


@pytest.fixture
def records(db_session: Session, tmp_path) -> Records:
    return Records(db_session, tmp_path / "artifacts")


@pytest.fixture
def cleanup(db_session: Session):
    """Tracks the workspaces a test creates and deletes them (with children)."""

    class _NS:
        workspace_ids: list[uuid.UUID] = []

        def add_workspace(self, ws: WorkspaceModel) -> None:
            # Capture the id now, while ``ws`` is attached and loaded: at
            # teardown the instance may be expired/detached (the last
            # committed object often isn't the workspace), and reading
            # ``ws.id`` then triggers a disallowed attribute refresh. The
            # captured id works for uncommitted instances too (the row
            # simply won't exist, so the deletes are no-ops).
            self.workspace_ids.append(ws.id)

    ns = _NS()
    yield ns
    db_session.rollback()
    for ws_id in ns.workspace_ids:
        # Children that key off workspace_id are RESTRICT, so delete them
        # explicitly; location/policy rows key off their parent and are
        # removed via subquery (or would CASCADE). Artifacts are kept:
        # content-addressed and possibly shared across tests.
        source_ids = select(SourceModel.id).where(SourceModel.workspace_id == ws_id)
        doc_ids = select(DocumentModel.id).where(DocumentModel.workspace_id == ws_id)
        claim_ids = select(ClaimModel.id).where(ClaimModel.workspace_id == ws_id)
        assertion_ids = select(ClaimAssertionModel.id).where(
            ClaimAssertionModel.workspace_id == ws_id
        )
        principal_ids = select(PrincipalModel.id).where(PrincipalModel.workspace_id == ws_id)
        db_session.query(DocumentLocationModel).filter(
            DocumentLocationModel.document_id.in_(doc_ids)
        ).delete(synchronize_session=False)
        db_session.query(SourcePolicyModel).filter(
            SourcePolicyModel.source_id.in_(source_ids)
        ).delete(synchronize_session=False)
        # Claim spine: evidence -> assertions -> claims (all workspace-keyed).
        # Step 11 inc 2: benchmark observations + contradiction proposals key
        # off the workspace / assertions; delete them before the assertions go.
        db_session.query(BenchmarkObservationModel).filter(
            BenchmarkObservationModel.workspace_id == ws_id
        ).delete(synchronize_session=False)
        db_session.query(ContradictionProposalModel).filter(
            ContradictionProposalModel.workspace_id == ws_id
        ).delete(synchronize_session=False)
        # Claim ledger extraction (Step 11 inc 3): change_sets are
        # workspace-keyed; delete before the workspace goes away.
        db_session.query(ChangeSetModel).filter(ChangeSetModel.workspace_id == ws_id).delete(
            synchronize_session=False
        )
        # Step 12: publication / temporal rows are workspace-keyed
        # (publication_revisions, revocations, invalidation_events);
        # context_packets too. Delete before the workspace goes away.
        db_session.query(PublicationRevisionModel).filter(
            PublicationRevisionModel.workspace_id == ws_id
        ).delete(synchronize_session=False)
        db_session.query(RevocationModel).filter(RevocationModel.workspace_id == ws_id).delete(
            synchronize_session=False
        )
        db_session.query(InvalidationEventModel).filter(
            InvalidationEventModel.workspace_id == ws_id
        ).delete(synchronize_session=False)
        db_session.query(ContextPacketModel).filter(
            ContextPacketModel.workspace_id == ws_id
        ).delete(synchronize_session=False)
        # Step 15 inc 1: project profiles are workspace-keyed (RESTRICT).
        # Delete before the workspace goes away.
        db_session.query(ProjectProfileModel).filter(
            ProjectProfileModel.workspace_id == ws_id
        ).delete(synchronize_session=False)
        # Step 13: entity + taxonomy spine is workspace-keyed (RESTRICT on
        # the workspace). Delete workspace-keyed rows explicitly; names and
        # assignments CASCADE off their parents.
        entity_ids = select(EntityModel.id).where(EntityModel.workspace_id == ws_id)
        concept_ids = select(TaxonomyConceptModel.id).where(
            TaxonomyConceptModel.workspace_id == ws_id
        )
        db_session.query(EntityResolutionProposalModel).filter(
            EntityResolutionProposalModel.workspace_id == ws_id
        ).delete(synchronize_session=False)
        db_session.query(EntityRelationshipModel).filter(
            EntityRelationshipModel.workspace_id == ws_id
        ).delete(synchronize_session=False)
        db_session.query(TaxonomyChangeProposalModel).filter(
            TaxonomyChangeProposalModel.workspace_id == ws_id
        ).delete(synchronize_session=False)
        db_session.query(TaxonomyAssignmentModel).filter(
            TaxonomyAssignmentModel.concept_id.in_(concept_ids)
        ).delete(synchronize_session=False)
        db_session.query(TaxonomyConceptModel).filter(
            TaxonomyConceptModel.workspace_id == ws_id
        ).delete(synchronize_session=False)
        db_session.query(EntityNameModel).filter(EntityNameModel.entity_id.in_(entity_ids)).delete(
            synchronize_session=False
        )
        db_session.query(EntityModel).filter(EntityModel.workspace_id == ws_id).delete(
            synchronize_session=False
        )
        db_session.query(ClaimEvidenceModel).filter(
            ClaimEvidenceModel.assertion_id.in_(assertion_ids)
        ).delete(synchronize_session=False)
        db_session.query(ClaimAssertionModel).filter(
            ClaimAssertionModel.id.in_(assertion_ids)
        ).delete(synchronize_session=False)
        # Auth (Step 03): audit rows reference principals/tokens by id, tokens
        # reference principals; remove them before the principals/workspace.
        db_session.query(AuditEventModel).filter(
            (AuditEventModel.workspace_id == ws_id) | AuditEventModel.actor_id.in_(principal_ids)
        ).delete(synchronize_session=False)
        db_session.query(PrincipalTokenModel).filter(
            PrincipalTokenModel.principal_id.in_(principal_ids)
        ).delete(synchronize_session=False)
        # Jobs (Step 04): published_effects reference jobs (SET NULL) and the
        # workspace (SET NULL); job_attempts cascade off jobs. Delete the
        # effect rows, then attempts, then jobs before the workspace goes away
        # (its id is what ties them to this test's namespace).
        ws_job_ids = select(JobModel.id).where(JobModel.workspace_id == ws_id)
        db_session.query(PublishedEffectModel).filter(
            (PublishedEffectModel.workspace_id == ws_id)
            | PublishedEffectModel.job_id.in_(ws_job_ids)
        ).delete(synchronize_session=False)
        db_session.query(JobAttemptModel).filter(JobAttemptModel.job_id.in_(ws_job_ids)).delete(
            synchronize_session=False
        )
        db_session.query(JobModel).filter(JobModel.id.in_(ws_job_ids)).delete(
            synchronize_session=False
        )
        db_session.query(ClaimModel).filter(ClaimModel.id.in_(claim_ids)).delete(
            synchronize_session=False
        )
        # Evidence spine (Step 06): content blocks CASCADE off parse runs,
        # parse runs RESTRICT off document versions — delete both before the
        # versions go away (the ORM delete above does not cascade).
        version_ids = select(DocumentVersionModel.id).where(
            DocumentVersionModel.workspace_id == ws_id
        )
        # Translation spine (Step 09 inc 3): translated_blocks RESTRICT off
        # content_blocks, alignments/findings/translated_blocks CASCADE off
        # translation_runs. Delete the run-keyed children, then the runs,
        # BEFORE the content blocks go away (translated_blocks references
        # them).
        run_ids = select(TranslationRunModel.id).where(TranslationRunModel.workspace_id == ws_id)
        for model in (
            TranslationAlignmentModel,
            TranslationFindingModel,
            TranslatedBlockModel,
        ):
            db_session.query(model).filter(model.translation_run_id.in_(run_ids)).delete(
                synchronize_session=False
            )
        db_session.query(TranslationRunModel).filter(TranslationRunModel.id.in_(run_ids)).delete(
            synchronize_session=False
        )
        parse_run_ids = select(ParseRunModel.id).where(
            ParseRunModel.input_version_id.in_(version_ids)
        )
        db_session.query(ContentBlockModel).filter(
            ContentBlockModel.parse_run_id.in_(parse_run_ids)
        ).delete(synchronize_session=False)
        db_session.query(ParseRunModel).filter(ParseRunModel.id.in_(parse_run_ids)).delete(
            synchronize_session=False
        )
        # Dedup spine (Step 10 inc 1/2): origin_evidence CASCADEs off origin
        # links, origin_links off origin groups (workspace RESTRICT); delete
        # evidence -> links -> groups before the workspace. external_identities
        # carry a workspace RESTRICT FK (plus a document CASCADE), so delete
        # them before the workspace too. near_duplicate_candidates are
        # workspace-keyed RESTRICT (version FKs CASCADE) and
        # event_cluster_members key off origin groups — remove both here.
        link_ids = select(OriginLinkModel.id).where(
            OriginLinkModel.origin_group_id.in_(
                select(OriginGroupModel.id).where(OriginGroupModel.workspace_id == ws_id)
            )
        )
        db_session.query(NearDuplicateCandidateModel).filter(
            NearDuplicateCandidateModel.workspace_id == ws_id
        ).delete(synchronize_session=False)
        db_session.query(EventClusterMemberModel).filter(
            EventClusterMemberModel.cluster_id.in_(
                select(OriginGroupModel.id).where(OriginGroupModel.workspace_id == ws_id)
            )
        ).delete(synchronize_session=False)
        db_session.query(OriginEvidenceModel).filter(
            OriginEvidenceModel.origin_link_id.in_(link_ids)
        ).delete(synchronize_session=False)
        db_session.query(OriginLinkModel).filter(OriginLinkModel.id.in_(link_ids)).delete(
            synchronize_session=False
        )
        db_session.query(OriginGroupModel).filter(OriginGroupModel.workspace_id == ws_id).delete(
            synchronize_session=False
        )
        db_session.query(ExternalIdentityModel).filter(
            ExternalIdentityModel.workspace_id == ws_id
        ).delete(synchronize_session=False)
        for model in (
            DocumentVersionModel,
            DocumentModel,
            SourceModel,
            PrincipalModel,
            # Glossary (Step 09 inc 2): workspace-keyed, RESTRICT — delete
            # before the workspace. The self-FK superseded_by never blocks a
            # row delete (the chain is dropped row-by-row).
            GlossaryEntryModel,
        ):
            db_session.query(model).filter(model.workspace_id == ws_id).delete(
                synchronize_session=False
            )
        db_session.query(WorkspaceModel).filter(WorkspaceModel.id == ws_id).delete(
            synchronize_session=False
        )
    db_session.commit()


def unique_bytes(tag: str) -> bytes:
    """Bytes unique per test run (avoid cross-run content collisions)."""
    return f"{tag}-{hashlib.sha256(os.urandom(16)).hexdigest()[:16]}".encode()
