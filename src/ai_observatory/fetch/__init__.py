"""Safe fetch and local import (Step 05; BUILD_SPEC section 12).

Public surface:

- :class:`FetchPolicy` — default-deny URL policy (scheme/host/port/address);
- :class:`ResponseLimits` — response size/header/time caps (truncated-reject);
- :func:`fetch_bytes` — high-level safe fetch (policy + guarded transport + limits);
- :func:`resolve_import_path` — local import under explicitly-allowed roots;
- :class:`StoreResult` / :func:`store_fetched_bytes` /
  :func:`store_imported_bytes` — evidence store over the Step 02 artifact
  spine with per-attempt ``fetch_observations`` records.
"""

from .fetcher import fetch_bytes
from .importer import ImportError, resolve_import_path
from .limits import (
    FetchTimeout,
    HeadersTooLarge,
    LimitExceeded,
    ResponseLimits,
    ResponseTooLarge,
    check_body_chunk,
    check_headers,
)
from .policy import (
    DEFAULT_APPROVED_PORTS,
    FetchPolicy,
    PolicyError,
    Resolver,
    stdlib_resolver,
)
from .store import StoreResult, store_fetched_bytes, store_imported_bytes
from .transport import SafeFetchError, build_client

__all__ = [
    "DEFAULT_APPROVED_PORTS",
    "FetchPolicy",
    "FetchTimeout",
    "HeadersTooLarge",
    "ImportError",
    "LimitExceeded",
    "PolicyError",
    "ResponseLimits",
    "ResponseTooLarge",
    "Resolver",
    "SafeFetchError",
    "StoreResult",
    "build_client",
    "check_body_chunk",
    "check_headers",
    "fetch_bytes",
    "resolve_import_path",
    "store_fetched_bytes",
    "store_imported_bytes",
    "stdlib_resolver",
]
