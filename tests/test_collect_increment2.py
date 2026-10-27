"""Offline collection tests for Step 07 increment 2 connectors.

Same pattern as ``tests/test_collect.py``: fully offline (no network,
SQLite), the orchestrator's injectable ``fetcher`` serves canned bodies per
URL (``SafeFetchError`` for failures). Each connector is exercised at the
parser level against a realistic payload and through a full
``run_collection`` cycle, including the idempotent re-run (no duplicate
versions) invariant.
"""

from __future__ import annotations

import base64
import json
from collections.abc import Callable
from pathlib import Path

import pytest
import trafilatura
from sqlalchemy import select
from tests.db_helpers import make_sqlite_engine

from ai_observatory.collect import (
    run_collection,
)
from ai_observatory.collect.arxiv_metadata import ArxivMetadataConnector
from ai_observatory.collect.huggingface import HuggingFaceConnector
from ai_observatory.collect.watched_repo_files import WatchedRepoFilesConnector
from ai_observatory.collect.web_page import WebPageConnector
from ai_observatory.db.models import (
    ConnectorStateModel,
    DocumentModel,
    DocumentVersionModel,
)
from ai_observatory.db.records import Records
from ai_observatory.fetch.limits import ResponseLimits
from ai_observatory.fetch.policy import FetchPolicy
from ai_observatory.fetch.transport import SafeFetchError


