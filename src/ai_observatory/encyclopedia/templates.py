"""§20.1 topic-page template: the exact, ordered 15-section structure.

A missing section is a validation error, never an implicit blank: every
page skeleton carries all sections, and empty sections carry an HONEST
"no admitted evidence" marker — never fabricated prose (§20.2).
"""

from __future__ import annotations

# §20.1 — exact section names and order. Stable: renders as section
# anchors, note keys (inc 1/3), and synthesis section keys (inc 2).
PAGE_SECTIONS: tuple[str, ...] = (
    "Title",
    "Scope",
    "Definition",
    "Current approaches",
    "Mechanisms",
    "Implementation notes",
    "Trade-offs",
    "Failure modes",
    "Evidence summary",
    "Disagreements",
    "Recent changes",
    "Project implications",
    "Open questions",
    "Source coverage",
    "Freshness and review state",
)

# Honest empty marker: a section with no admitted supporting claim must
# say so rather than being silently blank or filled with prose.
NO_EVIDENCE_MARKER = "_No admitted evidence yet for this section._"

# §20.3 separation marker: human notes are spliced under the anchor of
# their section when rendering, but are NEVER part of the generated
# artifact (see inc 3 render).
_SECTION_ANCHOR = "<!-- section: {name} -->"


def section_anchor(name: str) -> str:
    """Stable HTML-comment anchor marking a section's start position."""
    return _SECTION_ANCHOR.format(name=name)


def validate_section_name(name: str) -> str:
    """Return the section name if it is a §20.1 section, else raise."""
    if name not in PAGE_SECTIONS:
        raise ValueError(f"unknown page section: {name!r} (must be one of {PAGE_SECTIONS})")
    return name


def empty_template() -> dict[str, str]:
    """All 15 sections present, each with the honest empty marker.

    ``Title`` gets a placeholder slug instead — a title is metadata, not
    an evidence-bearing paragraph, so it is exempt from the marker rule.
    """
    out: dict[str, str] = {}
    for name in PAGE_SECTIONS:
        out[name] = "" if name == "Title" else NO_EVIDENCE_MARKER
    return out


def render_template(sections: dict[str, str]) -> str:
    """Pure render: ordered sections → markdown skeleton with anchors.

    Raises ``ValueError`` on an unknown section key or a missing section —
    the template is complete or it is not (§20.1).
    """
    missing = [name for name in PAGE_SECTIONS if name not in sections]
    if missing:
        raise ValueError(f"template is missing sections: {missing}")
    unknown = [k for k in sections if k not in PAGE_SECTIONS]
    if unknown:
        raise ValueError(f"unknown sections in template: {unknown}")
    parts: list[str] = []
    for name in PAGE_SECTIONS:
        parts.append(section_anchor(name))
        parts.append(f"## {name}\n")
        body = sections[name].strip()
        parts.append(body if body else NO_EVIDENCE_MARKER)
        parts.append("")
    return "\n".join(parts)
