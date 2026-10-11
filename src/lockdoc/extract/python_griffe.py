"""Static extraction of a Python package's public API with griffe.

No package code runs: griffe parses the source (and `.pyi` stubs) from the
probed sys.path with inspection disabled. Compiled modules without stubs
have no static information; those packages are marked `partial`.
"""

from __future__ import annotations

import logging
import re
import time
from pathlib import Path
from typing import Any

import griffe

from lockdoc.extract import deprecations
from lockdoc.models import Extraction, PackageRef, PackageSurface, Param, ParamKind, Symbol, SymbolKind

MAX_SYMBOLS = 80_000
MAX_DEPTH = 8
COMPILED = (".so", ".pyd")

PARAM_KIND: dict[str, ParamKind] = {
    "positional-only": "positional_only",
    "positional or keyword": "positional_or_keyword",
    "variadic positional": "var_positional",
    "keyword-only": "keyword_only",
    "variadic keyword": "var_keyword",
}

# griffe logs every unresolvable import at WARNING; lockdoc reports problems itself.
logging.getLogger("griffe").setLevel(logging.ERROR)


def _str(expr: Any) -> str | None:
    if expr is None:
        return None
    s = str(expr)
    return s if s else None


def first_line(doc: Any) -> str | None:
    """First line of prose, skipping mkdocs admonitions (`!!! note "..."`) and their bodies."""
    if doc is None:
        return None
    in_admonition = False
    for line in str(doc.value).strip().splitlines():
        s = line.strip()
        if s.startswith(("!!!", "???")):
            in_admonition = True
            continue
        if in_admonition and (line.startswith((" ", "\t")) or not s):
            continue
        in_admonition = False
        if s and not re.fullmatch(r"\[[^\]]*\]\([^)]*\)|[A-Z]\w*( \w+)?:", s):
            return deprecations.clean(s, 200)
    return None


def params_of(fn: Any, drop_first: bool) -> list[Param]:
    out: list[Param] = []
    for i, p in enumerate(fn.parameters):
        if i == 0 and drop_first and p.name in ("self", "cls"):
            continue
        kind = PARAM_KIND.get(p.kind.value, "positional_or_keyword")
        out.append(
            Param(
                name=p.name,
                kind=kind,
                annotation=_str(p.annotation),
                # griffe reports () / {} as defaults for *args / **kwargs; they are not real defaults.
                default=None if kind in ("var_positional", "var_keyword") else _str(p.default),
            )
        )
    return out


def render_signature(name: str, params: list[Param], returns: str | None) -> str:
    parts: list[str] = []
    seen_kw_marker = False
    for i, p in enumerate(params):
        if p.kind == "keyword_only" and not seen_kw_marker:
            parts.append("*")
            seen_kw_marker = True
        if p.kind == "var_positional":
            seen_kw_marker = True
        s = {"var_positional": "*", "var_keyword": "**"}.get(p.kind, "") + p.name
        if p.annotation:
            s += f": {p.annotation}"
        if p.default is not None:
            s += f" = {p.default}" if p.annotation else f"={p.default}"
        parts.append(s)
        nxt = params[i + 1] if i + 1 < len(params) else None
        if p.kind == "positional_only" and (nxt is None or nxt.kind != "positional_only"):
            parts.append("/")
    sig = f"{name}({', '.join(parts)})"
    return f"{sig} -> {returns}" if returns else sig


def detect_deprecation(obj: Any) -> Any:
    decorators = [str(d.value) for d in getattr(obj, "decorators", [])]
    dep = deprecations.from_decorators(decorators)
    if dep is None:
        doc = obj.docstring.value if obj.docstring else None
        dep = deprecations.from_docstring(doc)
    if dep is None and obj.is_function:
        try:
            dep = deprecations.from_function_source(obj.source)
        except Exception:
            dep = None
    return dep