@pytest.fixture
def env(tmp_path: Path):
    engine, factory = make_sqlite_engine()
    session = factory()
    records = Records(session, tmp_path / "artifacts")
    workspace = records.create_workspace("collect2-test-ws")
    source = records.create_source(
        workspace, connector_type="watched-repo-files", endpoint="o/r:a.txt"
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


def _fetcher_for(
    bodies: dict[str, tuple[int, bytes, dict[str, str]]],
) -> Callable:
    """Build an injectable fetcher serving canned (status, body, headers)."""

    def fetcher(url, policy, limits, *, verify=True, headers=None):
        if url not in bodies:
            raise SafeFetchError(f"no canned body for {url}", url)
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


def _run(records, session, source, connector, fetcher):
    return run_collection(
        session,
        records,
        source,
        connector,
        FetchPolicy(),
        ResponseLimits(),
        fetcher=fetcher,
    )


def _contents_payload(text: str, download_url: str | None = None) -> bytes:
    payload: dict[str, object] = {
        "name": "file",
        "content": base64.b64encode(text.encode("utf-8")).decode("ascii"),
        "encoding": "base64",
    }
    if download_url:
        payload["download_url"] = download_url
    return json.dumps(payload).encode("utf-8")


class TestWatchedRepoFilesConnector:
    URL_A = "https://api.github.com/repos/o/r/contents/README.md?ref=main"
    URL_B = "https://api.github.com/repos/o/r/contents/src/main.py?ref=main"

    def test_parse_items_single_file(self):
        body = _contents_payload("# Hello\nverbatim content", "https://raw.example/x")
        items = WatchedRepoFilesConnector().parse_items(body, self.URL_A)
        assert len(items) == 1
        item = items[0]
        assert item.stable_key == "repo-file:o/r:README.md"
        assert item.raw_bytes == b"# Hello\nverbatim content"
        assert item.title == "README.md"
        assert item.media_type == "text/markdown"
        assert item.url == "https://raw.example/x"
        assert item.external_identifier == "o/r@main:README.md"

    def test_parse_items_non_json_body_is_a_parse_error(self):
        with pytest.raises(ValueError, match="not a JSON contents payload"):
            WatchedRepoFilesConnector().parse_items(b"404: Not Found", self.URL_A)

    def test_parse_items_error_body_missing_content_is_a_parse_error(self):
        with pytest.raises(ValueError, match="no base64 content"):
            WatchedRepoFilesConnector().parse_items(
                json.dumps({"message": "Not Found"}).encode(), self.URL_A
            )

    def test_request_urls_one_per_file(self, env):
        records, session, workspace, source = env
        source = records.create_source(
            workspace,
            connector_type="watched-repo-files",
            endpoint="o/r:README.md,src/main.py",
        )
        state = _state(session, source)
        connector = WatchedRepoFilesConnector()
        assert connector.request_urls(state, source.endpoint) == [self.URL_A, self.URL_B]

    def test_multiple_files_collected_and_rerun_idempotent(self, env):
        records, session, workspace, source = env
        source = records.create_source(
            workspace,
            connector_type="watched-repo-files",
            endpoint="o/r:README.md,src/main.py",
        )
        fetcher = _fetcher_for(
            {
                self.URL_A: (200, _contents_payload("readme text", "https://raw.example/a"), {}),
                self.URL_B: (200, _contents_payload("print(1)", "https://raw.example/b"), {}),
            }
        )
        first = _run(records, session, source, WatchedRepoFilesConnector(), fetcher)
        session.commit()
        assert first.collected == 2 and first.ok
        assert _state(session, source).coverage_status == "ok"
        docs = list(session.scalars(select(DocumentModel)))
        assert {d.stable_key for d in docs} == {
            "repo-file:o/r:README.md",
            "repo-file:o/r:src/main.py",
        }

        versions_before = len(list(session.scalars(select(DocumentVersionModel))))
        second = _run(records, session, source, WatchedRepoFilesConnector(), fetcher)
        session.commit()
        assert second.collected == 0 and second.skipped == 2 and second.ok
        versions_after = len(list(session.scalars(select(DocumentVersionModel))))
        assert versions_after == versions_before

    def test_missing_file_visible_error_with_partial_coverage(self, env):
        records, session, workspace, source = env
        source = records.create_source(
            workspace,
            connector_type="watched-repo-files",
            endpoint="o/r:README.md,src/missing.py",
        )

        def fetcher(url, policy, limits, *, verify=True, headers=None):
            if url.endswith("src/missing.py?ref=main"):
                raise SafeFetchError("HTTP 404", url)
            return _fetcher_for({self.URL_A: (200, _contents_payload("ok", None), {})})(
                url, policy, limits, headers=headers
            )

        result = _run(records, session, source, WatchedRepoFilesConnector(), fetcher)
        session.commit()
        assert not result.ok
        assert result.collected == 1
        assert any("missing.py" in err and "SafeFetchError" in err for err in result.errors)
        assert _state(session, source).coverage_status == "partial"
        docs = list(session.scalars(select(DocumentModel)))
        assert {d.stable_key for d in docs} == {"repo-file:o/r:README.md"}


ARXIV_ATOM = b"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>ArXiv Query Results</title>
  <entry>
    <id>http://arxiv.org/abs/2401.12345v1</id>
    <title>Scaling Laws for Attention Models</title>
    <summary>We study how performance scales with parameters.</summary>
    <published>2024-01-19T18:00:00Z</published>
    <updated>2024-01-20T09:30:00Z</updated>
    <link href="http://arxiv.org/abs/2401.12345v1"/>
  </entry>
  <entry>
    <id>http://arxiv.org/abs/2402.99999v2</id>
    <title>Efficient Transformers Revisited</title>
    <summary>A follow-up study of sub-quadratic attention.</summary>
    <published>2024-02-05T10:00:00Z</published>
    <updated>2024-02-06T11:00:00Z</updated>
    <link href="http://arxiv.org/abs/2402.99999v2"/>
  </entry>
</feed>
"""


class TestArxivMetadataConnector:
    URL = "http://export.arxiv.org/api/query?search_query=cat:cs.LG&max_results=50"

    def test_request_urls_builds_query(self, env):
        records, session, workspace, source = env
        source = records.create_source(
            workspace, connector_type="arxiv-metadata", endpoint="cat:cs.LG"
        )
        state = _state(session, source)
        assert ArxivMetadataConnector().request_urls(state, source.endpoint) == [self.URL]

    def test_parse_items(self):
        items = ArxivMetadataConnector().parse_items(ARXIV_ATOM, self.URL)
        assert [i.stable_key for i in items] == ["2401.12345v1", "2402.99999v2"]
        first = items[0]
        assert first.title == "Scaling Laws for Attention Models"
        assert first.external_identifier == "2401.12345v1"
        assert first.url == "http://arxiv.org/abs/2401.12345v1"
        assert first.media_type == "text/plain"
        text = first.raw_bytes.decode("utf-8")
        assert "id: 2401.12345v1" in text
        assert "title: Scaling Laws for Attention Models" in text
        assert "summary: We study how performance scales" in text
        assert first.published_at is not None
        assert first.published_at.year == 2024
        assert first.modified_at is not None
        assert first.modified_at > first.published_at

    def test_parse_items_non_feed_is_a_parse_error(self):
        with pytest.raises(ValueError, match="no entries"):
            ArxivMetadataConnector().parse_items(b"<html>nope</html>", self.URL)

    def test_full_collection_run_and_idempotent_rerun(self, env):
        records, session, workspace, source = env
        source = records.create_source(
            workspace, connector_type="arxiv-metadata", endpoint="cat:cs.LG"
        )
        fetcher = _fetcher_for({self.URL: (200, ARXIV_ATOM, {"etag": '"arx-1"'})})
        first = _run(records, session, source, ArxivMetadataConnector(), fetcher)
        session.commit()
        assert first.collected == 2 and first.ok
        assert _state(session, source).etag == '"arx-1"'
        docs = list(session.scalars(select(DocumentModel)))
        assert {d.stable_key for d in docs} == {"2401.12345v1", "2402.99999v2"}

        versions_before = len(list(session.scalars(select(DocumentVersionModel))))
        second = _run(records, session, source, ArxivMetadataConnector(), fetcher)
        session.commit()
        assert second.collected == 0 and second.skipped == 2 and second.ok
        versions_after = len(list(session.scalars(select(DocumentVersionModel))))
        assert versions_after == versions_before


WEB_PAGE_URL = "https://example.com/article"
WEB_ARTICLE_HTML = (
    b"<html><head><title>My Article</title></head><body><article>"
    b"<h1>Header</h1>"
    b"<p>First paragraph with real content here.</p>"
    b"<p>Second paragraph of the article continues the discussion with more "
    b"words to ensure it counts as a paragraph.</p>"
    b"</article></body></html>"
)
# A page trafilatura cannot extract (its only text lives in <footer>, which it
# treats as boilerplate) — exercises the stdlib <p> fallback path.
WEB_FOOTER_HTML = (
    b"<html><head><title>Footer Page</title></head><body><footer>"
    b"<p>Footer copyright paragraph text that usually sits at the bottom of pages.</p>"
    b"</footer></body></html>"
)


class TestWebPageConnector:
    def test_parse_items_trafilatura_path(self):
        items = WebPageConnector().parse_items(WEB_ARTICLE_HTML, WEB_PAGE_URL)
        assert len(items) == 1
        item = items[0]
        assert item.stable_key == "web:632538290468e7a3"  # sha256(WEB_PAGE_URL)[:16]
        assert item.media_type == "text/plain"
        assert item.title == "My Article"
        assert item.url == WEB_PAGE_URL
        assert b"First paragraph with real content here." in item.raw_bytes
        assert b"Second paragraph" in item.raw_bytes

    def test_parse_items_fallback_path(self):
        # trafilatura returns None for this page (footer-only text); the
        # connector must fall back to the stdlib <p> extraction.
        assert trafilatura.extract(WEB_FOOTER_HTML.decode(), include_comments=False) is None
        items = WebPageConnector().parse_items(WEB_FOOTER_HTML, "https://example.com/footer")
        assert len(items) == 1
        item = items[0]
        assert item.title == "Footer Page"
        assert (
            item.raw_bytes
            == b"Footer copyright paragraph text that usually sits at the bottom of pages."
        )

    def test_parse_items_no_text_is_a_parse_error(self):
        page = b"<html><head><title>Empty</title></head><body></body></html>"
        with pytest.raises(ValueError, match="no extractable text"):
            WebPageConnector().parse_items(page, WEB_PAGE_URL)

    def test_full_collection_run_and_idempotent_rerun(self, env):
        records, session, workspace, source = env
        source = records.create_source(workspace, connector_type="web-page", endpoint=WEB_PAGE_URL)
        fetcher = _fetcher_for({WEB_PAGE_URL: (200, WEB_ARTICLE_HTML, {"etag": '"page-1"'})})
        first = _run(records, session, source, WebPageConnector(), fetcher)
        session.commit()
        assert first.collected == 1 and first.ok
        doc = session.scalar(select(DocumentModel))
        assert doc is not None and doc.title == "My Article"

        versions_before = len(list(session.scalars(select(DocumentVersionModel))))
        second = _run(records, session, source, WebPageConnector(), fetcher)
        session.commit()
        assert second.collected == 0 and second.skipped == 1 and second.ok
        versions_after = len(list(session.scalars(select(DocumentVersionModel))))
        assert versions_after == versions_before


HF_URL = "https://huggingface.co/api/datasets/huggingface/c4"
HF_METADATA = json.dumps(
    {
        "id": "huggingface/c4",
        "name": "c4",
        "downloads": 12345,
        "tags": ["en", "task_categories:text-generation"],
    }
).encode("utf-8")


class TestHuggingFaceConnector:
    def test_request_urls(self, env):
        records, session, workspace, source = env
        source = records.create_source(
            workspace, connector_type="huggingface", endpoint="datasets/huggingface/c4"
        )
        state = _state(session, source)
        assert HuggingFaceConnector().request_urls(state, source.endpoint) == [HF_URL]

    def test_parse_items(self):
        items = HuggingFaceConnector().parse_items(HF_METADATA, HF_URL)
        assert len(items) == 1
        item = items[0]
        assert item.stable_key == "hf:datasets:huggingface/c4"
        assert item.title == "c4"
        assert item.media_type == "application/json"
        assert item.external_identifier == "datasets/huggingface/c4"
        assert item.url == HF_URL
        # raw_bytes is deterministic sorted-key JSON of the payload
        expected = json.dumps(json.loads(HF_METADATA), sort_keys=True).encode("utf-8")
        assert item.raw_bytes == expected

    def test_parse_items_non_object_json_is_a_parse_error(self):
        with pytest.raises(ValueError, match="not a JSON object"):
            HuggingFaceConnector().parse_items(b"[1, 2, 3]", HF_URL)

    def test_parse_items_non_json_is_a_parse_error(self):
        with pytest.raises(ValueError, match="not a JSON Hugging Face metadata"):
            HuggingFaceConnector().parse_items(b"<html>nope</html>", HF_URL)

    def test_full_collection_run_and_idempotent_rerun(self, env):
        records, session, workspace, source = env
        source = records.create_source(
            workspace, connector_type="huggingface", endpoint="datasets/huggingface/c4"
        )
        fetcher = _fetcher_for({HF_URL: (200, HF_METADATA, {"etag": '"hf-1"'})})
        first = _run(records, session, source, HuggingFaceConnector(), fetcher)
        session.commit()
        assert first.collected == 1 and first.ok
        doc = session.scalar(select(DocumentModel))
        assert doc is not None and doc.stable_key == "hf:datasets:huggingface/c4"

        versions_before = len(list(session.scalars(select(DocumentVersionModel))))
        second = _run(records, session, source, HuggingFaceConnector(), fetcher)
        session.commit()
        assert second.collected == 0 and second.skipped == 1 and second.ok
        versions_after = len(list(session.scalars(select(DocumentVersionModel))))
        assert versions_after == versions_before
