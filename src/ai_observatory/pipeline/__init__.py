"""Vertical-slice pipeline (Step 06): import -> store -> parse -> search -> inspect.

Thin orchestration over the Step 05 importer/evidence store and the Step 02
artifact spine + records — no parallel storage, no second source of truth.
"""

from ai_observatory.pipeline.evidence import (
    BlockNotFound,
    ImportParseResult,
    InspectBlockResult,
    import_and_parse,
    inspect_block,
    resolve_locator,
)
from ai_observatory.pipeline.search import (
    SearchResult,
    rank_blocks,
    search_blocks,
    tokenize,
)

__all__ = [
    "BlockNotFound",
    "InspectBlockResult",
    "ImportParseResult",
    "SearchResult",
    "import_and_parse",
    "inspect_block",
    "rank_blocks",
    "resolve_locator",
    "search_blocks",
    "tokenize",
]