class Walker:
    def __init__(
        self, package_root: str, location: Path | None, roots: tuple[str, ...] = (), modules: Any = None
    ) -> None:
        self.modules = modules
        self.package_root = package_root
        # Every top-level import name of the distribution (attrs ships `attr` and `attrs`).
        self.roots = tuple({package_root, *roots})
        self.location = location
        self.symbols: dict[str, Symbol] = {}
        self.errors: list[str] = []
        self.unresolved: list[str] = []
        # Public names static analysis could not follow (`numpy.asarray`), and modules made of
        # compiled code: the checker stays quiet about these instead of calling them missing.
        self.incomplete: set[str] = set()
        # Canonical paths already emitted under a public name.
        self.emitted: set[str] = set()
        self.truncated = False
        self.visited: set[str] = set()

    def rel(self, obj: Any) -> str | None:
        fp = (
            obj.filepath
            if not isinstance(obj.filepath, list)
            else (obj.filepath[0] if obj.filepath else None)
        )
        if fp is None:
            return None
        p = Path(fp)
        if self.location:
            try:
                return p.resolve().relative_to(self.location.resolve()).as_posix()
            except ValueError:
                pass
        return p.as_posix()

    def add(self, path: str, obj: Any, kind: SymbolKind, is_method: bool = False) -> None:
        if path in self.symbols:
            return
        if len(self.symbols) >= MAX_SYMBOLS:
            self.truncated = True
            return
        sym = Symbol(
            path=path,
            name=path.rsplit(".", 1)[-1],
            kind=kind,
            doc=first_line(obj.docstring),
            canonical=obj.path if obj.path != path else None,
            file=self.rel(obj),
            line=obj.lineno,
            decorators=[str(d.value) for d in getattr(obj, "decorators", [])][:5],
        )
        try:
            sym.deprecation = detect_deprecation(obj)
        except Exception as exc:  # deprecation detection must never sink extraction
            self.errors.append(f"deprecation check failed for {path}: {exc}")
        if kind in ("function", "method"):
            sym.params = params_of(obj, drop_first=is_method or "classmethod" in sym.decorators)
            sym.returns = _str(obj.returns)
            sym.signature = render_signature(sym.name, sym.params, sym.returns)
        elif kind == "class":
            init = obj.members.get("__init__")
            target = init.final_target if init is not None and init.is_alias else init
            if target is not None and target.is_function:
                sym.params = params_of(target, drop_first=True)
                sym.signature = render_signature(sym.name, sym.params, None)
            else:
                sym.signature = f"class {sym.name}"
            bases = ", ".join(str(b) for b in obj.bases)
            if bases:
                sym.signature += f"  # bases: {bases}"
            sym.bases = self.base_paths(obj)
        elif kind in ("attribute", "property"):
            ann = _str(obj.annotation)
            val = _str(getattr(obj, "value", None))
            sym.signature = f"{sym.name}: {ann}" if ann else sym.name
            if val and len(val) < 80 and kind == "attribute":
                sym.signature += f" = {val}"
            sym.returns = ann
        self.symbols[path] = sym
        self.emitted.add(str(obj.path))

    def resolve(self, member: Any) -> Any | None:
        if not member.is_alias:
            return member
        try:
            target = member.final_target
        except Exception:
            # A public re-export from inside the package that static analysis can't follow
            # (usually a compiled module without stubs): the surface is incomplete.
            # Follow the chain to the hop that fails: `requests.compat.chardet -> chardet` fails
            # outside the package (fine, external); `numpy.add -> numpy._core._multiarray_umath.add` fails inside.
            tp, cur = "", member
            for _ in range(20):
                try:
                    tp = str(cur.target_path)
                    cur = cur.target
                except Exception:
                    break
                if not cur.is_alias:
                    break
            if self.inside(tp):
                self.incomplete.add(str(member.path))
                if not self.has_module(tp.rpartition(".")[0]):
                    self.unresolved.append(f"{member.path} -> {tp}")
            return None
        # Skip re-exports of other packages (e.g. `from typing import Any` in __init__).
        if not self.inside(str(target.path)):
            return None
        return target

    def base_paths(self, cls: Any) -> list[str]:
        out: list[str] = []
        for b in getattr(cls, "resolved_bases", []) or []:
            try:
                out.append(str(b.path))
            except Exception:
                continue
        return out

    def has_module(self, path: str) -> bool:
        """Was this module loaded statically? Compiled extensions without stubs are not."""
        if self.modules is None:
            return True
        try:
            return bool(self.modules.get_member(path).is_module)
        except Exception:
            return False

    def inside(self, path: str) -> bool:
        return any(path == r or path.startswith(r + ".") for r in self.roots)

    def public(self, parent: Any, name: str, member: Any) -> bool:
        if name.startswith("_"):
            return False
        exports = getattr(parent, "exports", None)
        if parent.is_module and exports is not None:
            return name in {str(e) for e in exports}
        if member.is_alias:
            # No __all__: re-exports from inside the package count, imports from elsewhere do not.
            try:
                return self.inside(str(member.target_path))
            except Exception:
                return False
        return True

    def walk_module(self, mod: Any, path: str, depth: int, secondary: bool = False) -> None:
        if depth > MAX_DEPTH or path in self.visited:
            return
        self.visited.add(path)
        if path != self.package_root:
            self.add(path, mod, "module")
        for name, member in list(mod.members.items()):
            if not self.public(mod, name, member):
                continue
            target = self.resolve(member)
            if target is None:
                continue
            sub = f"{path}.{name}"
            if target.is_module:
                if not member.is_alias or str(target.path) == sub:
                    self.walk_module(target, sub, depth + 1, secondary)
            elif not (secondary and str(target.path) in self.emitted):
                self.emit(target, sub, depth)
        # Lazy exports: listed in __all__ but loaded by a module __getattr__ (pydantic's EmailStr,
        # many big packages). Find the name in the package's own submodules.
        exports = getattr(mod, "exports", None)
        if exports is not None:
            for name in (str(e) for e in exports):
                if name in mod.members or name.startswith("_"):
                    continue
                target = self.lazy_target(mod, name)
                if target is not None:
                    self.emit(target, f"{path}.{name}", depth)
        # `import sqlalchemy.orm` works whether or not __all__ lists it. Walk public submodules
        # left out of the exports last, and only add objects not already reachable by a public name.
        for name, member in list(mod.members.items()):
            if (
                member.is_alias
                or not member.is_module
                or name.startswith("_")
                or name in ("tests", "test", "conftest")
            ):
                continue
            sub = f"{path}.{name}"
            if sub not in self.visited:
                self.walk_module(member, sub, depth + 1, secondary=True)

    def emit(self, target: Any, sub: str, depth: int) -> None:
        if target.is_class:
            self.walk_class(target, sub, depth + 1)
        elif target.is_function:
            self.add(sub, target, "function")
        elif target.is_attribute:
            self.add(sub, target, "attribute")
        elif getattr(target, "is_type_alias", False):
            self.add(sub, target, "type_alias")

    def lazy_target(self, mod: Any, name: str) -> Any | None:
        for submodule in list(getattr(mod, "modules", {}).values()):
            member = submodule.members.get(name)
            if member is None:
                continue
            target = self.resolve(member)
            if target is not None and not target.is_module:
                return target
        return None

    def walk_class(self, cls: Any, path: str, depth: int) -> None:
        self.add(path, cls, "class")
        if depth > MAX_DEPTH:
            return
        # Own members only: inherited ones are found through `bases` at lookup time. Listing every
        # inherited member on every subclass multiplies big packages (SQLAlchemy) past any cap.
        for name, member in list(cls.members.items()):
            if name.startswith("_"):
                continue
            target = self.resolve(member) if member.is_alias else member
            if target is None:
                continue
            sub = f"{path}.{name}"
            if target.is_function:
                kind: SymbolKind = "property" if "property" in getattr(target, "labels", set()) else "method"
                self.add(sub, target, kind, is_method=True)
            elif target.is_attribute:
                self.add(sub, target, "property" if "property" in target.labels else "attribute")
            elif target.is_class and depth < 3:
                self.walk_class(target, sub, depth + 1)


