"""Deprecation detection from static information only.

Python sources, in order: a PEP 702 style `@deprecated(...)` decorator
(typing_extensions, warnings, the `deprecated` package), docstring markers
(`.. deprecated::`, `Deprecated:`), and a function body whose first statement
is `warnings.warn(..., <something>DeprecationWarning)`. TypeScript: JSDoc
`@deprecated`.
"""

from __future__ import annotations

import ast
import re
import textwrap

from lockdoc.models import Deprecation

DECORATOR = re.compile(r"(?:^|[.\s])deprecated\b(?:\(\s*(?:[rRuU]?)(['\"])(?P<msg>.*?)(?<!\\)\1|\(|$)", re.S)
DOC_SPHINX = re.compile(r"\.\.\s+deprecated::\s*(?P<since>[^\n]*)\n?(?P<body>(?:[ \t]+[^\n]*\n?)*)")
# A heading at the docstring's top level only: "Deprecated: ..." / "**Deprecated** since 2.0: ...".
# Indented "deprecated: ..." lines are parameter docs (e.g. a `deprecated` argument), not markers.
DOC_SECTION = re.compile(
    r"^(?:\*\*)?Deprecated(?:\*\*)?(?: since (?:version )?(?P<since>[\w.]+))?\s*[:.]\s*(?P<body>.*)$", re.M
)
SINCE = re.compile(r"\b(?:since|in|as of)\s+(?:version\s+|v)?(?P<v>\d+(?:\.\d+){0,3})\b", re.I)
_VERBS = r"(?:use|using|replaced (?:by|with)|in favou?r of|switch to|migrate to|prefer|instead of this,? use)"
# Prefer a backticked name anywhere after the verb in the same sentence, then a bare word right after it.
REPLACEMENT_TICKED = re.compile(_VERBS + r"\b[^.`]*?`@?(?P<r>[A-Za-z_][\w.]*)(?:\(\))?`", re.I)
REPLACEMENT = re.compile(_VERBS + r"\s+['\"]?(?P<r>[A-Za-z_][\w.]*(?:\(\))?)['\"]?", re.I)


def clean(text: str, limit: int = 240) -> str:
    """Single line, no control characters, capped: docstrings are untrusted text."""
    text = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


def parse_hints(message: str) -> tuple[str | None, str | None]:
    since = SINCE.search(message)
    rep = REPLACEMENT_TICKED.search(message) or REPLACEMENT.search(message)
    replacement = rep.group("r").rstrip(".") if rep else None
    if replacement and replacement.lower() in {"the", "a", "an", "it", "this", "that"}:
        replacement = None
    return (since.group("v") if since else None, replacement)


def _make(message: str, source: str, since: str | None = None) -> Deprecation:
    msg = clean(message) or "deprecated"
    hint_since, replacement = parse_hints(msg)
    return Deprecation(message=msg, since=since or hint_since, replacement=replacement, source=source)  # type: ignore[arg-type]


def from_decorators(decorators: list[str]) -> Deprecation | None:
    for d in decorators:
        m = DECORATOR.search(d)
        if m and "deprecated" in d.split("(", 1)[0]:
            return _make(m.group("msg") or "deprecated", "pep702")
    return None


PARAM_LEVEL = re.compile(
    r"^\s*(?:\*{1,2}\w+\*{1,2}|`{1,2}\w+`{1,2}|the\s+`?\w+`?\s+(?:argument|parameter|keyword))|\b(?:argument|parameter|keyword argument)s?\b",
    re.I,
)


def from_docstring(doc: str | None) -> Deprecation | None:
    if not doc:
        return None
    m = DOC_SPHINX.search(doc)
    # `.. deprecated:: 24.1.0 *hash* is deprecated in favor of *unsafe_hash*` deprecates a parameter, not the function.
    if m:
        head = m.group("since").strip().split(" ", 1)
        text = (head[1] if len(head) > 1 else "") + " " + (m.group("body") or "")
        if PARAM_LEVEL.search(text.strip()):
            m = None
    if m:
        since = m.group("since").strip() or None
        body = textwrap.dedent(m.group("body") or "").strip()
        return _make(
            body or f"deprecated since {since}", "docstring", since=since.split()[0] if since else None
        )
    m = DOC_SECTION.search(doc)
    if m:
        body = m.group("body").strip()
        if not body:
            # Google style: "Deprecated:" heading, text on the next indented lines.
            rest = doc[m.end() :].lstrip("\n")
            body = rest.split("\n\n", 1)[0]
        return _make(body or "deprecated", "docstring", since=m.group("since"))
    first = doc.strip().split("\n", 1)[0]
    if re.match(r"^(?:\*\*)?deprecated\b", first, re.I):
        return _make(first, "docstring")
    return None


def _is_deprecation_category(node: ast.expr | None) -> bool:
    if node is None:
        return False
    name = node.attr if isinstance(node, ast.Attribute) else node.id if isinstance(node, ast.Name) else ""
    return "Deprecat" in name or name == "FutureWarning"


def _literal(node: ast.expr | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(
            v.value if isinstance(v, ast.Constant) and isinstance(v.value, str) else "{…}"
            for v in node.values
        )
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        a, b = _literal(node.left), _literal(node.right)
        if a is not None or b is not None:
            return (a or "") + (b or "")
    return None


def from_function_source(source: str | None) -> Deprecation | None:
    """A body whose first statement (after the docstring) is warnings.warn(..., DeprecationWarning)."""
    if not source:
        return None
    try:
        tree = ast.parse(textwrap.dedent(source))
    except SyntaxError:
        return None
    fn = next((n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))), None)
    if fn is None:
        return None
    body = list(fn.body)
    if (
        body
        and isinstance(body[0], ast.Expr)
        and isinstance(body[0].value, ast.Constant)
        and isinstance(body[0].value.value, str)
    ):
        body = body[1:]
    if not body or not isinstance(body[0], ast.Expr) or not isinstance(body[0].value, ast.Call):
        return None
    call = body[0].value
    func = call.func
    fname = func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else ""
    if fname != "warn":
        return None
    category = (
        call.args[1]
        if len(call.args) > 1
        else next((k.value for k in call.keywords if k.arg == "category"), None)
    )
    if not _is_deprecation_category(category):
        return None
    return _make(_literal(call.args[0] if call.args else None) or "deprecated", "warnings_warn")


def from_jsdoc(tag_text: str | None) -> Deprecation:
    return _make(tag_text or "deprecated", "jsdoc")
