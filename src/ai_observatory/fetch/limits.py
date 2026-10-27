"""Response limits (Step 05 task 2; BUILD_SPEC section 12.1).

Caps on response size (bytes), header size (bytes), and time (seconds).
A response over a limit is **truncated-rejected**, never silently
accepted: the body is cut at the limit and the fetch fails with
:class:`ResponseTooLarge` (headers) or the stream closes and the fetch
fails (body). No partial bytes are ever presented as success.
"""

from __future__ import annotations

from dataclasses import dataclass


class LimitExceeded(Exception):
    """A response exceeded a configured limit. The fetch is rejected."""

    def __init__(self, kind: str, limit: int, detail: str = "") -> None:
        super().__init__(f"{kind} limit exceeded: {detail}" if detail else f"{kind} limit exceeded")
        self.kind = kind
        self.limit = limit


class ResponseTooLarge(LimitExceeded):
    """Body exceeds max_response_bytes (truncated-rejected)."""


class HeadersTooLarge(LimitExceeded):
    """Response headers exceed max_header_bytes (rejected)."""


class FetchTimeout(LimitExceeded):
    """The response took longer than max_seconds (rejected)."""


@dataclass(frozen=True)
class ResponseLimits:
    """Configured response limits (spec 12.1 defaults, env-overridable)."""

    max_response_bytes: int = 10_000_000
    max_header_bytes: int = 64_000
    max_redirects: int = 5
    max_seconds: float = 30.0
    max_body_read_bytes: int = 10_000_000
    max_response_count: int = 1

    def __post_init__(self) -> None:
        if self.max_response_bytes <= 0:
            raise ValueError("max_response_bytes must be > 0")
        if self.max_header_bytes <= 0:
            raise ValueError("max_header_bytes must be > 0")
        if self.max_redirects < 0:
            raise ValueError("max_redirects must be >= 0")
        if self.max_seconds <= 0:
            raise ValueError("max_seconds must be > 0")
        if self.max_response_count <= 0:
            raise ValueError("max_response_count must be > 0")

    @classmethod
    def from_settings(cls, s: object) -> "ResponseLimits":
        fetch = getattr(s, "fetch", None)
        return cls(
            max_response_bytes=getattr(fetch, "max_response_bytes", 10_000_000),
            max_header_bytes=getattr(fetch, "max_header_bytes", 64_000),
            max_redirects=getattr(fetch, "max_redirects", 5),
            max_seconds=getattr(fetch, "max_seconds", 30.0),
            max_body_read_bytes=getattr(fetch, "max_body_read_bytes", 10_000_000),
            max_response_count=getattr(fetch, "max_response_count", 1),
        )


def check_headers(headers: list[tuple[bytes, bytes]], limit: int) -> int:
    """Return total header size; raise HeadersTooLarge if over limit.

    Counts header name + value + CRLF for each pair (wire size).
    """
    total = 0
    for name, value in headers:
        total += len(name) + len(value) + 4  # 4 = CRLF + separator
    if total > limit:
        raise HeadersTooLarge("response headers", limit, f"{total} > {limit}")
    return total


def check_body_chunk(
    read_so_far: int, chunk: bytes, limit: int
) -> tuple[bytes, bool]:
    """Return (usable_chunk, truncated).

    ``truncated`` is True when the body would exceed ``limit``; the
    caller must then reject the response (truncated-rejected, never
    silently accepted).
    """
    if read_so_far + len(chunk) > limit:
        remaining = limit - read_so_far
        return chunk[: max(0, remaining)], True
    return chunk, False
