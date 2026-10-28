"""Entity and taxonomy domain package (spec §7.4)."""

from ai_observatory.entities.entities import (
    ENTITY_TYPES,
    EntityError,
    add_name,
    create_entity,
    entity_in_workspace,
    find_by_name,
    names_of,
    preferred_name,
)

__all__ = [
    "ENTITY_TYPES",
    "EntityError",
    "add_name",
    "create_entity",
    "entity_in_workspace",
    "find_by_name",
    "names_of",
    "preferred_name",
]
