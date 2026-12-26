"""Python lockfiles: uv.lock, poetry.lock, Pipfile.lock and pinned requirements*.txt."""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path
from typing import Any

from lockdoc.models import LockEntry, normalize_name


def _rel(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return str(path)


def _req_name(spec: str) -> str | None:
    m = re.match(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)", spec)
    return normalize_name(m.group(1)) if m else None


def _pyproject_direct(root: Path) -> set[str]:
    """Direct dependency names declared in pyproject.toml (PEP 621, dependency groups, poetry)."""
    path = root / "pyproject.toml"
    if not path.exists():
        return set()
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError:
        return set()
    names: set[str] = set()
    project = data.get("project", {})
    specs: list[Any] = list(project.get("dependencies", []))
    for group in project.get("optional-dependencies", {}).values():
        specs.extend(group)
    for group in data.get("dependency-groups", {}).values():
        specs.extend(s for s in group if isinstance(s, str))
    for s in specs:
        if isinstance(s, str) and (n := _req_name(s)):
            names.add(n)
    poetry = data.get("tool", {}).get("poetry", {})
    for table in [poetry.get("dependencies", {}), poetry.get("dev-dependencies", {})] + [
        g.get("dependencies", {}) for g in poetry.get("group", {}).values()
    ]:
        names.update(normalize_name(k) for k in table if k.lower() != "python")
    return names


def parse_uv_lock(path: Path, root: Path) -> list[LockEntry]:
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    packages: list[dict[str, Any]] = data.get("package", [])
    direct: set[str] = set()
    # The project itself is the entry whose source is editable/virtual at ".".
    for p in packages:
        src = p.get("source", {})
        if src.get("editable") == "." or src.get("virtual") == ".":
            for dep in p.get("dependencies", []):
                direct.add(normalize_name(dep["name"]))
            for deps in p.get("dev-dependencies", {}).values():
                direct.update(normalize_name(d["name"]) for d in deps)
            for deps in p.get("optional-dependencies", {}).values():
                direct.update(normalize_name(d["name"]) for d in deps)
    direct |= _pyproject_direct(root)
    out: list[LockEntry] = []
    for p in packages:
        src = p.get("source", {})
        if src.get("editable") == "." or src.get("virtual") == "." or "version" not in p:
            continue
        name = normalize_name(p["name"])
        out.append(
            LockEntry(
                ecosystem="python",
                name=name,
                version=str(p["version"]),
                lockfile=_rel(path, root),
                direct=name in direct,
            )
        )
    return out


def parse_poetry_lock(path: Path, root: Path) -> list[LockEntry]:
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    direct = _pyproject_direct(root)
    out: list[LockEntry] = []
    for p in data.get("package", []):
        name = normalize_name(p["name"])
        out.append(
            LockEntry(
                ecosystem="python",
                name=name,
                version=str(p["version"]),
                lockfile=_rel(path, root),
                direct=name in direct,
            )
        )
    return out


def parse_pipfile_lock(path: Path, root: Path) -> list[LockEntry]:
    data = json.loads(path.read_text(encoding="utf-8"))
    direct: set[str] = set()
    pipfile = root / "Pipfile"
    if pipfile.exists():
        try:
            pf = tomllib.loads(pipfile.read_text(encoding="utf-8"))
            for section in ("packages", "dev-packages"):
                direct.update(normalize_name(k) for k in pf.get(section, {}))
        except tomllib.TOMLDecodeError:
            pass
    out: list[LockEntry] = []
    for section in ("default", "develop"):
        for raw_name, info in data.get(section, {}).items():
            version = str(info.get("version", "")).lstrip("=")
            if not version:
                continue
            name = normalize_name(raw_name)
            out.append(
                LockEntry(
                    ecosystem="python",
                    name=name,
                    version=version,
                    lockfile=_rel(path, root),
                    direct=name in direct or not direct,
                )
            )
    return out


MAX_REQ_BYTES = 5 * 1024 * 1024
REQ_PIN = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[^\]]*\])?\s*===?\s*([^\s;#\\]+)")


def parse_requirements(path: Path, root: Path, _seen: set[Path] | None = None) -> list[LockEntry]:
    """Exact pins only (`name==1.2.3`); ranges say nothing about what is installed. Follows -r includes."""
    seen = _seen or set()
    if path in seen or not path.is_file() or path.stat().st_size > MAX_REQ_BYTES:
        return []
    seen.add(path)
    out: list[LockEntry] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split(" #", 1)[0].strip()
        if not line or line.startswith("#"):
            continue
        inc = re.match(r"^(?:-r|--requirement)\s+(\S+)", line)
        if inc:
            target = (path.parent / inc.group(1)).resolve()
            # Only files of this project: `-r /dev/zero` or `-r ../../other` is not followed.
            if target.is_relative_to(root.resolve()):
                out.extend(parse_requirements(target, root, seen))
            continue
        m = REQ_PIN.match(line)
        if m:
            out.append(
                LockEntry(
                    ecosystem="python",
                    name=normalize_name(m.group(1)),
                    version=m.group(2),
                    lockfile=_rel(path, root),
                    direct=True,
                )
            )
    return out


def find_python_locks(root: Path) -> list[LockEntry]:
    """Entries from every Python lockfile at the root. The first file listed for a package wins."""
    entries: list[LockEntry] = []
    parsers = [
        ("uv.lock", parse_uv_lock),
        ("poetry.lock", parse_poetry_lock),
        ("Pipfile.lock", parse_pipfile_lock),
    ]
    for fname, parser in parsers:
        p = root / fname
        if p.exists():
            entries.extend(parser(p, root))
    for req in sorted(root.glob("requirements*.txt")):
        entries.extend(parse_requirements(req, root))
    return entries
