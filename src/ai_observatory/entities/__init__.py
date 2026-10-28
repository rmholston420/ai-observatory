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
from ai_observatory.entities.relationships import (
    RELATIONSHIP_EDGE_TYPES,
    RelationshipError,
    add_relationship,
    propose_merge,
    relationships_of,
)

__all__ = [
    "ENTITY_TYPES",
    "EntityError",
    "RELATIONSHIP_EDGE_TYPES",
    "RelationshipError",
    "add_name",
    "add_relationship",
    "create_entity",
    "entity_in_workspace",
    "find_by_name",
    "names_of",
    "preferred_name",
    "propose_merge",
    "relationships_of",
]
