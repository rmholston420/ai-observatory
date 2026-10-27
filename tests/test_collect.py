"""Offline collection-framework tests for Step 07 increment 1.

Run fully offline (no network, SQLite): the orchestrator takes an injectable
``fetcher`` so the whole collect cycle — conditional headers, 304
no-duplicate, idempotent re-collection, visible failure, cursor accounting —
is exercised without touching the network. Connector parsers are tested
against representative real payloads (an RSS 2.0 feed, a GitHub releases
JSON listing).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import pytest
from sqlalchemy import select
from tests.db_helpers import make_sqlite_engine, unique_bytes

from ai_observatory.collect import (
    CollectionItem,
    Connector,
    GithubReleasesConnector,
    RssAtomConnector,
    run_collection,
)
from ai_observatory.db.models import (
    ArtifactModel,
    ConnectorStateModel,
    DocumentModel,
    DocumentVersionModel,
)
from ai_observatory.db.records import Records
from ai_observatory.fetch.limits import ResponseLimits
from ai_observatory.fetch.policy import FetchPolicy


class StaticConnector(Connector):
    """Maps fetched bytes to a single evidence item (one item per body line)."""

    name = "static-test"

    def parse_items(self, body: bytes, url: str) -> list[CollectionItem]:
        items: list[CollectionItem] = []
        for line in body.decode("utf-8").splitlines():
            if line.strip():
                items.append(
                    CollectionItem(
                        stable_key=f"line:{line.strip()}",
                        raw_bytes=line.encode("utf-8"),
                        title=line.strip(),
                    )
                )
        return items


@pytest.fixture
def env(tmp_path: Path):
    engine, factory = make_sqlite_engine()
    session = factory()
    records = Records(session, tmp_path / "artifacts")
    workspace = records.create_workspace("collect-test-ws")
    source = records.create_source(
        workspace, connector_type="static-test", endpoint="http://example.org/feed"
    )
    yield records, session, workspace, source
    session.close()
    engine.dispose()


def _state(session, source) -> ConnectorStateModel:
    state = session.scalar(
        select(ConnectorStateModel).where(ConnectorStateModel.source_id == source.id)
    )
    if state is None:
        state = ConnectorStateModel(source_id=source.id, coverage_status="pending")
        session.add(state)
        session.flush()
    return state


def _fetcher_for(bodies: dict[str, tuple[int, bytes, dict[str, str]]]) -> Callable:
    """Build an injectable fetcher serving canned (status, body, headers)."""

    def fetcher(url, policy, limits, *, verify=True, headers=None):
        status, body, extra_headers = bodies[url]
        observation = {
            "request_identity": url,
            "final_url": url,
            "response_status": status,
            "redirect_hops": 0,
            "timings": {"elapsed_seconds": 0.0},
            "headers_subset": {"content-type": "text/plain", **extra_headers},
        }
        return body, observation

    return fetcher


RSS_FEED = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>Test Feed</title>
    <link>https://blog.example.org</link>
    <item>
      <title>First post</title>
      <link>https://blog.example.org/p1</link>
      <guid isPermaLink="true">https://blog.example.org/p1</guid>
      <description>&lt;p&gt;Hello world body.&lt;/p&gt;</description>
      <pubDate>Mon, 06 Oct 2026 08:00:00 GMT</pubDate>
    </item>
    <item>
      <title>Second post</title>
      <link>https://blog.example.org/p2</link>
      <guid isPermaLink="true">https://blog.example.org/p2</guid>
      <description>&lt;p&gt;Second body.&lt;/p&gt;</description>
      <pubDate>Tue, 07 Oct 2026 09:30:00 GMT</pubDate>
    </item>
  </channel>
</rss>
"""