def compiled_only_modules(pkg_dir: Path) -> list[str]:
    """Public extension modules with no .py/.pyi next to them: invisible to static analysis.
    Private ones (`_speedups.so`) and test helpers are implementation details; if public API
    depends on them, the re-export shows up as an unresolved alias instead."""
    out: list[str] = []
    if not pkg_dir.is_dir():
        return out
    for f in pkg_dir.rglob("*"):
        if f.suffix in COMPILED:
            stem = f.name.split(".", 1)[0]
            rel = f.relative_to(pkg_dir).as_posix()
            if any(part.startswith("_") or part in ("tests", "test", "testing") for part in rel.split("/")):
                continue
            if not (
                f.with_name(stem + ".pyi").exists()
                or f.with_name(stem + ".py").exists()
                or (f.parent / stem / "__init__.pyi").exists()
            ):
                out.append(f.relative_to(pkg_dir).as_posix())
    return sorted(out)


def extract_python(ref: PackageRef, search_paths: list[str]) -> PackageSurface:
    started = time.perf_counter()
    location = Path(ref.location) if ref.location else None
    errors: list[str] = []
    symbols: dict[str, Symbol] = {}
    partial = False
    incomplete: set[str] = set()
    names = ref.import_names or [ref.name.replace("-", "_")]
    # `_cffi_backend` next to `cffi`: private top-level modules are not API.
    names = [n for n in names if not n.startswith("_")] or names
    loader = griffe.GriffeLoader(search_paths=search_paths, allow_inspection=False, store_source=True)
    for import_name in names:
        try:
            mod = loader.load(import_name, find_stubs_package=True)
        except Exception as exc:
            errors.append(f"{import_name}: {type(exc).__name__}: {exc}"[:300])
            continue
        try:
            loader.resolve_aliases(implicit=False, external=False)
        except Exception as exc:
            errors.append(f"{import_name}: alias resolution: {exc}"[:300])
        walker = Walker(import_name, location, tuple(names), loader.modules_collection)
        walker.add(import_name, mod, "module")
        try:
            walker.walk_module(mod, import_name, 0)
        except Exception as exc:
            errors.append(f"{import_name}: walk: {type(exc).__name__}: {exc}"[:300])
            partial = True
        errors.extend(walker.errors[:20])
        if walker.truncated:
            partial = True
            errors.append(f"{import_name}: stopped at {MAX_SYMBOLS} symbols")
        incomplete.update(walker.incomplete)
        if walker.unresolved:
            partial = True
            errors.append(
                f"{import_name}: {len(walker.unresolved)} public names come from compiled code without stubs, e.g. {walker.unresolved[0]}"
            )
        symbols.update(walker.symbols)
        fp = (
            mod.filepath
            if not isinstance(mod.filepath, list)
            else (mod.filepath[0] if mod.filepath else None)
        )
        if fp is not None:
            pkg_dir = Path(fp).parent if Path(fp).name.startswith("__init__") else Path(fp)
            compiled = compiled_only_modules(pkg_dir) if pkg_dir.is_dir() else []
            if compiled:
                partial = True
                for c in compiled:
                    parts = [import_name, *c.split("/")[:-1]]
                    incomplete.add(".".join(parts))
                errors.append(f"{import_name}: compiled modules without stubs: {', '.join(compiled[:5])}")
    extraction: Extraction = "failed" if not symbols else ("partial" if partial else "full")
    return PackageSurface(
        ecosystem="python",
        name=ref.name,
        version=ref.version or "unknown",
        extraction=extraction,
        symbols=list(symbols.values()),
        errors=errors,
        extract_seconds=round(time.perf_counter() - started, 3),
        content_hash=ref.content_hash,
        incomplete=sorted(incomplete),
    )
