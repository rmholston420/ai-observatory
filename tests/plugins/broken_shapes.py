"""Test-only objects that deliberately violate the ParseProfile shape.

Used by ``tests/test_parsing_plugins.py`` to prove that protocol-shape
validation rejects them with :class:`ai_observatory.parsing.plugins.PluginError`.
"""

from __future__ import annotations


class MissingParseProfile:
    """Has ``name`` and ``version`` but no ``parse`` — must be rejected."""

    name = "broken-shape"
    version = "1.0"


class NonStringNameProfile:
    """Has all three attributes but a non-string ``name`` — must be rejected."""

    name = 123
    version = "1.0"

    def parse(self, raw: bytes, *, media_type: str | None = None) -> None:
        raise NotImplementedError
