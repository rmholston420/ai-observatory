"""Parsing layer (Step 06 stub profile; Step 08 completes the profiles).

A *parser profile* turns the raw bytes of one document version into typed
content blocks with locators that resolve back to the stored artifact.
The profile is selected by name+version; Step 08 adds the HTML profile
without changing the pipeline.
"""

from ai_observatory.parsing.base import Block, ParsedDocument, ParseProfile
from ai_observatory.parsing.html_profile import HTML_PROFILE_NAME, HTML_PROFILE_VERSION, HtmlProfile
from ai_observatory.parsing.markdown import MARKDOWN_PROFILE_NAME, MarkdownProfile

__all__ = [
    "Block",
    "HTML_PROFILE_NAME",
    "HtmlProfile",
    "MARKDOWN_PROFILE_NAME",
    "MarkdownProfile",
    "ParsedDocument",
    "ParseProfile",
    "get_profile",
]


def get_profile(name: str, version: str | None = None) -> ParseProfile:
    """Resolve a parser profile by name (and version when given).

    Unknown names raise ``KeyError`` — the pipeline must fail loudly rather
    than silently fall back to a different parser (spec §5: no faking).
    """
    profiles: dict[tuple[str, str | None], ParseProfile] = {
        (MARKDOWN_PROFILE_NAME, None): MarkdownProfile(),
        (HTML_PROFILE_NAME, None): HtmlProfile(),
        (HTML_PROFILE_NAME, HTML_PROFILE_VERSION): HtmlProfile(),
    }
    key = (name, version)
    if key not in profiles:
        known = sorted(n for n, _ in profiles)
        raise KeyError(f"unknown parser profile {name!r} version={version!r}; known: {known}")
    return profiles[key]
