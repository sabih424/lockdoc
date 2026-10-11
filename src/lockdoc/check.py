"""Check a Python file's third-party API use against the installed versions.

Flags imports and attribute chains (`pydantic.BaseModel.parse_raw`) that
don't exist in the installed version, or are deprecated there. Used by
`lockdoc check FILE` and by the optional PostToolUse hook, so an agent hears
about a hallucinated or outdated API right after writing it.

Only module and class members are checked. Attributes of instances are
skipped: static types aren't tracked here, and a false alarm costs the agent
more than a miss.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass

from lockdoc import render
from lockdoc.models import Symbol
from lockdoc.service import LookupError_, Workspace


@dataclass
class Finding:
    line: int
    path: str
    message: str


def _imports(tree: ast.AST) -> tuple[dict[str, str], list[tuple[int, str]]]:
    """Local name -> dotted path, plus every imported path with its line."""
    names: dict[str, str] = {}
    imported: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                names[a.asname or a.name.split(".")[0]] = a.name if a.asname else a.name.split(".")[0]
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            for a in node.names:
                if a.name == "*":
                    continue
                full = f"{node.module}.{a.name}"
                names[a.asname or a.name] = full
                imported.append((node.lineno, full))
    return names, imported


def _chain(node: ast.Attribute) -> tuple[str, list[str]] | None:
    parts: list[str] = []
    cur: ast.expr = node
    while isinstance(cur, ast.Attribute):
        parts.append(cur.attr)
        cur = cur.value
    if not isinstance(cur, ast.Name):
        return None
    return cur.id, list(reversed(parts))


def check_source(ws: Workspace, source: str) -> list[Finding]:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    names, imported = _imports(tree)
    uses: list[tuple[int, str]] = list(imported)
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load):
            c = _chain(node)
            if c and c[0] in names:
                uses.append((node.lineno, ".".join([names[c[0]], *c[1]])))
    findings: list[Finding] = []
    seen: set[str] = set()
    for line, path in sorted(uses):
        if path in seen:
            continue
        seen.add(path)
        f = _check_path(ws, line, path)
        if f:
            findings.append(f)
    return findings


def _check_path(ws: Workspace, line: int, path: str) -> Finding | None:
    ref, _ = ws.ref_for_symbol(path)
    if ref is None or ref.installed_version is None or ref.ecosystem != "python":
        return None  # stdlib, first-party code, or not installed: not ours to judge
    try:
        surface = ws.surface(ref)
    except LookupError_:
        return None
    if surface.extraction == "failed":
        return None
    parts = path.split(".")
    # Walk down until a segment is unknown; only judge members of modules and classes.
    known: Symbol | None = None
    for i in range(1, len(parts) + 1):
        sym = ws.find(surface, ".".join(parts[:i]))
        if sym is None:
            if known is None or known.kind not in ("module", "class"):
                return None
            missing = ".".join(parts[:i])
            if {missing, known.path, known.canonical or ""} & set(surface.incomplete):
                return None  # defined in compiled code we can't see
            close = render.suggestions(".".join(parts[:i]), surface.symbols, n=3)
            hint = f"; did you mean {', '.join(s.path for s in close)}" if close else ""
            return Finding(
                line,
                path,
                f"`{'.'.join(parts[:i])}` does not exist in {ref.name}=={ref.installed_version}{hint}",
            )
        known = sym
        if sym.kind not in ("module", "class"):
            break
    if known is not None and known.deprecation:
        d = known.deprecation
        rep = f" → use {d.replacement}" if d.replacement else ""
        return Finding(
            line,
            path,
            f"`{known.path}` is deprecated in {ref.name}=={ref.installed_version}{rep}: {d.message}",
        )
    return None


def format_findings(file: str, findings: list[Finding]) -> str:
    lines = [
        f"lockdoc: {len(findings)} API issue{'s' if len(findings) != 1 else ''} in {file} (checked against installed versions):"
    ]
    lines += [f"  line {f.line}: {f.message}" for f in findings]
    return "\n".join(lines)
