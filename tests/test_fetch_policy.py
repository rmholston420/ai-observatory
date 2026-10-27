"""Offline SSRF and import tests for Step 05 (safe fetch + local import).

Run fully offline (no network, no real DB; the store tests use SQLite):

- Refusals happen BEFORE any network I/O: loopback, link-local (cloud
  metadata), and private-range targets are refused by the policy; for
  literal-IP targets no resolver is even consulted, and for hostnames the
  fake resolver proves the address gate fired before any connect.
- Redirects into private space abort the fetch (per-hop re-validation).
- Oversized bodies/headers are rejected, never accepted-truncated.
- Local import: ``..`` traversal, symlink escape, and absolute paths outside
  an allowed root are all refused; a known-good file under an allowed root
  resolves.
- The evidence store records successes and failures in
  ``fetch_observations`` and stores bytes content-addressed (exact-byte
  round trip; failures never leave an artifact behind).
"""

from __future__ import annotations

import hashlib
import ipaddress
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select
from tests.db_helpers import make_sqlite_engine, unique_bytes

from ai_observatory.db.models import ArtifactModel, FetchObservationModel
from ai_observatory.db.records import Records
from ai_observatory.fetch.fetcher import fetch_bytes
from ai_observatory.fetch.importer import ImportError, resolve_import_path
from ai_observatory.fetch.limits import (
    HeadersTooLarge,
    ResponseLimits,
    ResponseTooLarge,
    check_body_chunk,
    check_headers,
)
from ai_observatory.fetch.policy import FetchPolicy, PolicyError
from ai_observatory.fetch.store import store_fetched_bytes, store_imported_bytes

PUBLIC = ipaddress.ip_address("93.184.216.34")


