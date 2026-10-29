"""Shared output size limiting for MCP tools (§19.6).

MCP tool output is size-limited: a tool never silently drops content, it
truncates with a visible marker and a machine-readable flag so an agent
knows there is more. The limit is per tool result, not per field.
"""

from __future__ import annotations

import json
from typing import Any

DEFAULT_LIMIT = 20_000  # chars


def limit_output(payload: Any, limit: int = DEFAULT_LIMIT) -> dict[str, Any]:
    """Render ``payload`` to JSON and truncate to ``limit`` chars.

    Returns ``{"data": ..., "result_truncated": bool, "result_chars": int}``.
    ``data`` is the parsed payload when it fits, or the truncated string
    (with a marker) when it does not — an agent can tell the two apart
    because the truncated case is a ``str`` and carries the flag.
    """
    text = json.dumps(payload, ensure_ascii=False, default=str, indent=2)
    if len(text) <= limit:
        return {"data": payload, "result_truncated": False, "result_chars": len(text)}
    marker = f"\n… [truncated at {limit} chars — result truncated to fit the MCP output limit]"
    return {
        "data": text[: limit - len(marker)] + marker,
        "result_truncated": True,
        "result_chars": len(text),
    }
