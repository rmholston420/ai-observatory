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
from ai_observatory.entities.merge import (
    MERGE_DECISIONS,
    decide_merge,
    revert_merge,
)
from ai_observatory.entities.relationships import (
    RELATIONSHIP_EDGE_TYPES,
    RelationshipError,
    add_relationship,
    propose_merge,
    relationships_of,
)
from ai_observatory.entities.taxonomy import (
    TAXONOMY_CHANGE_KINDS,
    TAXONOMY_TARGET_KINDS,
    TaxonomyError,
    apply_change,
    assign,
    assignments_of,
    concept_in_workspace,
    create_concept,
    propose_change,
)

__all__ = [
    "ENTITY_TYPES",
    "EntityError",
    "RelationshipError",
    "TaxonomyError",
    "MERGE_DECISIONS",
    "RELATIONSHIP_EDGE_TYPES",
    "TAXONOMY_CHANGE_KINDS",
    "TAXONOMY_TARGET_KINDS",
    "add_name",
    "add_relationship",
    "apply_change",
    "assign",
    "assignments_of",
    "concept_in_workspace",
    "create_concept",
    "create_entity",
    "decide_merge",
    "entity_in_workspace",
    "find_by_name",
    "names_of",
    "preferred_name",
    "propose_change",
    "propose_merge",
    "relationships_of",
    "revert_merge",
    "set_preferred_name",
]
