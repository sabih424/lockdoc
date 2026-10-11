from __future__ import annotations

import os
import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest

from lockdoc.cache.store import Store

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True, scope="session")
def isolated_cache(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    """One cache directory for the whole run, set before any fixture builds a Workspace; nothing touches ~/.cache."""
    d = tmp_path_factory.mktemp("cache")
    old = os.environ.get("LOCKDOC_CACHE_DIR")
    os.environ["LOCKDOC_CACHE_DIR"] = str(d)
    yield d
    if old is None:
        os.environ.pop("LOCKDOC_CACHE_DIR", None)
    else:
        os.environ["LOCKDOC_CACHE_DIR"] = old


@pytest.fixture
def store(tmp_path: Path) -> Iterator[Store]:
    s = Store(tmp_path / "test.db")
    yield s
    s.close()


def needs_env(name: str) -> pytest.MarkDecorator:
    """Skip unless tests/fixtures/build.py has created this fixture's environment."""
    d = FIXTURES / name
    ready = (d / ".venv").is_dir() or (d / "node_modules").is_dir()
    return pytest.mark.skipif(not ready, reason=f"run tests/fixtures/build.py to create {name}'s environment")


def needs_node() -> pytest.MarkDecorator:
    sidecar = Path(__file__).parent.parent / "ts-sidecar" / "dist" / "index.js"
    return pytest.mark.skipif(
        shutil.which("node") is None or not sidecar.exists(), reason="needs node and a built ts-sidecar"
    )
