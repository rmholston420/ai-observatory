"""Scheduled collection: connector framework + built-in connectors (Step 07)."""

from .arxiv_metadata import ArxivMetadataConnector
from .base import CollectionItem, CollectionResult, Connector, run_collection
from .feeds import RssAtomConnector
from .github_releases import GithubReleasesConnector
from .huggingface import HuggingFaceConnector
from .watched_repo_files import WatchedRepoFilesConnector
from .web_page import WebPageConnector

__all__ = [
    "ArxivMetadataConnector",
    "CollectionItem",
    "CollectionResult",
    "Connector",
    "GithubReleasesConnector",
    "HuggingFaceConnector",
    "RssAtomConnector",
    "WebPageConnector",
    "WatchedRepoFilesConnector",
    "run_collection",
]
