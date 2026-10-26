"""Shared test fixtures: a clean AIO_* environment per test.

Unit tests must never depend on ambient environment (and never touch the
network or a real DB). Any test that needs a specific variable uses
``monkeypatch.setenv`` and gets automatic restoration.
"""

from __future__ import annotations

import os

import pytest

AIO_ENV_PREFIX = "AIO_"


@pytest.fixture(autouse=True)
def clean_aio_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in list(os.environ):
        if key.startswith(AIO_ENV_PREFIX):
            monkeypatch.delenv(key, raising=False)
