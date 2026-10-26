"""Authentication and authorization (Step 03): tokens, scopes, audit.

- :mod:`service` -- token mint/verify/rotate/revoke + auth decisions.
- :mod:`admin` -- admin-scoped token operations, isolated from data plane.
- :mod:`evidence_gate` -- the single choke point for evidence disclosure.
"""

from ai_observatory.auth.service import (
    AuthDecision,
    AuthError,
    MintedToken,
    PrincipalIdentity,
    TokenError,
)

__all__ = ["AuthDecision", "AuthError", "MintedToken", "PrincipalIdentity", "TokenError"]
