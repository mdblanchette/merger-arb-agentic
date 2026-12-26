"""Fixtures: setup that pytest hands to any test naming it as an argument."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from mergerarb.demo_deal import load_deal
from mergerarb.store import SnapshotStore


@pytest.fixture
def demo_store() -> Iterator[SnapshotStore]:
    """An in-memory store holding the made-up deal."""
    with SnapshotStore() as store:
        load_deal(store)
        yield store
