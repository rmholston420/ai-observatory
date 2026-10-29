"""MCP service identity and per-tool scope enforcement (§19.6).

The MCP server runs with a **configured service identity**: a principal
(kind ``coding_agent`` by default) whose scopes are fixed at connection
start and never broader than :data:`ALLOWED_SCOPES`. Authorization is
enforced in the domain layer here — a tool refuses pre-write when the
identity lacks its required scope. Transport hints and prompt
instructions do not replace this (§19.6).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from ai_observatory.auth.service import ALLOWED_SCOPES, Scopes
from ai_observatory.db.models import WorkspaceModel


class ScopeRefused(Exception):
    """Raised when a tool is called under an identity lacking its scope."""

    def __init__(self, scope: str, scopes: Scopes) -> None:
        self.scope = scope
        self.granted = scopes.to_list()
        super().__init__(
            f"refused: identity lacks required scope {scope!r} (granted: {sorted(scopes)})"
        )


@dataclass(frozen=True)
class McpIdentity:
    """The service identity a connection runs under."""

    principal_id: uuid.UUID
    principal_kind: str
    workspace_id: uuid.UUID
    scopes: Scopes


def make_identity(
    *,
    principal_id: uuid.UUID,
    workspace_id: uuid.UUID,
    scopes: list[str] | tuple[str, ...] | frozenset[str],
    principal_kind: str = "coding_agent",
) -> McpIdentity:
    """Build an identity; scopes are intersected with ALLOWED_SCOPES.

    An agent cannot hold ``proposals:approve`` or ``admin`` by
    configuration here: unknown scopes are dropped and ``proposals:approve``
    is never granted to a non-human kind (defense in depth — the proposal
    tools additionally refuse approval-class mutations).
    """
    granted = frozenset(scopes) & ALLOWED_SCOPES
    if principal_kind != "human_operator":
        granted = granted - {"proposals:approve", "admin"}
    return McpIdentity(
        principal_id=principal_id,
        principal_kind=principal_kind,
        workspace_id=workspace_id,
        scopes=Scopes(granted),
    )


def enforce(identity: McpIdentity, scope: str) -> None:
    """Refuse (pre-write) when the identity lacks ``scope``."""
    if not identity.scopes.has(scope):
        raise ScopeRefused(scope, identity.scopes)


def require_workspace(
    session: Any, identity: McpIdentity, workspace_id: str | None
) -> WorkspaceModel:
    """Resolve the workspace a tool acts on; error if missing/foreign.

    ``workspace_id=None`` means the connection's home workspace (an MCP
    connection is single-workspace). An *explicit* foreign id is a
    refusal, not a silent redirect.
    """
    if workspace_id is None:
        workspace_id = str(identity.workspace_id)
    if workspace_id != str(identity.workspace_id):
        raise ValueError(
            "workspace_id does not match the connection workspace "
            f"(expected {identity.workspace_id})"
        )
    ws = session.get(WorkspaceModel, identity.workspace_id)
    if ws is None:
        raise ValueError(f"workspace {workspace_id} not found")
    return ws  # type: ignore[no-any-return]
