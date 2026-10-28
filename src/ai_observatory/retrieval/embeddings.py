"""Embedding providers (spec §17, B-01).

The spine's B-01 embedding lane is the local llama.cpp server at
172.17.0.1:8091 (``qwen3-embedding-0.6b``, 1024-dim, OpenAI-compatible
``/v1/embeddings``). This module defines the provider contract the
retrieval service consumes:

- ``EmbeddingProvider`` — the protocol: ``dimension`` plus ``embed_query`` /
  ``embed_document``. Query and document sides may apply different
  instructions (asymmetry), so they are separate methods.
- ``LlamaCppEmbeddingProvider`` — the real implementation over httpx.
  No API key required for local serving; ``base_url`` points at :8091.
- ``StubEmbeddingProvider`` — deterministic in-process vectors for the
  offline (non-``db``) test suite; dimension must match the profile.

Providers never touch the DB; the retrieval service wires the active
profile (inc 1 of this step) to the provider and enforces §17.5 —
a returned vector whose length differs from the profile dimension is
rejected, never truncated.
"""

from __future__ import annotations

import hashlib
import math
from typing import Protocol, runtime_checkable

import httpx


class EmbeddingError(RuntimeError):
    """Raised when the embedder is unreachable or returns bad vectors."""


@runtime_checkable
class EmbeddingProvider(Protocol):
    dimension: int

    def embed_query(self, text: str) -> list[float]:
        """Embed a query-side string (query instruction applied)."""
        ...

    def embed_document(self, text: str) -> list[float]:
        """Embed a document-side string (document instruction applied)."""
        ...


class LlamaCppEmbeddingProvider:
    """OpenAI-compatible embeddings over the local llama.cpp server (B-01)."""

    def __init__(
        self,
        *,
        base_url: str = "http://172.17.0.1:8091",
        model: str = "qwen3-embedding-0.6b",
        dimension: int = 1024,
        query_instruction: str | None = None,
        document_instruction: str | None = None,
        normalization: str = "l2",
        timeout_s: float = 30.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.dimension = dimension
        self.query_instruction = query_instruction
        self.document_instruction = document_instruction
        self.normalization = normalization
        self._timeout_s = timeout_s

    def _embed(self, text: str, instruction: str | None) -> list[float]:
        payload = instruction.strip() + "\n" + text if instruction and instruction.strip() else text
        try:
            resp = httpx.post(
                f"{self.base_url}/v1/embeddings",
                json={"input": [payload], "model": self.model},
                timeout=self._timeout_s,
            )
        except httpx.HTTPError as exc:
            raise EmbeddingError(f"embedder unreachable at {self.base_url}: {exc}") from exc
        if resp.status_code != 200:
            raise EmbeddingError(
                f"embedder HTTP {resp.status_code} at {self.base_url}: {resp.text[:200]}"
            )
        data = resp.json()
        try:
            vector = [float(x) for x in data["data"][0]["embedding"]]
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise EmbeddingError(f"malformed embedding response: {exc}") from exc
        # §17.4: the profile pins the normalization; apply it here so stored
        # vectors match the profile regardless of the raw server output.
        if self.normalization == "l2":
            vector = l2_normalize(vector)
        return vector

    def embed_query(self, text: str) -> list[float]:
        return self._embed(text, self.query_instruction)

    def embed_document(self, text: str) -> list[float]:
        return self._embed(text, self.document_instruction)


class StubEmbeddingProvider:
    """Deterministic in-process provider for offline tests.

    Vectors are derived from the sha256 of the text (stable across runs)
    and L2-normalized, so equality / order tests are reproducible without
    touching :8091.
    """

    def __init__(self, dimension: int = 1024) -> None:
        self.dimension = dimension

    def _vector(self, text: str, salt: str) -> list[float]:
        digest = hashlib.sha256(f"{salt}:{text}".encode()).digest()
        # Expand the 32-byte digest into `dimension` floats deterministically.
        values: list[float] = []
        block = digest
        i = 0
        while len(values) < self.dimension:
            values.extend((b / 255.0) * 2.0 - 1.0 for b in block)
            block = hashlib.sha256(block).digest()
            i += 1
        del i
        norm = math.sqrt(sum(v * v for v in values)) or 1.0
        return [v / norm for v in values[: self.dimension]]

    def embed_query(self, text: str) -> list[float]:
        return self._vector(text, "query")

    def embed_document(self, text: str) -> list[float]:
        return self._vector(text, "document")


def l2_normalize(vector: list[float]) -> list[float]:
    norm = math.sqrt(sum(v * v for v in vector))
    if norm == 0.0:
        return vector
    return [v / norm for v in vector]


def cosine_similarity(a: list[float], b: list[float]) -> float:
    """Pure-python cosine (used offline; Postgres computes it natively)."""
    if len(a) != len(b):
        raise EmbeddingError(
            f"dimension mismatch: {len(a)} vs {len(b)} — §17.5, refusing to compare"
        )
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)
