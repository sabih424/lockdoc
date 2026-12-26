"""Compact plain-text output with a token budget.

Every response starts with `package==version (source)`. Output is text, not
JSON: agents read it fine and it costs a fraction of the tokens.
"""

from __future__ import annotations

import difflib

from lockdoc.extract.deprecations import clean
from lockdoc.models import DiffEntry, PackageRef, PackageSurface, Symbol
from lockdoc.resolve.versions import major
from lockdoc.tokens import fit

SIG_LIMIT = 400


def header(ref: PackageRef, surface: PackageSurface | None = None) -> str:
    sep = ":" if ref.ecosystem == "node" else "=="
    h = f"{clean(ref.name, 214)}{sep}{clean(ref.version or '?', 80)} ({clean(ref.source, 120)})"
    if surface is not None and surface.extraction != "full":
        h += f" [extraction {surface.extraction}]"
    return h


def short(text: str | None, limit: int) -> str:
    if not text:
        return ""
    return text if len(text) <= limit else text[: limit - 1] + "…"


def deprecation_line(sym: Symbol) -> str | None:
    d = sym.deprecation
    if d is None:
        return None
    parts = [f"DEPRECATED{f' since {d.since}' if d.since else ''}: {d.message}"]
    if d.replacement:
        parts.append(f"→ use {d.replacement}")
    return " ".join(parts)


def symbol_block(sym: Symbol, children: list[Symbol] | None = None) -> list[str]:
    lines = [f"{sym.kind} {sym.path}"]
    if sym.signature:
        lines.append(f"  {short(sym.signature, SIG_LIMIT)}")
    if sym.doc:
        lines.append(f"  {sym.doc}")
    if dl := deprecation_line(sym):
        lines.append(f"  {dl}")
    if sym.canonical:
        lines.append(f"  defined as {sym.canonical}")
    if sym.file:
        lines.append(f"  {sym.file}{f':{sym.line}' if sym.line else ''}")
    if children:
        live = [c.name for c in children if not c.deprecation]
        dead = [c.name for c in children if c.deprecation]
        if live:
            lines.append(
                f"  members: {', '.join(live[:40])}{f' (+{len(live) - 40} more)' if len(live) > 40 else ''}"
            )
        if dead:
            lines.append(
                f"  deprecated members: {', '.join(dead[:20])}{f' (+{len(dead) - 20} more)' if len(dead) > 20 else ''}"
            )
    return lines


def lookup(ref: PackageRef, surface: PackageSurface, sym: Symbol, children: list[Symbol], budget: int) -> str:
    return fit([header(ref, surface), *symbol_block(sym, children)], budget)


def suggestions(query: str, symbols: list[Symbol], n: int = 3) -> list[Symbol]:
    """Closest real names: siblings under the same parent first, then the whole package."""
    by_path = {s.path: s for s in symbols}
    parent, _, leaf = query.rpartition(".")
    picked: list[str] = []
    siblings = [s.path for s in symbols if s.path.rpartition(".")[0] == parent] if parent in by_path else []
    if siblings:
        names = {p.rpartition(".")[2]: p for p in siblings}
        picked += [names[m] for m in difflib.get_close_matches(leaf, list(names), n=n, cutoff=0.5)]
        # Substring hits catch renames like parse_obj -> model_validate poorly, but dict -> model_dump not at all;
        # still, `validate` in `model_validate` is worth showing.
        picked += [p for nm, p in names.items() if leaf and leaf.lower() in nm.lower() and p not in picked][
            : n - len(picked)
        ]
    if len(picked) < n:
        leaves: dict[str, list[str]] = {}
        for s in symbols:
            leaves.setdefault(s.name, []).append(s.path)
        for m in difflib.get_close_matches(leaf or query, list(leaves), n=n, cutoff=0.6):
            for p in sorted(leaves[m], key=len)[:1]:
                if p not in picked:
                    picked.append(p)
    if len(picked) < n:
        for m in difflib.get_close_matches(query, list(by_path), n=n, cutoff=0.5):
            if m not in picked:
                picked.append(m)
    return [by_path[p] for p in picked[:n]]


