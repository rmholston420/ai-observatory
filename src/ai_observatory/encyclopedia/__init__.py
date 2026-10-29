"""Living encyclopedia subsystem (spec §20).

Step 17 increments:
- inc 1: ``templates`` (§20.1 page structure) + ``pages`` (lifecycle, §20.3 notes)
- inc 2: ``synthesis`` + ``citations`` (claim-grounded compile, §20.2)
- inc 3: ``render`` (generated/human separation)
- inc 4: ``refresh`` (dependency-based staleness, §20.4)
- inc 5: ``export`` (wiki/ tree, §20.5)
"""

from ai_observatory.encyclopedia.pages import (
    EncyclopediaError,
    add_human_note,
    create_page,
    edit_human_note,
    latest_version,
    list_human_notes,
    page_versions,
    remove_human_note,
)
from ai_observatory.encyclopedia.templates import (
    NO_EVIDENCE_MARKER,
    PAGE_SECTIONS,
    empty_template,
    render_template,
    section_anchor,
    validate_section_name,
)

__all__ = [
    "NO_EVIDENCE_MARKER",
    "PAGE_SECTIONS",
    "EncyclopediaError",
    "add_human_note",
    "create_page",
    "empty_template",
    "edit_human_note",
    "latest_version",
    "list_human_notes",
    "page_versions",
    "remove_human_note",
    "render_template",
    "section_anchor",
    "validate_section_name",
]
