"""MCP integration (§19.5/§19.6): read + proposal tools, service identity.

The coding agent can search, read, build context, and *propose* — it can
never approve, delete, merge, change policy, or run shell/experiments
(§19.5). Authorization is enforced server-side in the domain layer
(:mod:`ai_observatory.mcp.identity`).
"""

from ai_observatory.mcp.identity import (
    McpIdentity,
    ScopeRefused,
    enforce,
    make_identity,
    require_workspace,
)
from ai_observatory.mcp.limits import DEFAULT_LIMIT, limit_output
from ai_observatory.mcp.tools_propose import register_proposal_tools
from ai_observatory.mcp.tools_read import ToolError, register_read_tools

__all__ = [
    "DEFAULT_LIMIT",
    "McpIdentity",
    "ScopeRefused",
    "ToolError",
    "enforce",
    "limit_output",
    "make_identity",
    "register_proposal_tools",
    "register_read_tools",
    "require_workspace",
]