def not_found(ref: PackageRef, surface: PackageSurface, query: str, close: list[Symbol], budget: int) -> str:
    lines = [header(ref, surface), f"not found: {query}"]
    if close:
        lines.append("did you mean:")
        for s in close:
            dep = " (deprecated)" if s.deprecation else ""
            lines.append(f"  {s.path}{dep}  {short(s.signature, 160)}")
    else:
        lines.append(f"no similar names in {ref.name}; try search_api")
    return fit(lines, budget)


def search(
    query: str, refs: list[tuple[PackageRef, PackageSurface]], hits: list[Symbol], total: int, budget: int
) -> str:
    heads = ", ".join(header(r, s) for r, s in refs[:3]) + (
        f" +{len(refs) - 3} packages" if len(refs) > 3 else ""
    )
    lines = [heads, f'search "{query}": {total} result{"s" if total != 1 else ""}']
    for s in hits:
        dep = " [deprecated]" if s.deprecation else ""
        lines.append(f"- {s.path}{dep}  {short(s.signature or s.kind, 160)}")
    out = fit(lines, budget, overflow="+{remaining} more, refine the query")
    if total > len(hits) and "more, refine" not in out:
        out += f"\n+{total - len(hits)} more, refine the query"
    return out


def deprecated_list(ref: PackageRef, surface: PackageSurface, syms: list[Symbol], budget: int) -> str:
    lines = [header(ref, surface), f"{len(syms)} deprecated symbol{'s' if len(syms) != 1 else ''}"]
    for s in syms:
        d = s.deprecation
        if d is None:
            continue
        rep = f" → {d.replacement}" if d.replacement else ""
        lines.append(f"- {s.path}{rep}: {short(d.message, 140)}")
    return fit(lines, budget, overflow="+{remaining} more (raise the budget or look up one symbol)")


def diff(ref: PackageRef, old: str, new: str, entries: list[DiffEntry], budget: int) -> str:
    lines = [
        header(ref),
        f"api diff {ref.name} {old} → {new}: {len(entries)} change{'s' if len(entries) != 1 else ''}",
    ]
    by_module: dict[str, list[DiffEntry]] = {}
    for e in entries:
        mod = e.path.rsplit(".", 1)[0] if "." in e.path else e.path
        by_module.setdefault(mod, []).append(e)
    for mod in sorted(by_module):
        lines.append(f"{mod}:")
        for e in by_module[mod]:
            tail = f" → {e.new_path}" if e.new_path else ""
            lines.append(f"  {e.kind} {e.path.rsplit('.', 1)[-1]}{tail}: {short(e.detail, 160)}")
    return fit(lines, budget, overflow="+{remaining} more lines (raise the budget or diff one module)")


def overview(refs: list[PackageRef], interpreter: str | None, budget: int) -> str:
    direct = [r for r in refs if r.direct] or refs
    lines = [f"{len(direct)} direct dependencies" + (f" (python: {interpreter})" if interpreter else "")]
    for r in sorted(direct, key=lambda x: (x.ecosystem, x.name)):
        sep = ":" if r.ecosystem == "node" else "=="
        flags = []
        if r.mismatch:
            flags.append(f"MISMATCH lockfile {clean(r.lockfile_version or '?', 80)}")
            mi, ml = major(r.installed_version), major(r.lockfile_version)
            if mi is not None and ml is not None and mi != ml:
                flags.append("MAJOR VERSION DIFFERS")
        if r.installed_version is None:
            flags.append("not installed")
        lines.append(
            f"- {clean(r.name, 214)}{sep}{clean(r.version or '?', 80)}"
            + (f"  [{'; '.join(flags)}]" if flags else "")
        )
    return fit(lines, budget, overflow="+{remaining} more")
