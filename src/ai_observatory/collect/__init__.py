"""Scheduled collection: connector framework + built-in connectors (Step 07)."""

from .base import CollectionItem, CollectionResult, Connector, run_collection
from .feeds import RssAtomConnector
from .github_releases import GithubReleasesConnector

__all__ = [
    "CollectionItem",
    "CollectionResult",
    "Connector",
    "GithubReleasesConnector",
    "RssAtomConnector",
    "run_collection",
]