class TestRssAtomConnector:
    def test_parse_items(self):
        items = RssAtomConnector().parse_items(RSS_FEED, "http://example.org/feed")
        assert [i.stable_key for i in items] == [
            "https://blog.example.org/p1",
            "https://blog.example.org/p2",
        ]
        assert items[0].title == "First post"
        assert b"Hello world body." in items[0].raw_bytes
        assert items[0].media_type == "text/html"
        assert items[0].url == "https://blog.example.org/p1"
        assert items[0].published_at is not None
        assert items[0].published_at.tzinfo is not None

    def test_unchanged_content_is_skipped_on_recollection(self, env):
        records, session, workspace, source = env
        fetcher = _fetcher_for({"http://example.org/feed": (200, RSS_FEED, {})})
        first = run_collection(
            session,
            records,
            source,
            RssAtomConnector(),
            FetchPolicy(),
            ResponseLimits(),
            fetcher=fetcher,
        )
        session.commit()
        assert first.collected == 2 and first.skipped == 0 and first.ok

        # Identical body again: everything idempotent-skip, no new versions.
        versions_before = len(list(session.scalars(select(DocumentVersionModel))))
        second = run_collection(
            session,
            records,
            source,
            RssAtomConnector(),
            FetchPolicy(),
            ResponseLimits(),
            fetcher=fetcher,
        )
        session.commit()
        assert second.collected == 0 and second.skipped == 2 and second.ok
        versions_after = len(list(session.scalars(select(DocumentVersionModel))))
        assert versions_after == versions_before

    def test_304_creates_nothing_and_marks_unchanged(self, env):
        records, session, workspace, source = env
        fetcher = _fetcher_for({"http://example.org/feed": (200, RSS_FEED, {"etag": '"v1"'})})
        first = run_collection(
            session,
            records,
            source,
            RssAtomConnector(),
            FetchPolicy(),
            ResponseLimits(),
            fetcher=fetcher,
        )
        session.commit()
        assert first.collected == 2
        state = _state(session, source)
        assert state.etag == '"v1"'

        # Server says 304 (If-None-Match honoured): no duplicates, unchanged.
        fetcher_304 = _fetcher_for({"http://example.org/feed": (304, b"", {})})
        seen_headers: list[dict[str, str] | None] = []

        def conditional(url, policy, limits, *, verify=True, headers=None):
            seen_headers.append(headers)
            return fetcher_304(url, policy, limits, headers=headers)

        second = run_collection(
            session,
            records,
            source,
            RssAtomConnector(),
            FetchPolicy(),
            ResponseLimits(),
            fetcher=conditional,
        )
        session.commit()
        assert second.unchanged and second.collected == 0 and second.ok
        assert seen_headers and seen_headers[0] == {"If-None-Match": '"v1"'}
        assert _state(session, source).coverage_status == "unchanged"
        assert len(list(session.scalars(select(DocumentVersionModel)))) == 2


