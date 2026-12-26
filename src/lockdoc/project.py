"""Find the project root and which ecosystems it uses."""

from __future__ import annotations

import os
import stat
from pathlib import Path

from pydantic import BaseModel

PY_MARKERS = ("pyproject.toml", "uv.lock", "poetry.lock", "Pipfile.lock", "Pipfile", "setup.py", "setup.cfg")
NODE_MARKERS = ("package.json", "package-lock.json", "pnpm-lock.yaml", "yarn.lock")
ROOT_MARKERS = (*PY_MARKERS, *NODE_MARKERS, ".git")


class Project(BaseModel):
    root: Path
    python: bool
    node: bool


def trusted_parent(d: Path) -> bool:
    """A parent directory other users can write to (/tmp on a shared machine) can't choose the project."""
    if not hasattr(os, "getuid"):
        return True
    try:
        st = d.stat()
    except OSError:
        return False
    return st.st_uid in (os.getuid(), 0) and not st.st_mode & stat.S_IWOTH


def find_root(start: Path) -> Path:
    """Nearest ancestor (inclusive) holding a project marker; `start` itself if none."""
    start = start.resolve()
    for d in (start, *start.parents):
        if d != start and not trusted_parent(d):
            break
        if any((d / m).exists() for m in ROOT_MARKERS) or any(d.glob("requirements*.txt")):
            return d
    return start


def detect(start: Path) -> Project:
    root = find_root(start)
    names = {p.name for p in root.iterdir()} if root.is_dir() else set()
    python = (
        bool(names & set(PY_MARKERS))
        or any(n.startswith("requirements") and n.endswith(".txt") for n in names)
        or (root / ".venv").is_dir()
    )
    node = bool(names & set(NODE_MARKERS)) or (root / "node_modules").is_dir()
    return Project(root=root, python=python, node=node)
