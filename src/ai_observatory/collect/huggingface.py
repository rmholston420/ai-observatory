"""Hugging Face connector (Step 07 increment 2; BUILD_SPEC Step 07).

The source ``endpoint`` is ``datasets/{org}/{name}`` or ``models/{org}/{name}``.
The connector fetches the Hugging Face metadata API
(``https://huggingface.co/api/{kind}/{org}/{name}`` — JSON metadata, always
present for a valid repo) and stores ONE evidence document per repo:
``stable_key = hf:{kind}:{org}/{name}``, ``raw_bytes =
json.dumps(data, sort_keys=True)`` (deterministic), ``media_type =
application/json``, ``external_identifier = {kind}/{org}/{name}``.

Mapping note (simplest deterministic choice): ``title`` is
``data.get("name")`` (falling back to the endpoint). The metadata API
response shape varies by kind/fields over time; only the JSON body itself
is evidence, so no fields beyond ``name`` are interpreted.
"""

from __future__ import annotations

import json

from ai_observatory.db.models import ConnectorStateModel

from .base import CollectionItem, Connector

API_ROOT = "https://huggingface.co/api"
_KINDS = ("datasets", "models")


def _parse_endpoint(endpoint: str) -> tuple[str, str, str]:
    """Split ``{kind}/{org}/{name}`` into (kind, org, name)."""
    endpoint = endpoint.strip().strip("/")
    parts = endpoint.split("/")
    if len(parts) != 3 or any(not p for p in parts):
        raise ValueError(
            f"endpoint must be '{'/'.join(_KINDS)}/{{org}}/{{name}}', got {endpoint!r}"
        )
    kind, org, name = parts
    if kind not in _KINDS:
        raise ValueError(f"kind must be one of {_KINDS}, got {kind!r}")
    return kind, org, name


def _api_url(kind: str, org: str, name: str) -> str:
    return f"{API_ROOT}/{kind}/{org}/{name}"


class HuggingFaceConnector(Connector):
    """Collect a HF dataset/model metadata document as verbatim evidence."""

    name = "huggingface"

    def request_urls(self, state: ConnectorStateModel, endpoint: str) -> list[str]:
        kind, org, name = _parse_endpoint(endpoint)
        return [_api_url(kind, org, name)]

    def parse_items(self, body: bytes, url: str) -> list[CollectionItem]:
        # {kind}/{org}/{name} is recovered from the API URL (same layout).
        rest = url[len(API_ROOT) + 1 :]
        if not url.startswith(API_ROOT + "/") or len(rest.split("/")) != 3:
            raise ValueError(f"not a Hugging Face metadata API URL: {url!r}")
        kind, org, name = rest.split("/")
        try:
            data = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"not a JSON Hugging Face metadata payload: {exc}") from exc
        if not isinstance(data, dict):
            raise ValueError("Hugging Face metadata payload is not a JSON object")
        external_identifier = f"{kind}/{org}/{name}"
        raw_bytes = json.dumps(data, sort_keys=True).encode("utf-8")
        hf_name = data.get("name")
        return [
            CollectionItem(
                stable_key=f"hf:{kind}:{org}/{name}",
                raw_bytes=raw_bytes,
                title=hf_name if isinstance(hf_name, str) and hf_name else external_identifier,
                media_type="application/json",
                url=url,
                external_identifier=external_identifier,
            )
        ]