class TestGithubReleasesConnector:
    def _releases_body(self, tags: list[str]) -> bytes:
        payload = [
            {
                "tag_name": tag,
                "name": f"Release {tag}",
                "html_url": f"https://github.com/o/r/releases/tag/{tag}",
                "published_at": "2026-10-01T10:00:00Z",
                "created_at": "2026-10-01T09:00:00Z",
                "body": f"notes for {tag}",
            }
            for tag in tags
        ]
        return json.dumps(payload).encode("utf-8")

    def test_parse_items(self):
        items = GithubReleasesConnector().parse_items(self._releases_body(["v2.0", "v1.9"]), "u")
        assert [i.external_identifier for i in items] == ["v2.0", "v1.9"]
        assert items[0].stable_key == "release:v2.0"
        parsed = json.loads(items[0].raw_bytes)
        assert parsed["tag_name"] == "v2.0"

    def test_non_json_body_is_a_parse_error(self):
        with pytest.raises(ValueError, match="not a JSON"):
            GithubReleasesConnector().parse_items(b"<html>nope</html>", "u")

    def test_cursor_advances_on_full_page_and_resets_on_short(self, env):
        records, session, workspace, source = env
        source = records.create_source(workspace, connector_type="github-releases", endpoint="o/r")
        connector = GithubReleasesConnector()
        state = _state(session, source)

        urls = connector.request_urls(state, "o/r")
        assert urls == ["https://api.github.com/repos/o/r/releases?per_page=30&page=1"]

        # Full page (PER_PAGE items): cursor advances to page 2.
        from ai_observatory.collect.github_releases import PER_PAGE

        connector.observe(state, {}, urls[0], item_count=PER_PAGE)
        assert state.cursor == "2"

        # Short page: listing fully consumed -> back to page 1.
        connector.observe(state, {}, urls[0], item_count=3)
        assert state.cursor == "1"

        # Unparsable page: safe reset.
        connector.observe(state, {}, urls[0], item_count=None)
        assert state.cursor == "1"

    def test_full_collection_run_and_idempotent_rerun(self, env):
        records, session, workspace, source = env
        source = records.create_source(workspace, connector_type="github-releases", endpoint="o/r")
        body = self._releases_body(["v1.0", "v1.1"])
        url = "https://api.github.com/repos/o/r/releases?per_page=30&page=1"
        fetcher = _fetcher_for({url: (200, body, {"etag": '"rel-1"'})})

        first = run_collection(
            session,
            records,
            source,
            GithubReleasesConnector(),
            FetchPolicy(),
            ResponseLimits(),
            fetcher=fetcher,
        )
        session.commit()
        assert first.collected == 2 and first.ok
        assert _state(session, source).etag == '"rel-1"'

        second = run_collection(
            session,
            records,
            source,
            GithubReleasesConnector(),
            FetchPolicy(),
            ResponseLimits(),
            fetcher=fetcher,
        )
        session.commit()
        assert second.collected == 0 and second.skipped == 2 and second.ok
        docs = list(session.scalars(select(DocumentModel)))
        assert {d.stable_key for d in docs} == {"release:v1.0", "release:v1.1"}


class TestFailureVisibility:
    def test_fetch_failure_recorded_not_raised(self, env):
        records, session, workspace, source = env

        def failing(url, policy, limits, *, verify=True, headers=None):
            from ai_observatory.fetch.transport import SafeFetchError

            raise SafeFetchError("connection refused", url)

        result = run_collection(
            session,
            records,
            source,
            StaticConnector(),
            FetchPolicy(),
            ResponseLimits(),
            fetcher=failing,
        )
        session.commit()
        assert not result.ok
        assert len(result.errors) == 1
        assert "SafeFetchError" in result.errors[0]
        assert _state(session, source).coverage_status == "error"

    def test_malformed_body_is_a_visible_error(self, env):
        records, session, workspace, source = env
        source = records.create_source(workspace, connector_type="github-releases", endpoint="o/r")
        url = "https://api.github.com/repos/o/r/releases?per_page=30&page=1"
        fetcher = _fetcher_for({url: (200, b"<not-json>", {})})
        result = run_collection(
            session,
            records,
            source,
            GithubReleasesConnector(),
            FetchPolicy(),
            ResponseLimits(),
            fetcher=fetcher,
        )
        session.commit()
        assert not result.ok
        assert "parse error" in result.errors[0]
        assert _state(session, source).coverage_status == "partial"

    def test_unique_payload_roundtrip_through_artifacts(self, env):
        records, session, workspace, source = env
        payload = unique_bytes("collect-roundtrip")
        fetcher = _fetcher_for({"http://example.org/feed": (200, payload, {})})
        result = run_collection(
            session,
            records,
            source,
            StaticConnector(),
            FetchPolicy(),
            ResponseLimits(),
            fetcher=fetcher,
        )
        session.commit()
        assert result.collected == 1
        version = session.scalar(select(DocumentVersionModel).limit(1))
        assert version is not None
        artifact = session.get(ArtifactModel, version.raw_artifact_id)
        assert artifact is not None
        assert records.store.read(artifact) == payload
