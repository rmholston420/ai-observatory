"""Safe-fetch policy (Step 05 task 1; BUILD_SPEC section 12.1 / 12.5).

Every user- or source-derived URL passes through this layer BEFORE any
network I/O. The policy is default-deny: a URL is fetchable only when its
scheme, host form, port, and every resolved address are explicitly allowed.

Design rules (spec 12.1):
- Loopback, private, link-local, reserved and carrier-grade NAT ranges are
  blocked, including IPv4-mapped IPv6 forms.
- The host must be a plain name or literal IP: no userinfo/credentials,
  no IPv6 zone ID. A literal IP is checked directly; a hostname is
  resolved and EVERY returned address is checked (11.5 DNS rebinding:
  the transport re-validates the actually-connected address).
- Only approved schemes/ports pass (defaults: http:80, https:443).
- Cloud metadata endpoints are blocked by address (169.254.169.254).

No I/O in this module: the resolver is injectable, so the SSRF unit
suite runs fully offline with fake resolvers (Step 05 house rules).
"""

from __future__ import annotations

import ipaddress
import socket
from dataclasses import dataclass, field
from typing import Protocol
from urllib.parse import SplitResult, urlsplit

CLOUD_METADATA_ADDRESSES = frozenset(
    {ipaddress.ip_address("169.254.169.254"), ipaddress.ip_address("fd00:ec2::254")}
)

DEFAULT_APPROVED_PORTS = frozenset({80, 443})


class PolicyError(Exception):
    """The policy refused the target. Message names the reason (no secrets)."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class Resolver(Protocol):
    """DNS resolver abstraction (injectable so tests run offline)."""

    def resolve(
        self, host: str, port: int
    ) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]: ...


def stdlib_resolver(host: str, port: int) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    """Default resolver: stdlib DNS (getaddrinfo). Production fetches only."""
    infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
    addresses: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = []
    for info in infos:
        try:
            ip = ipaddress.ip_address(info[4][0])
        except ValueError:
            continue
        if ip not in addresses:
            addresses.append(ip)
    return addresses


class _StdlibResolver:
    """Protocol-shaped wrapper around :func:`stdlib_resolver` (mypy can't
    match a bare function to the ``Resolver`` protocol structurally here)."""

    def resolve(self, host: str, port: int) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
        return stdlib_resolver(host, port)


def check_address(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> None:
    """Raise PolicyError when an IP is not in allowed public space."""
    if ip.version == 6 and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if ip in CLOUD_METADATA_ADDRESSES:
        raise PolicyError(f"cloud metadata endpoint address {ip} is blocked")
    if ip.is_loopback:
        raise PolicyError(f"loopback address {ip} is blocked")
    if ip.is_private:
        raise PolicyError(f"private address {ip} is blocked")
    if ip.is_link_local:
        raise PolicyError(f"link-local address {ip} is blocked")
    if ip.is_multicast or ip.is_reserved or ip.is_unspecified:
        raise PolicyError(f"non-public address {ip} is blocked")
    if ip.version == 6 and ip.is_site_local:
        raise PolicyError(f"site-local address {ip} is blocked")


def check_host(host: str) -> None:
    """Structural host checks: no credentials, no zone, non-empty."""
    if "@" in host:
        raise PolicyError("embedded credentials in host are not allowed")
    if "%" in host:
        raise PolicyError("IPv6 zone ID in host is not allowed")
    if not host:
        raise PolicyError("empty host")


def normalize_host(value: str) -> str:
    host = value.strip().lower().rstrip(".")
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    return host


def is_ip_literal(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def port_of_url(parts: SplitResult) -> int:
    return parts.port if parts.port is not None else (443 if parts.scheme == "https" else 80)


@dataclass(frozen=True)
class FetchPolicy:
    """An allow/deny policy governing outbound fetches.

    ``allowed_schemes`` is an explicit allow-list (default http/https);
    anything else (file, gopher, dict, ftp, ...) is refused before I/O.
    Default-deny: a target is fetchable only when every check passes.
    """

    allowed_schemes: frozenset[str] = field(default_factory=lambda: frozenset({"http", "https"}))
    approved_ports: frozenset[int] = field(default_factory=lambda: DEFAULT_APPROVED_PORTS)
    resolver: Resolver | None = None

    def resolver_for(self) -> Resolver:
        return self.resolver if self.resolver is not None else _StdlibResolver()

    def validate_resolved(
        self,
        host: str,
        addresses: list[ipaddress.IPv4Address | ipaddress.IPv6Address],
    ) -> None:
        """Gate one hop: the target host plus the addresses it resolved to.

        Used for every redirect hop (spec 12.1 "validate every redirect")
        and by the safe transport to re-validate the actually-connected
        address (DNS rebinding defense, spec 11.5).
        """
        check_host(host)
        if not addresses:
            raise PolicyError(f"no addresses resolved for {host}")
        for ip in addresses:
            check_address(ip)

    def resolve_addresses(
        self, host: str, port: int
    ) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
        """Resolve ``host`` for port ``port`` without gating.

        Literal IPs are used directly (no resolver call — keeps SSRF tests
        for private literal targets fully offline). Hostnames go through
        the policy's resolver (stdlib DNS in production, fake in tests).
        """
        if is_ip_literal(host):
            return [ipaddress.ip_address(host)]
        return self.resolver_for().resolve(host, port)

    def resolve_hop(self, url: str) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
        """Structurally validate ``url`` and resolve one hop.

        Returns the allowed address list. Raises PolicyError on any
        structural, scheme, port, or address violation.
        """
        parts = urlsplit(url)
        self._check_url_structure(parts)
        host = normalize_host(parts.hostname or "")
        addresses = self.resolve_addresses(host, port_of_url(parts))
        self.validate_resolved(host, addresses)
        return addresses

    def validate_url(self, url: str, *, resolve: bool = True, max_addresses: int = 32) -> None:
        """Validate a full URL for fetching; raises PolicyError on refusal.

        ``resolve=False`` skips DNS (structure/scheme/port checks only).
        """
        parts = urlsplit(url)
        self._check_url_structure(parts)
        if not resolve:
            return
        host = normalize_host(parts.hostname or "")
        addresses = self.resolve_addresses(host, port_of_url(parts))
        if len(addresses) > max_addresses:
            raise PolicyError(f"host resolves to {len(addresses)} addresses (max {max_addresses})")
        self.validate_resolved(host, addresses)

    def _check_url_structure(self, parts: SplitResult) -> None:
        if parts.scheme not in self.allowed_schemes:
            raise PolicyError(f"scheme {parts.scheme!r} is not allowed")
        if "@" in parts.netloc:
            raise PolicyError("embedded credentials in URL are not allowed")
        if parts.hostname is None:
            raise PolicyError("URL has no host")
        host = normalize_host(parts.hostname)
        check_host(host)
        if parts.port is not None and parts.port not in self.approved_ports:
            raise PolicyError(f"port {parts.port} is not approved")