class NoIoResolver:
    """A resolver that fails loudly if ever asked to resolve anything."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, int]] = []

    def resolve(self, host: str, port: int) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
        self.calls.append((host, port))
        raise AssertionError(f"resolver I/O attempted for {host}")


class FakeResolver:
    """Deterministic hostname -> addresses map (offline stand-in for DNS)."""

    def __init__(self, mapping: dict[str, list[str]], *, fail_on_unknown: bool = True) -> None:
        self.mapping = {k: [ipaddress.ip_address(v) for v in vs] for k, vs in mapping.items()}
        self.fail_on_unknown = fail_on_unknown
        self.calls: list[tuple[str, int]] = []

    def resolve(self, host: str, port: int) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
        self.calls.append((host, port))
        if host in self.mapping:
            return self.mapping[host]
        if self.fail_on_unknown:
            raise AssertionError(f"unexpected resolve for {host}")
        return []


@pytest.fixture
def no_io() -> NoIoResolver:
    return NoIoResolver()


@pytest.fixture
def public_policy() -> tuple[FetchPolicy, NoIoResolver]:
    resolver = NoIoResolver()
    return FetchPolicy(resolver=resolver), resolver


def _expect_refusal(policy: FetchPolicy, url: str, needle: str) -> None:
    with pytest.raises(PolicyError) as excinfo:
        policy.validate_url(url)
    assert needle in excinfo.value.reason.lower(), excinfo.value.reason


# --- pre-I/O refusals -------------------------------------------------------


class TestLoopbackRefused:
    def test_loopback_literal_ipv4(self, public_policy):
        policy, resolver = public_policy
        _expect_refusal(policy, "http://127.0.0.1/secret", "loopback")
        assert resolver.calls == []  # literal: refused without touching DNS

    def test_loopback_literal_ipv6(self, public_policy):
        policy, _ = public_policy
        _expect_refusal(policy, "http://[::1]/secret", "loopback")

    def test_localhost_resolving_loopback(self, no_io: NoIoResolver):
        resolver = FakeResolver({"localhost": ["127.0.0.1"]})
        policy = FetchPolicy(resolver=resolver)
        _expect_refusal(policy, "http://localhost/secret", "loopback")
        assert resolver.calls == [("localhost", 80)]  # gate fired before connect


class TestLinkLocalRefused:
    def test_cloud_metadata_address(self, public_policy):
        policy, resolver = public_policy
        _expect_refusal(policy, "http://169.254.169.254/latest/meta-data/", "blocked")
        assert resolver.calls == []

    def test_ipv6_link_local(self, public_policy):
        policy, _ = public_policy
        # fe80::1 is both link-local and private; either refusal is a refusal.
        _expect_refusal(policy, "http://[fe80::1]/", "blocked")

    def test_hostname_resolving_link_local(self):
        resolver = FakeResolver({"meta.internal": ["169.254.169.254"]})
        policy = FetchPolicy(resolver=resolver)
        _expect_refusal(policy, "http://meta.internal/", "blocked")


class TestPrivateRangesRefused:
    @pytest.mark.parametrize(
        "host",
        [
            "10.0.0.1",  # 10/8
            "10.255.255.255",
            "172.16.0.1",  # 172.16/12
            "172.31.255.255",
            "192.168.1.1",  # 192.168/16
            "192.168.255.254",
        ],
    )
    def test_private_literal_ipv4(self, public_policy, host):
        policy, resolver = public_policy
        _expect_refusal(policy, f"http://{host}/internal", "private")
        assert resolver.calls == []

    def test_hostname_resolving_private(self):
        resolver = FakeResolver({"internal.corp": ["10.0.0.5"]})
        policy = FetchPolicy(resolver=resolver)
        _expect_refusal(policy, "http://internal.corp/admin", "private")
        assert resolver.calls == [("internal.corp", 80)]

    def test_ipv4_mapped_ipv6_is_unwrapped(self, public_policy):
        policy, _ = public_policy
        _expect_refusal(policy, "http://[::ffff:10.0.0.1]/", "private")

    def test_public_literal_passes(self, public_policy):
        policy, resolver = public_policy
        policy.validate_url(f"http://{PUBLIC}/")  # no refusal
        assert resolver.calls == []

    def test_public_hostname_passes(self):
        resolver = FakeResolver({"example.com": [str(PUBLIC)]})
        policy = FetchPolicy(resolver=resolver)
        policy.validate_url("http://example.com/")


class TestStructuralRefusals:
    @pytest.mark.parametrize(
        "url",
        [
            "file:///etc/passwd",
            "gopher://example.com/",
            "dict://example.com:11211/",
            "ftp://example.com/",
            "http://user:pass@example.com/",
            "http://example.com:8080/",  # non-approved port
            "http://[fe80::1%25eth0]/",  # zone ID (percent-escaped in URL)
            "https://",  # no host
        ],
    )
    def test_refused_before_io(self, public_policy, url):
        policy, resolver = public_policy
        with pytest.raises(PolicyError):
            policy.validate_url(url)
        assert resolver.calls == []


# --- redirect-into-private aborts (per-hop re-validation) -------------------


class _StubClient:
    """Minimal httpx.Client stand-in: scripted responses, no sockets."""

    def __init__(self, responses: list[httpx.Response]) -> None:
        self.responses = list(responses)
        self.gets: list[str] = []

    def get(self, url: str) -> httpx.Response:
        self.gets.append(url)
        if not self.responses:
            raise AssertionError(f"no scripted response for {url}")
        return self.responses.pop(0)


def _example_policy() -> FetchPolicy:
    return FetchPolicy(resolver=FakeResolver({"example.com": [str(PUBLIC)]}))


def test_redirect_into_private_aborts(monkeypatch):
    policy = _example_policy()
    stub = _StubClient(
        [
            httpx.Response(302, headers={"location": "http://10.0.0.5/secret"}),
            # A second response would be delivered if the hop were not gated.
            httpx.Response(200, content=b"should never be reached"),
        ]
    )
    monkeypatch.setattr("ai_observatory.fetch.fetcher.build_client", lambda *a, **k: stub)
    with pytest.raises(PolicyError) as excinfo:
        fetch_bytes("http://example.com/a", policy, ResponseLimits())
    assert "private" in excinfo.value.reason
    assert len(stub.gets) == 1  # aborted at hop 2, never dialed


def test_redirect_into_loopback_aborts(monkeypatch):
    policy = _example_policy()
    stub = _StubClient([httpx.Response(302, headers={"location": "http://127.0.0.1/"})])
    monkeypatch.setattr("ai_observatory.fetch.fetcher.build_client", lambda *a, **k: stub)
    with pytest.raises(PolicyError) as excinfo:
        fetch_bytes("http://example.com/a", policy, ResponseLimits())
    assert "loopback" in excinfo.value.reason
    assert len(stub.gets) == 1


def test_public_redirect_follows_and_returns_body(monkeypatch, public_policy):
    policy, _ = public_policy
    stub = _StubClient(
        [
            httpx.Response(302, headers={"location": f"http://{PUBLIC}/b"}),
            httpx.Response(200, content=b"final body"),
        ]
    )
    monkeypatch.setattr("ai_observatory.fetch.fetcher.build_client", lambda *a, **k: stub)
    body, observation = fetch_bytes(f"http://{PUBLIC}/a", policy, ResponseLimits())
    assert body == b"final body"
    assert observation["redirect_hops"] == 1
    assert observation["final_url"] == f"http://{PUBLIC}/b"


# --- oversized responses: rejected, never accepted-truncated ----------------


def test_oversized_body_rejected(monkeypatch, public_policy):
    policy, _ = public_policy
    limits = ResponseLimits(max_response_bytes=1_000, max_header_bytes=10_000)
    stub = _StubClient([httpx.Response(200, content=b"x" * 1_500)])
    monkeypatch.setattr("ai_observatory.fetch.fetcher.build_client", lambda *a, **k: stub)
    with pytest.raises(ResponseTooLarge):
        fetch_bytes(f"http://{PUBLIC}/big", policy, limits)


def test_oversized_headers_rejected(monkeypatch, public_policy):
    policy, _ = public_policy
    limits = ResponseLimits(max_response_bytes=10_000, max_header_bytes=64)
    stub = _StubClient([httpx.Response(200, headers={"X-Big": "y" * 1_000}, content=b"ok")])
    monkeypatch.setattr("ai_observatory.fetch.fetcher.build_client", lambda *a, **k: stub)
    with pytest.raises(HeadersTooLarge):
        fetch_bytes(f"http://{PUBLIC}/h", policy, limits)


def test_exact_size_limit_is_accepted():
    chunk, truncated = check_body_chunk(500, b"z" * 500, 1_000)
    assert not truncated and chunk == b"z" * 500


def test_one_byte_over_limit_flags_truncation():
    chunk, truncated = check_body_chunk(999, b"z" * 2, 1_000)
    assert truncated and chunk == b"z"  # remainder only; caller must reject


def test_header_size_gate():
    headers = [(b"x", b"v" * 40)]
    assert check_headers(headers, 1_000) == 45
    with pytest.raises(HeadersTooLarge):
        check_headers(headers, 44)


# --- local import: allowed roots, traversal, symlinks ------------------------


def test_import_known_good_file_under_allowed_root(tmp_path: Path):
    root = tmp_path / "docs"
    root.mkdir()
    good = root / "release.md"
    good.write_bytes(b"# release notes\n")
    resolved = resolve_import_path(good, [root])
    assert resolved == good.resolve()
    assert resolved.is_file()


def test_import_relative_name_anchors_to_root(tmp_path: Path):
    root = tmp_path / "docs"
    root.mkdir()
    (root / "release.md").write_bytes(b"v1")
    resolved = resolve_import_path("release.md", [root])
    assert resolved == (root / "release.md").resolve()


def test_import_traversal_outside_root_refused(tmp_path: Path):
    root = tmp_path / "docs"
    root.mkdir()
    (root / "a.md").write_bytes(b"inside")
    (tmp_path / "passwd").write_bytes(b"root:x:0:0")
    for target in (
        tmp_path / "docs" / ".." / "passwd",
        "docs/../passwd",
        "../passwd",
    ):
        # Refused either because the canonical path lands outside the root
        # ("not inside") or the anchored path does not exist as a file under
        # the root ("not a regular file") — both are hard refusals with no
        # bytes read.
        with pytest.raises(ImportError):
            resolve_import_path(target, [root])


def test_import_absolute_outside_root_refused(tmp_path: Path):
    root = tmp_path / "docs"
    root.mkdir()
    with pytest.raises(ImportError) as excinfo:
        resolve_import_path("/etc/passwd", [root])
    assert "not inside" in excinfo.value.reason


def test_import_symlink_escape_refused(tmp_path: Path):
    root = tmp_path / "docs"
    root.mkdir()
    outside = tmp_path / "secrets"
    outside.mkdir()
    (outside / "cred.md").write_bytes(b"top secret")
    (root / "link.md").symlink_to(outside / "cred.md")
    with pytest.raises(ImportError) as excinfo:
        resolve_import_path(root / "link.md", [root])
    assert "not inside" in excinfo.value.reason


def test_import_directory_symlink_escape_refused(tmp_path: Path):
    root = tmp_path / "docs"
    root.mkdir()
    outside = tmp_path / "secrets"
    (outside / "sub").mkdir(parents=True)
    (outside / "sub" / "cred.md").write_bytes(b"top secret")
    (root / "linkdir").symlink_to(outside / "sub")
    with pytest.raises(ImportError) as excinfo:
        resolve_import_path(root / "linkdir" / "cred.md", [root])
    assert "not inside" in excinfo.value.reason


def test_import_no_roots_configured_refused(tmp_path: Path):
    with pytest.raises(ImportError) as excinfo:
        resolve_import_path(tmp_path / "x.md", [])
    assert "disabled" in excinfo.value.reason


def test_import_non_file_refused(tmp_path: Path):
    root = tmp_path / "docs"
    (root / "subdir").mkdir(parents=True)
    with pytest.raises(ImportError) as excinfo:
        resolve_import_path(root / "subdir", [root])
    assert "not a file" in excinfo.value.reason
    with pytest.raises(ImportError) as excinfo2:
        resolve_import_path(root / "missing.md", [root])
    assert "not a regular file" in excinfo2.value.reason


# --- evidence store (SQLite): round trip + failure recording -----------------


@pytest.fixture
def env(tmp_path: Path):
    engine, factory = make_sqlite_engine()
    session = factory()
    records = Records(session, tmp_path / "artifacts")
    workspace = records.create_workspace("fetch-test-ws")
    source = records.create_source(workspace, connector_type="web", endpoint="https://example.com/")
    yield records, session, workspace, source
    session.close()
    engine.dispose()


def _rows(session) -> list[FetchObservationModel]:
    return list(session.scalars(select(FetchObservationModel)))


def test_store_imported_bytes_roundtrip(env, tmp_path: Path):
    records, session, workspace, source = env
    root = tmp_path / "imports"
    root.mkdir()
    payload = unique_bytes("import-roundtrip")
    doc = root / "doc.md"
    doc.write_bytes(payload)

    result = store_imported_bytes(
        session, source, target=doc, allowed_roots=[root], store=records.store
    )
    session.commit()

    assert result.ok
    assert result.reason is None
    assert result.artifact_id is not None
    assert result.sha256 == hashlib.sha256(payload).hexdigest()

    rows = _rows(session)
    assert len(rows) == 1
    assert rows[0].artifact_id == result.artifact_id
    assert rows[0].error is None
    assert rows[0].request_identity == f"file:{doc}"

    artifact = session.get(ArtifactModel, result.artifact_id)
    got = records.store.read(artifact)
    assert got == payload  # exact-byte round trip through the artifact spine


def test_store_import_refusal_recorded_and_no_evidence(env, tmp_path: Path):
    records, session, workspace, source = env
    root = tmp_path / "imports"
    root.mkdir()
    (tmp_path / "outside.md").write_bytes(b"outside bytes")

    result = store_imported_bytes(
        session,
        source,
        target=tmp_path / "outside.md",
        allowed_roots=[root],
        store=records.store,
    )
    session.commit()

    assert not result.ok
    assert result.reason == "import_refused"
    assert result.artifact_id is None
    rows = _rows(session)
    assert len(rows) == 1
    assert rows[0].error is not None and "import_refused" in rows[0].error
    assert rows[0].artifact_id is None  # nothing stored as evidence


def test_store_fetched_refusal_recorded_offline(env, no_io: NoIoResolver):
    records, session, workspace, source = env
    policy = FetchPolicy(resolver=no_io)

    result = store_fetched_bytes(
        session,
        source,
        url="http://169.254.169.254/latest/meta-data/",
        policy=policy,
        limits=ResponseLimits(),
        store=records.store,
    )
    session.commit()

    assert not result.ok
    assert result.reason == "policy_refused"
    assert result.artifact_id is None
    assert no_io.calls == []  # refused before any I/O
    rows = _rows(session)
    assert len(rows) == 1
    assert rows[0].error is not None and "policy_refused" in rows[0].error


def test_store_dedupes_identical_bytes(env, tmp_path: Path):
    records, session, workspace, source = env
    root = tmp_path / "imports"
    root.mkdir()
    payload = unique_bytes("dedupe")
    doc = root / "doc.md"
    doc.write_bytes(payload)

    first = store_imported_bytes(
        session, source, target=doc, allowed_roots=[root], store=records.store
    )
    second = store_imported_bytes(
        session, source, target=doc, allowed_roots=[root], store=records.store
    )
    session.commit()

    assert first.ok and second.ok
    assert first.artifact_id == second.artifact_id  # content addressing
    assert len(_rows(session)) == 2  # one observation per attempt
