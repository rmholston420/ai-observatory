"""Safe HTTP transport (Step 05 tasks 1-3; BUILD_SPEC section 12.1).

A thin wrapper over httpx/httpcore that enforces the fetch policy at two
layers:

1. **Pre-connection**: the full URL is policy-validated (scheme, host form,
   port, every resolved address) BEFORE any request is sent. This makes the
   SSRF unit suite offline-safe: a private target is refused before any
   socket exists.

2. **Connect-time (DNS rebinding defense, spec 11.5)**: the pool's network
   backend is wrapped so that on every connect_tcp it re-validates the
   address actually dialed. httpcore performs DNS resolution itself, so the
   wrapper resolves the host through the policy's resolver at connect time,
   gates the address, and then dials that exact address — no window in which
   a rebinding resolver can swap a public IP for a private one between the
   pre-check and the connect.

Redirects (task 3): followed only while EVERY hop stays in allowed public
space. A 3xx Location is re-validated by the same policy before the next
request; a redirect into private space aborts the fetch. Hop count is capped.
"""

from __future__ import annotations

import ipaddress
import ssl
from typing import Iterator, Sequence

import httpcore
import httpx
from httpcore._backends.base import SOCKET_OPTION, NetworkBackend, NetworkStream
from httpcore._backends.sync import SyncBackend

from .policy import FetchPolicy, PolicyError, is_ip_literal, normalize_host


class SafeFetchError(Exception):
    """A fetch failed for policy, limit, or transport reasons.

    ``reason`` is a stable, log-safe category (no secrets, no URL bodies).
    """

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(detail or reason)
        self.reason = reason
        self.detail = detail


def guard_addresses(
    policy: FetchPolicy, host: str, port: int
) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    """Resolve ``host`` (via the policy resolver) and gate every address.

    Raises :class:`PolicyError` if any resolved address is not in allowed
    public space. Literal IPs are gated directly (no resolver call), which
    keeps SSRF tests for literal private targets fully offline.
    """
    if is_ip_literal(host):
        addresses = [ipaddress.ip_address(host)]
    else:
        addresses = policy.resolver_for().resolve(host, port)
    policy.validate_resolved(host, addresses)
    return addresses


class _PolicyNetworkStream(NetworkStream):
    """Passthrough stream; the address policy was applied at connect time."""

    def __init__(self, inner: NetworkStream) -> None:
        self._inner = inner

    def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
        return self._inner.read(max_bytes, timeout=timeout)

    def write(self, buffer: bytes, timeout: float | None = None) -> None:
        self._inner.write(buffer, timeout=timeout)

    def close(self) -> None:
        self._inner.close()

    def start_tls(
        self,
        ssl_context: ssl.SSLContext,
        server_hostname: str | None = None,
        timeout: float | None = None,
    ) -> NetworkStream:
        return self._inner.start_tls(
            ssl_context=ssl_context, server_hostname=server_hostname, timeout=timeout
        )

    def get_extra_info(self, info: str) -> object:
        return self._inner.get_extra_info(info)


class PolicyGuardBackend(NetworkBackend):
    """Network backend that re-validates every TCP connect (rebinding-safe).

    On connect_tcp the host is resolved through the policy's resolver (or
    the literal IP is used directly), the address is gated by the policy,
    and the socket is dialed to that exact gated address. If DNS rebinds
    the name between the pre-connection check and this connect, the new
    address fails the gate and the connect is refused.
    """

    def __init__(self, policy: FetchPolicy, delegate: NetworkBackend) -> None:
        self._policy = policy
        self._delegate = delegate

    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Sequence[SOCKET_OPTION] | None = None,
    ) -> NetworkStream:
        host_n = normalize_host(host)
        try:
            addresses = guard_addresses(self._policy, host_n, port)
        except PolicyError as exc:
            raise httpcore.ConnectError(exc.reason) from exc
        stream = self._delegate.connect_tcp(
            str(addresses[0]),
            port,
            timeout=timeout,
            local_address=local_address,
            socket_options=socket_options,
        )
        return _PolicyNetworkStream(stream)

    def connect_unix_socket(
        self,
        path: str,
        timeout: float | None = None,
        socket_options: Sequence[SOCKET_OPTION] | None = None,
    ) -> NetworkStream:
        raise httpcore.ConnectError("unix sockets are not allowed for fetches")

    def sleep(self, seconds: float) -> None:
        self._delegate.sleep(seconds)


def _insecure_context() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


class _SyncByteStream(httpx.SyncByteStream):
    def __init__(self, core_response: httpcore.Response) -> None:
        self._response = core_response
        self._closed = False

    def __iter__(self) -> Iterator[bytes]:
        try:
            yield from self._response
        finally:
            self.close()

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            self._response.close()


class _HttpcoreClientTransport(httpx.BaseTransport):
    """httpx BaseTransport over an httpcore ConnectionPool (synchronous)."""

    def __init__(self, pool: httpcore.ConnectionPool) -> None:
        self._pool = pool

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        timeout = request.extensions.get("timeout", {}) or {}
        httpcore_request = httpcore.Request(
            method=request.method,
            url=httpcore.URL(
                scheme=request.url.scheme,
                host=request.url.raw_host,
                port=request.url.port,
                target=request.url.raw_path,
            ),
            headers=[
                (k.encode("latin-1"), v.encode("latin-1"))
                for k, v in request.headers.multi_items()
            ],
            content=request.stream,
            extensions={"timeout": timeout},
        )
        response = self._pool.handle_request(httpcore_request)
        version = response.extensions.get("http_version", 11)
        reason = response.extensions.get("reason_phrase", b"").decode("latin-1")
        return httpx.Response(
            status_code=response.status,
            headers=[
                (k.decode("latin-1"), v.decode("latin-1"))
                for k, v in response.headers
            ],
            stream=_SyncByteStream(response),
            extensions={"reason_phrase": reason, "http_version": f"HTTP/{version}"},
        )

    def close(self) -> None:
        self._pool.close()


def build_client(
    policy: FetchPolicy,
    *,
    verify: bool = True,
    timeout: float = 10.0,
    headers: dict[str, str] | None = None,
) -> httpx.Client:
    """An httpx.Client whose every TCP connect is policy-gated.

    ``follow_redirects=False``: the fetcher follows redirects manually so
    each hop can be policy-validated (task 3).
    """
    backend = PolicyGuardBackend(policy, SyncBackend())
    pool = httpcore.ConnectionPool(
        max_connections=2,
        max_keepalive_connections=0,
        http2=False,
        network_backend=backend,
        ssl_context=None if verify else _insecure_context(),
    )
    return httpx.Client(
        transport=_HttpcoreClientTransport(pool),
        follow_redirects=False,
        verify=verify,
        timeout=httpx.Timeout(timeout, connect=timeout),
        headers=headers or {"User-Agent": "ai-observatory-fetcher/0.1"},
        limits=httpx.Limits(max_keepalive_connections=0, max_connections=2),
    )
