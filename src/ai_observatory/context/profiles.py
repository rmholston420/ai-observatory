"""Project profile management (§18.3).

Profiles are declarative: we STORE the approved repository paths and the
stack description, but we never scan the filesystem (§18.3 "Do not scan
arbitrary local paths"). A profile revision is the content hash of its four
data fields, so packet builders can pin "which profile" reproducibly.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ai_observatory.db.models import ProjectProfileModel

__all__ = [
    "ProfileError",
    "ProfileRevision",
    "create_profile",
    "get_profile",
    "list_profiles",
    "profile_content",
    "profile_revision",
    "update_profile",
]


class ProfileError(ValueError):
    """Raised on invalid profile data (bad paths, unknown fields, foreign ids)."""


@dataclass(frozen=True, slots=True)
class ProfileRevision:
    """Immutable identity of a profile's content at one moment."""

    profile_id: uuid.UUID
    revision: str
    schema_version: int


def _canonical(payload: Any) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def profile_content(profile: ProjectProfileModel) -> dict[str, Any]:
    """The four data fields, normalized to plain Python (never ORM objects)."""
    return {
        "repositories": list(profile.repositories or []),
        "stack": dict(profile.stack or {}),
        "constraints": dict(profile.constraints or {}),
        "interests": list(profile.interests or []),
    }


def profile_revision(profile: ProjectProfileModel) -> str:
    """Stable content hash (sha256, hex) of the profile data fields."""
    return hashlib.sha256(_canonical(profile_content(profile)).encode("utf-8")).hexdigest()


def _validate_payload(
    repositories: list[Any],
    stack: dict[str, Any] | None,
    constraints: dict[str, Any] | None,
    interests: list[Any],
) -> None:
    if not isinstance(repositories, list) or not isinstance(interests, list):
        raise ProfileError("repositories and interests must be lists")
    for repo in repositories:
        if not isinstance(repo, str) or not repo.startswith("/"):
            raise ProfileError(f"repository paths must be absolute approved paths, got {repo!r}")
    for interest in interests:
        if not isinstance(interest, str) or not interest.strip():
            raise ProfileError(f"interests must be non-empty strings, got {interest!r}")
    for label, value in (("stack", stack), ("constraints", constraints)):
        if value is not None and not isinstance(value, dict):
            raise ProfileError(f"{label} must be a mapping")


def create_profile(
    session: Session,
    workspace_id: uuid.UUID,
    *,
    name: str,
    repositories: list[str],
    stack: dict[str, Any] | None = None,
    constraints: dict[str, Any] | None = None,
    interests: list[str] | None = None,
    created_by: uuid.UUID | None = None,
) -> ProjectProfileModel:
    """Create (or idempotently return) a profile.

    Idempotent on (workspace, name): re-creating with identical content is a
    no-op; with different content it is an error — rename or update instead,
    so revisions stay auditable.
    """
    if not name.strip():
        raise ProfileError("name must be non-empty")
    _validate_payload(repositories, stack, constraints, interests or [])
    existing = session.scalars(
        select(ProjectProfileModel).where(
            ProjectProfileModel.workspace_id == workspace_id,
            ProjectProfileModel.name == name,
        )
    ).first()
    if existing is not None:
        if (
            _canonical(existing.repositories) == _canonical(repositories)
            and _canonical(existing.stack or {}) == _canonical(stack or {})
            and _canonical(existing.constraints or {}) == _canonical(constraints or {})
            and _canonical(existing.interests or []) == _canonical(interests or [])
        ):
            return existing
        raise ProfileError(
            f"profile {name!r} already exists in this workspace with different content"
        )
    profile = ProjectProfileModel(
        workspace_id=workspace_id,
        name=name,
        repositories=list(repositories),
        stack=dict(stack) if stack is not None else None,
        constraints=dict(constraints) if constraints is not None else None,
        interests=list(interests or []),
        created_by=created_by,
    )
    session.add(profile)
    session.flush()
    return profile


def get_profile(session: Session, workspace_id: uuid.UUID, name: str) -> ProjectProfileModel:
    profile = session.scalars(
        select(ProjectProfileModel).where(
            ProjectProfileModel.workspace_id == workspace_id,
            ProjectProfileModel.name == name,
        )
    ).first()
    if profile is None:
        raise ProfileError(f"no project profile {name!r} in this workspace")
    return profile


def list_profiles(session: Session, workspace_id: uuid.UUID) -> list[ProjectProfileModel]:
    return list(
        session.scalars(
            select(ProjectProfileModel)
            .where(ProjectProfileModel.workspace_id == workspace_id)
            .order_by(ProjectProfileModel.name)
        ).unique()
    )


def update_profile(
    session: Session,
    workspace_id: uuid.UUID,
    name: str,
    *,
    repositories: list[str],
    stack: dict[str, Any] | None = None,
    constraints: dict[str, Any] | None = None,
    interests: list[str] | None = None,
) -> ProfileRevision:
    """Replace the profile content and return the NEW revision.

    Revisions are content hashes, so the caller records the returned revision
    in the packet manifest; the row itself is replaced in place (the revision
    history is reconstructed from packet manifests, per §18.5
    ``project_profile_revision``).
    """
    profile = get_profile(session, workspace_id, name)
    _validate_payload(repositories, stack, constraints, interests or [])
    profile.repositories = list(repositories)
    profile.stack = dict(stack) if stack is not None else None
    profile.constraints = dict(constraints) if constraints is not None else None
    profile.interests = list(interests or [])
    session.flush()
    return ProfileRevision(
        profile_id=profile.id,
        revision=profile_revision(profile),
        schema_version=profile.schema_version,
    )
