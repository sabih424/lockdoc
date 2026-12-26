"""One project's view of its dependencies. Shared by the CLI and the MCP server."""

from __future__ import annotations

import time
from collections.abc import Callable
from functools import cached_property
from pathlib import Path
from typing import ClassVar

from pydantic import BaseModel

from lockdoc import render
from lockdoc.cache.store import Store, deprecated_of
from lockdoc.extract import python_runtime, ts_bridge
from lockdoc.extract.deprecations import clean
from lockdoc.extract.python_griffe import extract_python
from lockdoc.models import PackageRef, PackageSurface, Symbol, normalize_name
from lockdoc.project import Project, detect, trusted_parent
from lockdoc.resolve import node_locks, python_env, python_locks
from lockdoc.resolve.versions import merge
from lockdoc.tokens import DEFAULT_BUDGET


class IndexRow(BaseModel):
    ecosystem: str
    name: str
    version: str
    extraction: str
    symbols: int
    seconds: float
    cached: bool


class LookupError_(Exception):
    pass


class Workspace:
    def __init__(
        self,
        start: Path,
        *,
        python: str | None = None,
        allow_import: bool = False,
        allow_fetch: bool = False,
        store: Store | None = None,
        budget: int = DEFAULT_BUDGET,
    ) -> None:
        self.project: Project = detect(start)
        self.python_flag = python
        self.allow_import = allow_import
        self.allow_fetch = allow_fetch
        self.store = store or Store()
        self.budget = budget
        self.notes: list[str] = []
        self._surfaces: dict[tuple[str, str], PackageSurface] = {}

    # ------------------------------------------------------------ resolution

    @cached_property
    def py_probe(self) -> python_env.ProbeResult | None:
        if not self.project.python and not self.python_flag:
            return None
        try:
            interp = python_env.find_interpreter(self.project.root, self.python_flag)
            if interp.warning:
                self.notes.append(interp.warning)
            return python_env.probe(interp, self.project.root)
        except python_env.EnvError as exc:
            self.notes.append(f"python: {exc}")
            return None

    @cached_property
    def refs(self) -> list[PackageRef]:
        installed = []
        locked = []
        if self.py_probe is not None:
            installed += self.py_probe.dists
        if self.project.python:
            locked += python_locks.find_python_locks(self.project.root)
        if self.project.node:
            # Workspaces hoist node_modules and keep one lockfile at the monorepo root.
            installs = self._node_dir(lambda d: (d / "node_modules").is_dir())
            locks = self._node_dir(
                lambda d: any((d / f).exists() for f in ("package-lock.json", "pnpm-lock.yaml", "yarn.lock"))
            )
            installed += node_locks.installed_node(installs) + (
                node_locks.installed_node(self.project.root) if installs != self.project.root else []
            )
            locked += node_locks.find_node_locks(locks)
        refs = merge(installed, locked)
        own = node_locks.root_direct(self.project.root)
        return [
            r.model_copy(update={"direct": True}) if r.ecosystem == "node" and r.name in own else r
            for r in refs
        ]

    def _node_dir(self, test: Callable[[Path], bool]) -> Path:
        for d in (self.project.root, *self.project.root.parents):
            if d != self.project.root and not trusted_parent(d):
                break
            if test(d):
                return d
            if (d / ".git").exists():
                break
        return self.project.root

    def ref(self, name: str, ecosystem: str | None = None) -> PackageRef | None:
        """By distribution name, npm name, or Python import name."""
        norm = normalize_name(name)
        for r in self.refs:
            if ecosystem and r.ecosystem != ecosystem:
                continue
            if r.ecosystem == "python" and (r.name == norm or name in r.import_names):
                return r
            if r.ecosystem == "node" and r.name == name:
                return r
        return None

    def ref_for_symbol(self, path: str) -> tuple[PackageRef | None, str]:
        """`pkg:export` (node, incl. `next/server:NextResponse`) or a dotted Python path."""
        if ":" in path:
            spec = path.split(":", 1)[0]
            parts = spec.split("/")
            name = "/".join(parts[:2]) if spec.startswith("@") else parts[0]
            return self.ref(name, "node"), path
        # Longest dotted prefix that is an import name: namespace packages import as `google.protobuf`.
        parts = path.split(".")
        for i in range(len(parts), 0, -1):
            ref = self.ref(".".join(parts[:i]), "python")
            if ref is not None:
                return ref, path
        return self.ref(parts[0]), path

    # ------------------------------------------------------------ extraction

    def surface(self, ref: PackageRef) -> PackageSurface:
        key = (ref.ecosystem, ref.name)
        if key in self._surfaces:
            return self._surfaces[key]
        if ref.installed_version is None:
            raise LookupError_(
                f"{ref.name} is in {ref.lockfile} ({ref.lockfile_version}) but not installed; install dependencies first"
            )
        version = ref.installed_version
        cached = self.store.get(ref.ecosystem, ref.name, version, ref.content_hash)
        if cached is not None:
            self._surfaces[key] = cached
            return cached
        if ref.ecosystem == "python":
            paths = python_env.site_paths(self.py_probe) if self.py_probe else []
            surface = extract_python(ref, paths)
            if surface.extraction != "full" and self.allow_import and self.py_probe is not None:
                surface = python_runtime.merge_runtime(
                    surface, ref, self.py_probe.interpreter.path, self.project.root
                )
        else:
            surface = ts_bridge.extract_node(ref)
        self.store.put(surface)
        self._surfaces[key] = surface
        return surface

    # ------------------------------------------------------------ tools

    def resolve_version(self, package: str) -> str:
        r = self.ref(package)
        if r is None:
            return f"{package}: not found in lockfiles or the environment{self._known_hint(package)}"
        lines = [render.header(r), f"ecosystem: {r.ecosystem}"]
        lines.append(f"installed: {clean(r.installed_version or 'no', 80)}")
        lines.append(
            f"lockfile: {clean(r.lockfile_version or 'not locked', 80)}{f' ({r.lockfile})' if r.lockfile else ''}"
        )
        if r.mismatch:
            lines.append("MISMATCH: the installed version is what runs; the lockfile differs")
        if r.ecosystem == "python" and r.import_names:
            lines.append(f"import as: {', '.join(r.import_names)}")
        return "\n".join(lines)

    def _known_hint(self, name: str) -> str:
        import difflib

        names = [r.name for r in self.refs]
        close = difflib.get_close_matches(normalize_name(name), names, n=3, cutoff=0.6)
        return f"; did you mean {', '.join(close)}?" if close else ""

    def lookup(self, path: str, budget: int | None = None) -> str:
        budget = budget or self.budget
        ref, query = self.ref_for_symbol(path.strip())
        if ref is None:
            top = path.split(":")[0].split(".")[0]
            return f"{top}: package not found in this project{self._known_hint(top)}"
        fast = self._lookup_cached(ref, query, budget)
        if fast is not None:
            return fast
        surface = self.surface(ref)
        sym = self.find(surface, query)
        if sym is None:
            return render.not_found(ref, surface, query, render.suggestions(query, surface.symbols), budget)
        return render.lookup(ref, surface, sym, self.children(surface, sym), budget)

    def _lookup_cached(self, ref: PackageRef, query: str, budget: int) -> str | None:
        """Hit path straight from SQLite: one indexed row plus its members, no full load.
        Misses return None so the caller loads the surface and computes suggestions."""
        if (ref.ecosystem, ref.name) in self._surfaces or ref.installed_version is None:
            return None
        hit = self.store.meta(ref.ecosystem, ref.name, ref.installed_version, ref.content_hash)
        if hit is None:
            return None
        pid, header_surface = hit
        sym = self.store.symbol(pid, query)
        if sym is None:
            head, tail = query, ""
            while sym is None and "." in head:
                public = self.store.public_path(pid, head)
                if public is not None:
                    sym = self.store.symbol(pid, public + tail)
                    break
                head, _, last = head.rpartition(".")
                tail = f".{last}{tail}"
        if sym is None:
            return None
        children: list[Symbol] = []
        if sym.kind in ("class", "module", "interface", "namespace", "enum"):
            children = self.store.children(pid, sym.path)
            if not children and sym.canonical:
                children = self.store.children(pid, sym.canonical)
        return render.lookup(ref, header_surface, sym, children, budget)

    _index_cache: ClassVar[dict[int, tuple[dict[str, Symbol], dict[str, str]]]] = {}

    @classmethod
    def _index(cls, surface: PackageSurface) -> tuple[dict[str, Symbol], dict[str, str]]:
        key = id(surface)
        hit = cls._index_cache.get(key)
        if hit is None or (surface.symbols and hit[0].get(surface.symbols[0].path) is not surface.symbols[0]):
            by_path = {s.path: s for s in surface.symbols}
            canon: dict[str, str] = {}
            for s in surface.symbols:
                if s.canonical and s.canonical not in canon:
                    canon[s.canonical] = s.path
            hit = (by_path, canon)
            cls._index_cache[key] = hit
        return hit

    @classmethod
    def find(
        cls, surface: PackageSurface, path: str, _depth: int = 0, _seen: set[str] | None = None
    ) -> Symbol | None:
        by_path, canon = cls._index(surface)
        if path in by_path:
            return by_path[path]
        # Canonical paths (pydantic.main.BaseModel) map onto the public ones (pydantic.BaseModel).
        head, tail = path, ""
        while "." in head:
            if head in canon and canon[head] + tail in by_path:
                return by_path[canon[head] + tail]
            head, _, last = head.rpartition(".")
            tail = f".{last}{tail}"
        # Inherited members: classes store their own members plus their bases' canonical paths.
        parent, _, leaf = path.rpartition(".")
        seen = _seen if _seen is not None else set()
        if not parent or _depth > 8 or path in seen:
            return None
        seen.add(path)  # each base is tried once, however many classes share it
        owner = cls.find(surface, parent, _depth + 1, seen)
        if owner is None or owner.kind != "class":
            return None
        for base in owner.bases:
            base_path = canon.get(base, base)
            hit = cls.find(surface, f"{base_path}.{leaf}", _depth + 1, seen)
            if hit is not None:
                return hit
        return None

    @staticmethod
    def children(surface: PackageSurface, sym: Symbol) -> list[Symbol]:
        if sym.kind not in ("class", "module", "interface", "namespace", "enum"):
            return []
        out: list[Symbol] = []
        # Re-exports carry `canonical`: their members live under the first path they were seen at.
        for base in (sym.path, sym.canonical):
            if base and not out:
                prefix = base + "."
                out = [
                    s
                    for s in surface.symbols
                    if s.path.startswith(prefix) and "." not in s.path[len(prefix) :]
                ]
        return out

    def search(
        self, query: str, package: str | None = None, limit: int = 10, budget: int | None = None
    ) -> str:
        budget = budget or self.budget
        if package:
            ref = self.ref(package)
            if ref is None:
                return f"{package}: package not found in this project{self._known_hint(package)}"
            refs = [ref]
        else:
            refs = [r for r in self.refs if r.direct and r.installed_version] or [
                r for r in self.refs if r.installed_version
            ][:30]
        pairs: list[tuple[PackageRef, PackageSurface]] = []
        for r in refs:
            try:
                pairs.append((r, self.surface(r)))
            except LookupError_ as exc:
                self.notes.append(str(exc))
        keys = [(r.ecosystem, r.name, s.version, s.content_hash) for r, s in pairs]
        ids = self.store.ids_for(keys)
        hits = self.store.search(query, ids, limit=max(limit, 50))
        if not hits:
            # Uncacheable (failed) surfaces are not in SQLite: fall back to a substring scan.
            q = query.lower()
            hits = [(s, 0.0) for _, surf in pairs for s in surf.symbols if q in s.path.lower()]
        return render.search(query, pairs, [s for s, _ in hits[:limit]], len(hits), budget)

    def list_deprecated(self, package: str, budget: int | None = None) -> str:
        ref = self.ref(package)
        if ref is None:
            return f"{package}: package not found in this project{self._known_hint(package)}"
        surface = self.surface(ref)
        ids = self.store.ids_for([(ref.ecosystem, ref.name, surface.version, surface.content_hash)])
        syms = deprecated_of(self.store, ids[0]) if ids else [s for s in surface.symbols if s.deprecation]
        return render.deprecated_list(ref, surface, syms, budget or self.budget)

    def overview(self, budget: int | None = None) -> str:
        interp = self.py_probe.interpreter.path if self.py_probe else None
        text = render.overview(self.refs, interp, budget or self.budget)
        return text + ("\nnotes: " + "; ".join(self.notes) if self.notes else "")

    def index(self, only_direct: bool = True) -> list[IndexRow]:
        rows = []
        for r in self.refs:
            if (only_direct and not r.direct) or r.installed_version is None:
                continue
            cached = self.store.get(r.ecosystem, r.name, r.installed_version, r.content_hash) is not None
            t = time.perf_counter()
            try:
                s = self.surface(r)
            except LookupError_:
                continue
            rows.append(
                IndexRow(
                    ecosystem=r.ecosystem,
                    name=r.name,
                    version=s.version,
                    extraction=s.extraction,
                    symbols=len(s.symbols),
                    seconds=round(s.extract_seconds if not cached else time.perf_counter() - t, 3),
                    cached=cached,
                )
            )
        return rows
