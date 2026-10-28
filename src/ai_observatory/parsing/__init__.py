"""Parsing layer (Step 06 stub profile; Step 08 completes the profiles).

A *parser profile* turns the raw bytes of one document version into typed
content blocks with locators that resolve back to the stored artifact.
The profile is selected by name+version; Step 08 adds the HTML profile
without changing the pipeline.
"""

from ai_observatory.parsing.base import Block, ParsedDocument, ParseProfile
from ai_observatory.parsing.html_profile import HTML_PROFILE_NAME, HTML_PROFILE_VERSION, HtmlProfile
from ai_observatory.parsing.markdown import (
    MARKDOWN_PROFILE_NAME,
    MARKDOWN_PROFILE_VERSION,
    MarkdownProfile,
)

__all__ = [
    "Block",
    "HTML_PROFILE_NAME",
    "HTML_PROFILE_VERSION",
    "HtmlProfile",
    "MARKDOWN_PROFILE_NAME",
    "MARKDOWN_PROFILE_VERSION",
    "MarkdownProfile",
    "ParsedDocument",
    "ParseProfile",
    "clear_plugin_profiles",
    "get_profile",
    "register_profile",
    "select_profile",
]


# Built-in registry: (name, version) -> profile. Plugin profiles (Step 08
# increment 3) are merged in at run time by :func:`register_profile` — this
# module never imports a plugin. ``get_profile`` keeps its original
# contract exactly: the ``(name, version)`` key must be present, unknown
# names raise ``KeyError``. A plugin is therefore registered under BOTH
# ``(name, version)`` and ``(name, None)`` so the version-less lookup the
# pipeline uses (``get_profile("dummy-pdf")``) resolves it.
_BUILTIN_PROFILES: dict[tuple[str, str | None], ParseProfile] = {
    (MARKDOWN_PROFILE_NAME, None): MarkdownProfile(),
    (HTML_PROFILE_NAME, None): HtmlProfile(),
    (HTML_PROFILE_NAME, HTML_PROFILE_VERSION): HtmlProfile(),
}
_REGISTRY: dict[tuple[str, str | None], ParseProfile] = dict(_BUILTIN_PROFILES)


def register_profile(profile: ParseProfile) -> None:
    """Add (or replace) a profile in the registry.

    Plugin entry point used by ``ai_observatory.parsing.plugins``. The
    profile is stored under both ``(name, version)`` and ``(name, None)`` so
    that a version-less ``get_profile(name)`` — the pipeline's lookup —
    resolves it. Built-in lookups keep their exact behavior; a plugin that
    registers a built-in name shadows it in the registry, which is the
    plugin's own fault, not a pipeline fault.
    """
    _REGISTRY[(profile.name, profile.version)] = profile
    _REGISTRY[(profile.name, None)] = profile


def clear_plugin_profiles() -> None:
    """Restore the registry to its built-in state.

    Every plugin-registered entry is removed; built-in entries are re-added
    verbatim (in case a plugin shadowed a built-in ``(name, version)`` key).
    Intended for tests and for ``load_plugin_profiles`` reloads; the
    production pipeline never calls this.
    """
    for key in [k for k in _REGISTRY if k not in _BUILTIN_PROFILES]:
        del _REGISTRY[key]
    for key, profile in _BUILTIN_PROFILES.items():
        _REGISTRY[key] = profile


def get_profile(name: str, version: str | None = None) -> ParseProfile:
    """Resolve a parser profile by name (and version when given).

    Unknown names raise ``KeyError`` — the pipeline must fail loudly rather
    than silently fall back to a different parser (spec §5: no faking).
    """
    key = (name, version)
    if key not in _REGISTRY:
        known = sorted(n for n, _ in _REGISTRY)
        raise KeyError(f"unknown parser profile {name!r} version={version!r}; known: {known}")
    return _REGISTRY[key]


def select_profile(media_type: str | None) -> ParseProfile:
    """Pick the parser profile for a media type (pure, deterministic).

    ``text/html`` and ``application/xhtml+xml`` payloads get the HTML
    profile; everything else — including an unknown or missing media type —
    gets the Markdown/plain-text profile, which degrades cleanly on any
    plain-text document.
    """
    if media_type is not None:
        normalized = media_type.strip().lower()
        if normalized.startswith("text/html") or normalized.startswith("application/xhtml"):
            return HtmlProfile()
    return MarkdownProfile()
