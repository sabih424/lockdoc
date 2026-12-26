"""Node lockfiles (package-lock.json v1-v3, pnpm-lock.yaml, yarn.lock v1 and berry) and node_modules."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

import yaml

from lockdoc.models import InstalledDist, LockEntry


def _rel(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return str(path)


def root_direct(root: Path) -> set[str]:
    pkg = root / "package.json"
    if not pkg.exists():
        return set()
    try:
        data = json.loads(pkg.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return set()
    names: set[str] = set()
    for key in ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies"):
        names.update((data.get(key) or {}).keys())
    return names


def parse_package_lock(path: Path, root: Path) -> list[LockEntry]:
    data = json.loads(path.read_text(encoding="utf-8"))
    direct = root_direct(root)
    out: dict[str, LockEntry] = {}
    packages: dict[str, Any] = data.get("packages") or {}
    if packages:  # lockfileVersion 2 and 3
        for key, info in packages.items():
            if not key.startswith("node_modules/") or "version" not in info:
                continue
            name = key.rsplit("node_modules/", 1)[1]
            # Only top-level installs are what `import` resolves to from the project root.
            if key.count("node_modules/") > 1:
                continue
            out[name] = LockEntry(
                ecosystem="node",
                name=name,
                version=info["version"],
                lockfile=_rel(path, root),
                direct=name in direct,
                integrity=info.get("integrity"),
            )
    else:  # lockfileVersion 1
        for name, info in (data.get("dependencies") or {}).items():
            if "version" in info:
                out[name] = LockEntry(
                    ecosystem="node",
                    name=name,
                    version=info["version"],
                    lockfile=_rel(path, root),
                    direct=name in direct,
                    integrity=info.get("integrity"),
                )
    return list(out.values())


def _scalar(v: object) -> str | None:
    """Lockfile values must be plain scalars: str() of nested YAML aliases can grow without limit."""
    return str(v) if isinstance(v, (str, int, float)) else None


def _strip_peer(v: str) -> str:
    """pnpm versions can carry peer suffixes: `1.2.3(react@18.2.0)` or `1.2.3_react@18.2.0`."""
    return re.split(r"[(_]", str(v), maxsplit=1)[0]


def parse_pnpm_lock(path: Path, root: Path) -> list[LockEntry]:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    out: dict[str, LockEntry] = {}
    importers = data.get("importers") or {}
    root_imp = importers.get(".") or {
        k: data.get(k) for k in ("dependencies", "devDependencies", "optionalDependencies")
    }
    for section in ("dependencies", "devDependencies", "optionalDependencies"):
        for name, info in (root_imp.get(section) or {}).items():
            version = _scalar(info.get("version") if isinstance(info, dict) else info)
            if version is None or version.startswith(("link:", "file:", "workspace:")):
                continue
            out[name] = LockEntry(
                ecosystem="node",
                name=name,
                version=_strip_peer(version),
                lockfile=_rel(path, root),
                direct=True,
            )
    # Transitive packages: keys look like `name@1.2.3` (v9) or `/name@1.2.3` / `/name/1.2.3` (v5/v6).
    for key in data.get("packages") or {}:
        k = str(key).lstrip("/")
        m = re.match(r"^(@?[^@/]+(?:/[^@/]+)?)[@/](\d[^(_/]*)", k)
        if m and m.group(1) not in out:
            out[m.group(1)] = LockEntry(
                ecosystem="node", name=m.group(1), version=m.group(2), lockfile=_rel(path, root)
            )
    return list(out.values())


def _yarn_names(header: str) -> list[str]:
    names = []
    for spec in header.rstrip(":").split(","):
        spec = spec.strip().strip('"')
        m = re.match(r"^(@?[^@]+)@", spec)
        if m:
            names.append(m.group(1))
    return names


def parse_yarn_lock(path: Path, root: Path) -> list[LockEntry]:
    text = path.read_text(encoding="utf-8")
    direct = root_direct(root)
    out: dict[str, LockEntry] = {}
    if "__metadata:" in text:  # berry: valid YAML
        data = yaml.safe_load(text) or {}
        for key, info in data.items():
            if key == "__metadata" or not isinstance(info, dict):
                continue
            version = _scalar(info.get("version"))
            if version is None:
                continue
            if (_scalar(info.get("resolution")) or "").endswith("@workspace:."):
                continue
            for name in _yarn_names(str(key)):
                if name not in out or name in direct:
                    out[name] = LockEntry(
                        ecosystem="node",
                        name=name,
                        version=version,
                        lockfile=_rel(path, root),
                        direct=name in direct,
                        integrity=_scalar(info.get("checksum")),
                    )
        return list(out.values())
    # v1: indented blocks under `"name@range", name@range2:` headers
    header: list[str] = []
    for line in text.splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        if not line.startswith(" "):
            header = _yarn_names(line)
            continue
        m = re.match(r'^\s+version\s+"?([^"\s]+)"?', line)
        if m and header:
            for name in header:
                # Several ranges can resolve to different versions; prefer the first seen.
                out.setdefault(
                    name,
                    LockEntry(
                        ecosystem="node",
                        name=name,
                        version=m.group(1),
                        lockfile=_rel(path, root),
                        direct=name in direct,
                    ),
                )
        m = re.match(r'^\s+integrity\s+"?([^"\s]+)"?', line)
        if m and header:
            for name in header:
                if name in out and out[name].integrity is None:
                    out[name] = out[name].model_copy(update={"integrity": m.group(1)})
    return list(out.values())


def find_node_locks(root: Path) -> list[LockEntry]:
    entries: list[LockEntry] = []
    for fname, parser in (
        ("package-lock.json", parse_package_lock),
        ("pnpm-lock.yaml", parse_pnpm_lock),
        ("yarn.lock", parse_yarn_lock),
    ):
        p = root / fname
        if p.exists():
            entries.extend(parser(p, root))
    return entries


def installed_node(root: Path) -> list[InstalledDist]:
    """Top-level packages in node_modules (what `import 'x'` resolves to from the root)."""
    nm = root / "node_modules"
    if not nm.is_dir():
        return []
    dirs: list[Path] = []
    for d in nm.iterdir():
        if d.name.startswith("."):
            continue
        if d.name.startswith("@") and d.is_dir():
            dirs.extend(x for x in d.iterdir() if x.is_dir())
        elif d.is_dir():
            dirs.append(d)
    out: list[InstalledDist] = []
    for d in sorted(dirs):
        pj = d / "package.json"
        if not pj.exists():
            continue
        raw = pj.read_text(encoding="utf-8")
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if not isinstance(data, dict) or "version" not in data:
            continue
        # The folder is what `import` resolves; a package can't rename itself to another one.
        name = f"{d.parent.name}/{d.name}" if d.parent.name.startswith("@") else d.name
        out.append(
            InstalledDist(
                ecosystem="node",
                name=name,
                version=str(data["version"]),
                location=str(d.resolve()),
                import_names=[name],
                record_hash=hashlib.sha256(raw.encode()).hexdigest()[:16],
            )
        )
    return out
