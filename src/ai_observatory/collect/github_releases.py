"""GitHub releases connector (Step 07 task 2; BUILD_SPEC Step 07).

The source ``endpoint`` is ``owner/repo`` (e.g. ``openai/whisper``). The
connector fetches ``https://api.github.com/repos/{owner}/{repo}/releases``
and maps each release to a verbatim-evidence document (the release JSON body).

Pagination: a connector may request several page URLs; ``state.cursor`` holds
the last page number so a re-run does not re-fetch already-seen pages. The
GitHub API is conditional-request friendly (ETag), so unchanged listings do
not create duplicate versions.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime

from ai_observatory.db.models import ConnectorStateModel

from .base import CollectionItem, Connector

API_ROOT = "https://api.github.com"
PER_PAGE = 30


def _parse_repo(endpoint: str) -> tuple[str, str]:
    parts = endpoint.strip().strip("/").split("/")
    if len(parts) != 2 or not parts[0] or not parts[1]:
        raise ValueError(f"endpoint must be 'owner/repo', got {endpoint!r}")
    return parts[0], parts[1]


def _api_url(owner: str, repo: str, page: int) -> str:
    return f"{API_ROOT}/repos/{owner}/{repo}/releases?per_page={PER_PAGE}&page={page}"


def _release_time(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed


class GithubReleasesConnector(Connector):
    """Collect GitHub release notes as verbatim evidence documents."""

    name = "github-releases"

    def _owner_repo(self, endpoint: str) -> tuple[str, str]:
        return _parse_repo(endpoint)

    def request_urls(self, state: ConnectorStateModel, endpoint: str) -> list[str]:
        """Releases page 1 (the listing). Further pages would extend this list.

        The cursor stores the last page fully processed; on a fresh source it
        is ``None`` so only page 1 is fetched. Pagination accounting is updated
        by :meth:`observe`.
        """
        owner, repo = self._owner_repo(endpoint)
        last_page = int(state.cursor) if state.cursor else 1
        return [_api_url(owner, repo, last_page)]

    def observe(
        self,
        state: ConnectorStateModel,
        headers: dict[str, str],
        url: str,
        *,
        item_count: int | None = None,
    ) -> None:
        """Advance the page cursor and record etag/last-modified.

        A page that returned the full ``PER_PAGE`` items has a next page, so
        the cursor advances; a short (or unparsable) page means the listing
        is fully consumed and the cursor resets to page 1 for the next cycle.
        """
        super().observe(state, headers, url, item_count=item_count)
        if item_count is None:
            state.cursor = "1"
        elif item_count >= PER_PAGE:
            state.cursor = str(int(state.cursor or "1") + 1)
        else:
            state.cursor = "1"

    def parse_items(self, body: bytes, url: str) -> list[CollectionItem]:
        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"not a JSON releases listing: {exc}") from exc
        if not isinstance(payload, list):
            raise ValueError("GitHub releases endpoint returned a non-list body")
        items: list[CollectionItem] = []
        for release in payload:
            if not isinstance(release, dict):
                continue
            tag = release.get("tag_name")
            if not tag:
                continue
            items.append(
                CollectionItem(
                    stable_key=f"release:{tag}",
                    raw_bytes=json.dumps(release, sort_keys=True, indent=2).encode("utf-8"),
                    title=release.get("name") or str(tag),
                    media_type="application/json",
                    url=release.get("html_url"),
                    external_identifier=str(tag),
                    published_at=_release_time(release.get("published_at")),
                    modified_at=_release_time(release.get("created_at")),
                )
            )
        return items
