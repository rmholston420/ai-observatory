"""Watched repo files connector (Step 07 increment 2; BUILD_SPEC Step 07).

The source ``endpoint`` is ``owner/repo:path1,path2,...`` (e.g.
``openai/whisper:README.md,whisper/__init__.py``). Each file is fetched
individually from the GitHub contents API
(``https://api.github.com/repos/{owner}/{repo}/contents/{path}?ref=main``)
and its content is stored VERBATIM as one evidence document with
``stable_key = repo-file:{owner}/{repo}:{path}``.

Payload mapping note (simplest deterministic choice): the contents API is
used in its default JSON form (``content`` + base64 ``encoding`` fields)
rather than with ``Accept: application/vnd.github.raw+1``, because the
collection framework only forwards per-request headers for the first URL
of a multi-URL fetch. The decoded base64 content is byte-identical to the
raw body either way. A 404/422 body (file missing) is a parse error, which
``run_collection`` turns into a visible error with ``partial`` coverage.
"""

from __future__ import annotations

import base64
import binascii
import json
import mimetypes

from ai_observatory.db.models import ConnectorStateModel

from .base import CollectionItem, Connector

API_ROOT = "https://api.github.com"
REF = "main"
_CONTENTS_MARKER = "/contents/"


def _parse_endpoint(endpoint: str) -> tuple[str, str, list[str]]:
    """Split ``owner/repo:path1,path2,...`` into (owner, repo, [paths])."""
    endpoint = endpoint.strip()
    if not endpoint or ":" not in endpoint:
        raise ValueError(f"endpoint must be 'owner/repo:path1,path2,...', got {endpoint!r}")
    repo_part, _, paths_part = endpoint.partition(":")
    parts = repo_part.strip().strip("/").split("/")
    if len(parts) != 2 or not parts[0] or not parts[1]:
        raise ValueError(f"endpoint repo must be 'owner/repo', got {repo_part!r}")
    paths = [p.strip() for p in paths_part.split(",") if p.strip()]
    if not paths:
        raise ValueError(f"endpoint must list at least one file path: {endpoint!r}")
    return parts[0], parts[1], paths


def _contents_url(owner: str, repo: str, path: str) -> str:
    return f"{API_ROOT}/repos/{owner}/{repo}{_CONTENTS_MARKER}{path}?ref={REF}"


def _content_media_type(path: str) -> str:
    guessed = mimetypes.guess_type(path)[0]
    return guessed or "text/plain"


def _file_item(owner: str, repo: str, path: str, payload: object) -> CollectionItem:
    if not isinstance(payload, dict) or not isinstance(payload.get("content"), str):
        raise ValueError(f"GitHub contents API returned no base64 content for {path!r}")
    try:
        raw_bytes = base64.b64decode(payload["content"].encode("ascii"), validate=True)
    except (binascii.Error, UnicodeEncodeError) as exc:
        raise ValueError(f"undecodable base64 content for {path!r}: {exc}") from exc
    download_url = payload.get("download_url")
    return CollectionItem(
        stable_key=f"repo-file:{owner}/{repo}:{path}",
        raw_bytes=raw_bytes,
        title=path,
        media_type=_content_media_type(path),
        url=download_url if isinstance(download_url, str) else None,
        external_identifier=f"{owner}/{repo}@{REF}:{path}",
    )


def _url_parts(url: str) -> tuple[str, str, str]:
    """Extract (owner, repo, path) from a contents API URL."""
    prefix = f"{API_ROOT}/repos/"
    if not url.startswith(prefix) or _CONTENTS_MARKER not in url:
        raise ValueError(f"not a watched-repo-files contents URL: {url!r}")
    owner_repo, _, rest = url[len(prefix) :].partition(_CONTENTS_MARKER)
    owner, _, repo = owner_repo.partition("/")
    path = rest.split(f"?ref={REF}", 1)[0]
    if not owner or not repo or not path:
        raise ValueError(f"malformed watched-repo-files contents URL: {url!r}")
    return owner, repo, path


class WatchedRepoFilesConnector(Connector):
    """Collect specific files from a watched repo as verbatim evidence."""

    name = "watched-repo-files"

    def request_urls(self, state: ConnectorStateModel, endpoint: str) -> list[str]:
        owner, repo, paths = _parse_endpoint(endpoint)
        return [_contents_url(owner, repo, path) for path in paths]

    def parse_items(self, body: bytes, url: str) -> list[CollectionItem]:
        # Each URL is one file; the repo+path is recovered from the URL.
        owner, repo, path = _url_parts(url)
        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"not a JSON contents payload for {path!r}: {exc}") from exc
        return [_file_item(owner, repo, path, payload)]
