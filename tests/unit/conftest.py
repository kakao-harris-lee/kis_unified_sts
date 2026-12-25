"""Global fixtures for the unit test suite."""

from __future__ import annotations

import logging
from collections.abc import Iterator

import pytest


@pytest.fixture
def restore_root_log_level() -> Iterator[logging.Logger]:
    """Yield the root logger and restore its level afterwards."""
    root = logging.getLogger()
    before = root.level
    try:
        yield root
    finally:
        root.setLevel(before)
