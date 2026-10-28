"""Entity stable identity and names (spec §7.4).

Rules enforced here (deterministic, no LLM, no network):

- Entities have a STABLE UUID identity. Display names are observations,
  never identity keys (spec §7.4: "Never use display names as primary
  identity keys").
- Names carry preferred flag + language/script/observed source. At most
  ONE preferred name per entity; setting a new preferred demotes the old.
- ``add_name`` is idempotent on exact (entity, name): re-observing the
  same name returns the existing row (updated if the preferred flag
  changed) and never creates a second row.
- ``find_by_name`` is a LOOKUP over casefolded names — it returns
  entities, so two names of one entity resolve to the same stable id.

Flush, no commit.
"""

from __future__ import annotations

from uuid import UUID as _Uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from ai_observatory.db.models import (
    EntityModel,
    EntityNameModel,
    WorkspaceModel,
)


class EntityError(RuntimeError):
    """Raised for malformed entity operations."""


ENTITY_TYPES = (
    "person",
    "organization",
    "product",
    "component",
    "model",
    "benchmark",
    "dataset",
    "technology",
    "other",
)


def create_entity(
    session: Session,
    workspace: WorkspaceModel,
    entity_type: str,
    *,
    created_by: _Uuid | None = None,
) -> EntityModel:
    """Create a new stable-identity entity.

    Identity is the UUID — no names are required at creation time.
    """
    if entity_type not in ENTITY_TYPES:
        raise EntityError(f"unknown entity_type: {entity_type!r}")
    entity = EntityModel(
        workspace_id=workspace.id,
        entity_type=entity_type,
        created_by=created_by,
    )
    session.add(entity)
    session.flush()
    return entity


def add_name(
    session: Session,
    workspace: WorkspaceModel,
    entity: EntityModel,
    name: str,
    *,
    preferred: bool = False,
    language: str | None = None,
    script: str | None = None,
    observed_source: str | None = None,
) -> EntityNameModel:
    """Record a name/alias for an entity (idempotent on exact name).

    Re-observing the same (entity, name) returns the existing row; if the
    preferred flag differs it is reconciled (preferred demotes any other
    preferred name of the entity).
    """
    if not name or not name.strip():
        raise EntityError("name must be non-empty")
    name = name.strip()
    if entity.workspace_id != workspace.id:
        raise EntityError("entity belongs to a different workspace")

    existing = session.scalar(
        select(EntityNameModel).where(
            EntityNameModel.entity_id == entity.id,
            EntityNameModel.name == name,
        )
    )
    if existing is not None:
        if preferred != existing.preferred:
            _set_preferred(session, entity, name_row=existing, preferred=preferred)
            if language is not None and existing.language is None:
                existing.language = language
            if script is not None and existing.script is None:
                existing.script = script
            if observed_source is not None and existing.observed_source is None:
                existing.observed_source = observed_source
        return existing

    row = EntityNameModel(
        entity_id=entity.id,
        name=name,
        preferred=False,
        language=language,
        script=script,
        observed_source=observed_source,
    )
    session.add(row)
    session.flush()
    if preferred:
        _set_preferred(session, entity, name_row=row, preferred=True)
    return row


def _set_preferred(
    session: Session,
    entity: EntityModel,
    *,
    name_row: EntityNameModel,
    preferred: bool,
) -> None:
    if preferred:
        session.query(EntityNameModel).filter(EntityNameModel.entity_id == entity.id).update(
            {EntityNameModel.preferred: False},
            synchronize_session=False,
        )
        name_row.preferred = True
    else:
        name_row.preferred = False
    session.flush()
    session.expire_all()


def preferred_name(session: Session, entity: EntityModel) -> EntityNameModel | None:
    """The entity's single preferred name, if any."""
    return session.scalar(
        select(EntityNameModel).where(
            EntityNameModel.entity_id == entity.id,
            EntityNameModel.preferred.is_(True),
        )
    )


def names_of(session: Session, entity: EntityModel) -> list[EntityNameModel]:
    """All names/aliases of an entity (preferred first, then by name)."""
    rows = list(
        session.scalars(
            select(EntityNameModel)
            .where(EntityNameModel.entity_id == entity.id)
            .order_by(EntityNameModel.preferred.desc(), EntityNameModel.name)
        )
    )
    return rows


def find_by_name(session: Session, workspace: WorkspaceModel, name: str) -> list[EntityModel]:
    """Casefolded lookup of entities by any of their names/aliases.

    Names are a lookup, never the identity: the stable UUIDs come back,
    and multiple names of one entity resolve to the same entity.
    """
    folded = name.strip().casefold()
    if not folded:
        return []
    rows = session.scalars(select(EntityNameModel).where(EntityNameModel.name == name.strip()))
    entity_ids = {r.entity_id for r in rows}
    if not entity_ids:
        # Fall back to a casefolded scan (names stored verbatim).
        all_names = session.scalars(select(EntityNameModel))
        entity_ids = {r.entity_id for r in all_names if r.name.casefold() == folded}
    if not entity_ids:
        return []
    return list(
        session.scalars(
            select(EntityModel)
            .where(
                EntityModel.id.in_(entity_ids),
                EntityModel.workspace_id == workspace.id,
            )
            .order_by(EntityModel.created_at)
        )
    )


def entity_in_workspace(
    session: Session, workspace: WorkspaceModel, entity_id: _Uuid
) -> EntityModel:
    """Fetch an entity asserting it belongs to the workspace (else error)."""
    entity = session.get(EntityModel, entity_id)
    if entity is None or entity.workspace_id != workspace.id:
        raise EntityError(f"unknown entity in workspace: {entity_id}")
    return entity
