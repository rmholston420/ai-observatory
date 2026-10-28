"""Optional document-parser plugins (Step 08, increment 3).

Plugin loading is LAZY: nothing in this package (or in the pipeline) imports
a plugin module at startup. The pipeline calls :func:`load_plugin_profiles`
only when ``import_and_parse`` is asked for a ``parser_profile`` name that no
built-in profile provides, and the environment is scanned once per process
(module-level cache). Spec: no optional framework is a mandatory dependency.

The ``AIO_PARSER_PLUGINS`` environment variable is a colon-separated list of
``module:attr`` entries, e.g. ``AIO_PARSER_PLUGINS=my_pkg.htmlx:HTMLXProfile``.
Because the entry delimiter is the same colon as in ``module:attr``, the list
parses as pairs of consecutive segments — Python module and attribute names
never contain ``:``, so ``a:1:b:2`` means entries ``a:1`` and ``b:2`` (an odd
segment count is a :class:`PluginError`). Each attribute must be a
``ParseProfile``-shaped object (string ``name`` and ``version`` attributes
plus a ``parse`` callable); it is registered into the profile registry so
that ``get_profile(name)`` resolves it.

A broken entry (bad syntax, import error, missing attribute, wrong shape)
raises :class:`PluginError` at selection time and never touches the built-in
profiles: markdown and HTML parsing keep working after a failed load.
"""

from __future__ import annotations

import importlib
import os
from typing import Any, cast

from ai_observatory.parsing import register_profile
from ai_observatory.parsing.base import ParseProfile

ENV_PLUGINS = "AIO_PARSER_PLUGINS"

_MISSING = object()

# Module-level cache: the environment is scanned at most once per process,
# on the first non-built-in ``parser_profile`` selection (spec: the env is
# read at load time, not app startup, and not on every call). The cached
# OUTCOME is profiles or the PluginError of a broken entry — a broken
# plugin keeps failing loudly on every later selection.
_loaded: bool = False
_loaded_profiles: list[ParseProfile] = []
_load_error: PluginError | None = None


class PluginError(RuntimeError):
    """A parser plugin entry failed to load or does not have the right shape."""


def _validate_profile(entry: str, candidate: object) -> None:
    """Check the ParseProfile shape: string ``name``/``version`` + ``parse``."""
    for attr in ("name", "version", "parse"):
        if not hasattr(candidate, attr):
            raise PluginError(f"plugin {entry!r}: object has no {attr!r}")
    name = cast(Any, candidate).name
    version = cast(Any, candidate).version
    if not isinstance(name, str) or not name:
        raise PluginError(f"plugin {entry!r}: 'name' must be a non-empty str")
    if not isinstance(version, str) or not version:
        raise PluginError(f"plugin {entry!r}: 'version' must be a non-empty str")
    if not callable(cast(Any, candidate).parse):
        raise PluginError(f"plugin {entry!r}: 'parse' must be callable")


def register_profiles(profiles: list[ParseProfile]) -> None:
    """Merge plugin profiles into the registry (``get_profile`` resolves them).

    Each profile is registered under BOTH ``(name, version)`` and
    ``(name, None)`` (the pipeline's version-less lookup). Built-in names
    and their version lookups keep working exactly as before.
    """
    for profile in profiles:
        register_profile(profile)


def load_plugin_profiles() -> list[ParseProfile]:
    """Load + register the plugins named in ``AIO_PARSER_PLUGINS``.

    First call in the process: scan the env, import each ``module:attr``
    entry lazily, validate it against the ParseProfile shape, and register
    it. The outcome (profiles, or the :class:`PluginError` of a broken
    entry) is cached for the process lifetime; subsequent calls do not
    re-scan the environment or re-import, and a broken entry keeps raising
    the same error — it fails loudly at every selection, never silently.

    Returns ``[]`` when the variable is unset (the common case). Raises
    :class:`PluginError` — with the failing entry in the message — for a bad
    entry; built-in profile resolution is never affected by a failed load.
    """
    global _loaded, _loaded_profiles, _load_error
    if _loaded:
        if _load_error is not None:
            raise _load_error
        return _loaded_profiles

    _loaded = True
    profiles: list[ParseProfile] = []
    try:
        for entry in _parse_entries(os.environ.get(ENV_PLUGINS, "")):
            profile = _load_one(entry)
            if profile is not None:
                profiles.append(profile)
    except PluginError as exc:
        _load_error = exc
        _loaded_profiles = []
        raise
    _loaded_profiles = profiles
    return _loaded_profiles


def _parse_entries(raw: str) -> list[str]:
    """Colon-separated ``module:attr`` entries, parsed as segment pairs.

    The entry delimiter and the intra-entry separator are the same colon, so
    the list is paired up: ``a:1:b:2`` -> ``["a:1", "b:2"]``. Module and
    attribute names never contain ``:``; an odd segment count is a
    :class:`PluginError` (a malformed entry must fail loudly).
    """
    segments = [seg.strip() for seg in raw.split(":")]
    segments = [seg for seg in segments if seg]
    if len(segments) % 2 != 0:
        raise PluginError(
            f"plugin list {raw!r}: expected pairs of 'module' 'attr' segments "
            f"(colon-separated), got {len(segments)} non-empty segments"
        )
    return [f"{segments[i]}:{segments[i + 1]}" for i in range(0, len(segments), 2)]


def _load_one(entry: str) -> ParseProfile | None:
    """Import one ``module:attr`` entry, validate it, and register it."""
    if ":" not in entry:
        raise PluginError(f"plugin {entry!r}: expected a 'module:attr' entry")
    module_name, attr = (part.strip() for part in entry.split(":", 1))
    if not module_name or not attr:
        raise PluginError(f"plugin {entry!r}: expected a 'module:attr' entry")
    try:
        module = importlib.import_module(module_name)
    except ImportError as exc:
        raise PluginError(f"plugin {entry!r}: cannot import {module_name!r}: {exc}") from exc
    candidate = getattr(module, attr, _MISSING)
    if candidate is _MISSING:
        raise PluginError(f"plugin {entry!r}: module {module_name!r} has no attribute {attr!r}")
    _validate_profile(entry, candidate)
    register_profiles([cast(ParseProfile, candidate)])
    return cast(ParseProfile, candidate)


def clear_cache() -> None:
    """Reset the process-level load cache (tests simulating a new process)."""
    global _loaded, _loaded_profiles, _load_error
    _loaded = False
    _loaded_profiles = []
    _load_error = None
