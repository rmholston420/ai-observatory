"""High-level safe fetch (Step 05 tasks 1-3; BUILD_SPEC section 12.1).

Combines the policy (pre-connection gate), the guarded transport
(connect-time re-validation for DNS rebinding, manual redirect validation)
and the response limits (truncated-reject, never silently accepted).

A successful fetch returns the full body bytes only when every limit held;
anything over a limit is a hard failure (``LimitExceeded``). Failed fetches
never raise swallowed exceptions: the caller records them in operational
state (see :mod:`ai_observatory.fetch.service`).
"""

from __future__ import annotations

import time
from urllib.parse import urljoin

from .limits import (
    FetchTimeout,
    ResponseLimits,
    ResponseTooLarge,
    check_body_chunk,
    check_headers,
)
from .policy import FetchPolicy
from .transport import SafeFetchError, build_client


def fetch_bytes(
    url: str,
    policy: FetchPolicy,
    limits: ResponseLimits,
    *,
    verify: bool = True,
    headers: dict[str, str] | None = None,
) -> tuple[bytes, dict[str, object]]:
    """Fetch ``url`` under policy + limits; return (body, observation).

    ``observation`` carries request/response metadata (final URL, status,
    hop count, timings, and the ETag / Last-Modified headers when present)
    suitable for a ``fetch_observations`` row and for connector cursor
    state (conditional re-requests). Raises:

    - :class:`PolicyError` — the target (or a redirect hop) was refused;
    - :class:`LimitExceeded` — a response exceeded a configured limit;
    - :class:`SafeFetchError` — transport-level failure after the policy
      gate passed (DNS failure, connection refused, HTTP 5xx, ...).

    ``headers`` are extra request headers (e.g. ``If-None-Match`` /
    ``If-Modified-Since`` for conditional fetches); the policy gate is
    applied identically, so conditional requests never bypass SSRF checks.
    A 304 Not-Modified response is returned as an empty body with
    ``response_status == 304`` (the caller treats it as "unchanged").
    """
    client = build_client(policy, verify=verify, timeout=limits.max_seconds, headers=headers)
    final_url = url
    # Pre-connection policy gate: the target (scheme, host form, port, and
    # every resolved address) is refused before any socket exists, so SSRF
    # refusals surface as PolicyError, as documented. The transport re-checks
    # the actually-connected address for DNS-rebinding defense.
    policy.validate_url(final_url)
    try:
        response = client.get(final_url)
    except Exception as exc:  # httpx transport errors after policy passed
        raise SafeFetchError("transport error", f"{type(exc).__name__}: {exc}") from exc

    hops = 1
    while response.is_redirect and hops <= limits.max_redirects:
        location = response.headers.get("location")
        if not location:
            raise SafeFetchError("redirect without location", final_url)
        final_url = urljoin(final_url, location)
        # Every redirect hop is re-validated by the same policy (spec 12.1).
        policy.validate_url(final_url)
        response = client.get(final_url)
        hops += 1
    if response.is_redirect:
        raise SafeFetchError("redirect limit exceeded", final_url)

    if response.status_code >= 400:
        raise SafeFetchError(f"HTTP {response.status_code}", final_url)

    # Headers gate (wire size) — rejected, never truncated-accepted.
    check_headers(
        [(k.encode("latin-1"), v.encode("latin-1")) for k, v in response.headers.multi_items()],
        limits.max_header_bytes,
    )

    # Body gate: stream with a running count; over the limit => reject.
    started = time.monotonic()
    deadline = started + limits.max_seconds
    body = bytearray()
    # httpx Response has no context-manager protocol (>=0.24); close the
    # stream explicitly so the connection is released after the body gate.
    try:
        for chunk in response.iter_bytes():
            if time.monotonic() > deadline:
                raise FetchTimeout("response", int(limits.max_seconds))
            usable, truncated = check_body_chunk(len(body), chunk, limits.max_response_bytes)
            body.extend(usable)
            if truncated:
                raise ResponseTooLarge(
                    "response body",
                    limits.max_response_bytes,
                    f"body exceeds {limits.max_response_bytes} bytes",
                )
    finally:
        response.close()

    observation: dict[str, object] = {
        "request_identity": url,
        "final_url": final_url,
        "response_status": response.status_code,
        "redirect_hops": hops - 1,
        "timings": {"elapsed_seconds": round(time.monotonic() - started, 3)},
        "headers_subset": {
            "content-type": response.headers.get("content-type"),
            "content-length": response.headers.get("content-length"),
            "etag": response.headers.get("etag"),
            "last-modified": response.headers.get("last-modified"),
        },
    }
    return bytes(body), observation
