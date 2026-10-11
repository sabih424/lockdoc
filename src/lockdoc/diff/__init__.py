"""API diff between two versions of a package.

Both versions are extracted to the same PackageSurface form (cached like any
other surface), then compared symbol by symbol. One implementation covers
Python and TypeScript. The checks follow griffe's breakage kinds: removed
objects, removed/added-required/reordered parameters, changed defaults,
changed return types, changed kinds. Renames are a heuristic: a removed and an
added symbol of the same kind whose signature (minus the name) and first doc
line match.
"""

from __future__ import annotations

from lockdoc import render
from lockdoc.diff.fetch import FetchError, cached_node, cached_python, fetch_node, fetch_python
from lockdoc.extract import ts_bridge
from lockdoc.extract.python_griffe import extract_python
from lockdoc.models import DiffEntry, PackageRef, PackageSurface, Param, Symbol


def _sig_body(sym: Symbol) -> str:
    sig = sym.signature or ""
    return sig[len(sym.name) :] if sig.startswith(sym.name) else sig


def _required(p: Param) -> bool:
    return p.default is None and p.kind not in ("var_positional", "var_keyword")


def compare_params(old: Symbol, new: Symbol) -> list[DiffEntry]:
    out: list[DiffEntry] = []
    o = {p.name: p for p in old.params}
    n = {p.name: p for p in new.params}
    has_var_kw = any(p.kind == "var_keyword" for p in new.params)
    for name, p in o.items():
        if p.kind in ("var_positional", "var_keyword"):
            if name not in n:
                out.append(
                    DiffEntry(
                        kind="signature_changed",
                        path=old.path,
                        detail=f"removed {'*' if p.kind == 'var_positional' else '**'}{name}",
                    )
                )
            continue
        if name not in n:
            if not (has_var_kw and p.kind == "keyword_only"):
                out.append(
                    DiffEntry(kind="signature_changed", path=old.path, detail=f"parameter `{name}` removed")
                )
            continue
        q = n[name]
        if p.kind != q.kind:
            out.append(
                DiffEntry(
                    kind="signature_changed",
                    path=old.path,
                    detail=f"`{name}` is now {q.kind.replace('_', ' ')} (was {p.kind.replace('_', ' ')})",
                )
            )
        if p.default != q.default and p.default is not None and q.default is not None:
            out.append(
                DiffEntry(
                    kind="default_changed",
                    path=old.path,
                    detail=f"`{name}` default {p.default} → {q.default}",
                )
            )
        elif p.default is not None and q.default is None and q.kind not in ("var_positional", "var_keyword"):
            out.append(DiffEntry(kind="signature_changed", path=old.path, detail=f"`{name}` is now required"))
    for name, q in n.items():
        if name not in o and _required(q):
            out.append(
                DiffEntry(kind="signature_changed", path=old.path, detail=f"new required parameter `{name}`")
            )
    positional_old = [
        p.name for p in old.params if p.kind in ("positional_only", "positional_or_keyword") and p.name in n
    ]
    positional_new = [
        p.name for p in new.params if p.kind in ("positional_only", "positional_or_keyword") and p.name in o
    ]
    if positional_old != positional_new and sorted(positional_old) == sorted(positional_new):
        out.append(
            DiffEntry(
                kind="signature_changed",
                path=old.path,
                detail=f"positional order {', '.join(positional_old)} → {', '.join(positional_new)}",
            )
        )
    if old.returns and new.returns and old.returns != new.returns:
        out.append(
            DiffEntry(kind="return_changed", path=old.path, detail=f"returns {old.returns} → {new.returns}")
        )
    return out


def diff_surfaces(old: PackageSurface, new: PackageSurface) -> list[DiffEntry]:
    o = {s.path: s for s in old.symbols}
    n = {s.path: s for s in new.symbols}
    removed = [p for p in o if p not in n]
    # Report a removed class/module once, not every member under it.
    removed_set = set(removed)
    top_removed = [
        p
        for p in removed
        if not any(p.startswith(r + ".") or p.startswith(r + ":") for r in removed_set if r != p)
    ]
    added = [p for p in n if p not in o]
    entries: list[DiffEntry] = []

    # Renames: same kind + same signature body + same doc line, unique match.
    by_key: dict[tuple[str, str, str], list[str]] = {}
    for p in added:
        s = n[p]
        if s.kind in ("module", "namespace"):
            continue
        by_key.setdefault((s.kind, _sig_body(s), s.doc or ""), []).append(p)
    renamed: dict[str, str] = {}
    for p in top_removed:
        s = o[p]
        key = (s.kind, _sig_body(s), s.doc or "")
        cands = by_key.get(key, [])
        if len(cands) == 1 and (s.doc or len(_sig_body(s)) > 4):
            renamed[p] = cands[0]

    for p in top_removed:
        if p in renamed:
            entries.append(
                DiffEntry(kind="renamed", path=p, new_path=renamed[p], detail="same signature and doc")
            )
        else:
            s = o[p]
            entries.append(DiffEntry(kind="removed", path=p, detail=f"{s.kind} removed"))
    for p, s in o.items():
        q = n.get(p)
        if q is None:
            continue
        if s.kind != q.kind and {s.kind, q.kind} != {"method", "property"}:
            entries.append(DiffEntry(kind="kind_changed", path=p, detail=f"{s.kind} → {q.kind}"))
            continue
        if s.kind in ("function", "method", "class"):
            entries.extend(compare_params(s, q))
        if q.deprecation and not s.deprecation:
            rep = f" → {q.deprecation.replacement}" if q.deprecation.replacement else ""
            entries.append(
                DiffEntry(
                    kind="signature_changed", path=p, detail=f"now deprecated{rep}: {q.deprecation.message}"
                )
            )
    return entries


def old_surface(ws: object, ref: PackageRef, version: str, fetch: bool) -> PackageSurface | str:
    """Surface of `version` from the cache, a previous download, or (if allowed) the registry."""
    from lockdoc.service import Workspace

    assert isinstance(ws, Workspace)
    try:
        if ref.ecosystem == "python":
            hit = cached_python(ref.name, version)
            if hit is None:
                if not fetch:
                    return f"diff needs network: run `lockdoc diff {ref.name} {version} --fetch` (downloads {ref.name}=={version} from PyPI once)"
                hit = fetch_python(ref.name, version)
            root, digest = hit
            key = f"fetched:{digest[:16]}"
            cached = ws.store.get("python", ref.name, version, key)
            if cached:
                return cached
            old_ref = PackageRef(
                ecosystem="python",
                name=ref.name,
                installed_version=version,
                location=str(root),
                import_names=ref.import_names,
                content_hash=key,
            )
            surface = extract_python(old_ref, [str(root)])
        else:
            hit = cached_node(ref.name, version)
            if hit is None:
                if not fetch:
                    return f"diff needs network: run `lockdoc diff {ref.name} {version} --fetch` (downloads {ref.name}@{version} from npm once)"
                hit = fetch_node(ref.name, version)
            root, integrity = hit
            key = f"fetched:{integrity[7:23]}"
            cached = ws.store.get("node", ref.name, version, key)
            if cached:
                return cached
            old_ref = PackageRef(
                ecosystem="node",
                name=ref.name,
                installed_version=version,
                location=str(root),
                content_hash=key,
            )
            surface = ts_bridge.extract_node(old_ref)
    except (FetchError, OSError) as exc:
        return f"could not get {ref.name} {version}: {exc}"
    ws.store.put(surface)
    return surface


def api_diff(
    ws: object,
    package: str,
    from_version: str,
    to_version: str | None,
    fetch: bool,
    budget: int | None = None,
) -> str:
    from lockdoc.service import Workspace

    assert isinstance(ws, Workspace)
    ref = ws.ref(package)
    if ref is None:
        return f"{package}: package not found in this project"
    new_version = to_version or ref.installed_version
    if new_version is None:
        return f"{package}: not installed; pass to_version"
    old = old_surface(ws, ref, from_version, fetch)
    if isinstance(old, str):
        return old
    if new_version == ref.installed_version:
        new = ws.surface(ref)
    else:
        n = old_surface(ws, ref, new_version, fetch)
        if isinstance(n, str):
            return n
        new = n
    if old.extraction == "failed" or new.extraction == "failed":
        return f"could not extract {package} {from_version if old.extraction == 'failed' else new_version}: {'; '.join((old.errors or new.errors)[:2])}"
    return render.diff(ref, from_version, new_version, diff_surfaces(old, new), budget or ws.budget)
