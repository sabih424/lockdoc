from __future__ import annotations

from lockdoc import render
from lockdoc.cache.store import Store, deprecated_of
from lockdoc.diff import diff_surfaces
from lockdoc.models import Deprecation, PackageRef, PackageSurface, Param, Symbol
from lockdoc.tokens import estimate, fit


def sym(
    path: str,
    kind: str = "function",
    sig: str | None = None,
    doc: str | None = None,
    params: list[Param] | None = None,
    dep: str | None = None,
    returns: str | None = None,
) -> Symbol:
    name = path.rsplit(".", 1)[-1]
    return Symbol(
        path=path,
        name=name,
        kind=kind,
        signature=sig or f"{name}()",
        doc=doc,
        params=params or [],
        returns=returns,  # type: ignore[arg-type]
        deprecation=Deprecation(message=dep, source="pep702") if dep else None,
    )


def surface(version: str, symbols: list[Symbol], h: str = "h1") -> PackageSurface:
    return PackageSurface(
        ecosystem="python", name="pkg", version=version, extraction="full", symbols=symbols, content_hash=h
    )


REF = PackageRef(
    ecosystem="python", name="pkg", installed_version="2.0.0", lockfile_version="2.0.0", lockfile="uv.lock"
)


# ---------- store


def test_roundtrip_and_content_hash_key(store: Store) -> None:
    s = surface("2.0.0", [sym("pkg.model_validate", doc="Validate a model.")])
    store.put(s)
    assert store.get("python", "pkg", "2.0.0", "h1") == s
    assert store.get("python", "pkg", "2.0.0", "other-hash") is None


def test_reinstall_replaces_old_entry(store: Store) -> None:
    store.put(surface("2.0.0", [sym("pkg.a")], h="old"))
    store.put(surface("2.0.0", [sym("pkg.b")], h="new"))
    assert store.get("python", "pkg", "2.0.0", "old") is None
    assert store.ids_for([("python", "pkg", "2.0.0", "new")])


def test_failed_extractions_are_not_cached(store: Store) -> None:
    store.put(
        PackageSurface(ecosystem="python", name="pkg", version="1", extraction="failed", content_hash="x")
    )
    assert store.get("python", "pkg", "1", "x") is None


def test_search_ranks_exact_names_and_splits_identifiers(store: Store) -> None:
    store.put(
        surface(
            "2.0.0",
            [
                sym("pkg.model_validate_json", doc="Validate JSON data."),
                sym("pkg.BaseModel.model_validate", kind="method", doc="Validate a model instance."),
                sym("pkg.validators.retry_validate", doc="Retry."),
                sym("pkg.old_validate", dep="use model_validate"),
            ],
        )
    )
    ids = store.ids_for([("python", "pkg", "2.0.0", "h1")])
    hits = [s.path for s, _ in store.search("validate", ids, 10)]
    assert hits[-1] == "pkg.old_validate"  # deprecated sinks
    assert "pkg.model_validate_json" in [s.path for s, _ in store.search("json", ids, 3)]
    assert store.search("model validate", ids, 1)[0][0].name.startswith("model_validate")


def test_deprecated_of(store: Store) -> None:
    store.put(surface("2.0.0", [sym("pkg.a"), sym("pkg.b", dep="gone")]))
    (pid,) = store.ids_for([("python", "pkg", "2.0.0", "h1")])
    assert [s.path for s in deprecated_of(store, pid)] == ["pkg.b"]


# ---------- render


def test_header_and_lookup_block() -> None:
    s = surface("2.0.0", [])
    m = sym(
        "pkg.Model.dump",
        kind="method",
        sig="dump(*, mode: str = 'python') -> dict",
        doc="Dump it.",
        dep="use model_dump",
    )
    text = render.lookup(REF, s, m, [], 800)
    lines = text.splitlines()
    assert lines[0] == "pkg==2.0.0 (installed; lockfile agrees)"
    assert "dump(*, mode: str = 'python') -> dict" in text
    assert "DEPRECATED" in text


def test_suggestions_prefer_siblings_and_catch_typos() -> None:
    syms = [
        sym("pkg.BaseModel", kind="class"),
        sym("pkg.BaseModel.model_validate", kind="method"),
        sym("pkg.BaseModel.model_dump", kind="method"),
        sym("pkg.validate_call"),
    ]
    got = [s.path for s in render.suggestions("pkg.BaseModel.model_validat", syms)]
    assert got[0] == "pkg.BaseModel.model_validate"
    got = [s.path for s in render.suggestions("pkg.BaseModel.validate", syms)]
    assert "pkg.BaseModel.model_validate" in got
    got = [s.path for s in render.suggestions("pkg.basemodel", syms)]
    assert "pkg.BaseModel" in got


def test_budget_cuts_and_reports() -> None:
    lines = [f"line {i} " + "x" * 50 for i in range(200)]
    out = fit(lines, 100)
    assert estimate(out) <= 120
    assert "budget" in out.splitlines()[-1]


def test_search_output_reports_overflow() -> None:
    s = surface("2.0.0", [])
    hits = [sym(f"pkg.f{i}") for i in range(5)]
    out = render.search("f", [(REF, s)], hits, total=40, budget=800)
    assert out.splitlines()[-1] == "+35 more, refine the query"


# ---------- diff


def p(
    name: str, default: str | None = None, kind: str = "positional_or_keyword", ann: str | None = None
) -> Param:
    return Param(name=name, default=default, kind=kind, annotation=ann)  # type: ignore[arg-type]


def test_diff_removed_renamed_and_signature_changes() -> None:
    old = surface(
        "1.0",
        [
            sym("pkg.Model", kind="class"),
            sym(
                "pkg.Model.parse_obj",
                kind="method",
                sig="parse_obj(obj: Any) -> Self",
                doc="Parse an object.",
            ),
            sym("pkg.Model.dict", kind="method", sig="dict(*, include=None) -> dict", doc="Dump to dict."),
            sym("pkg.connect", params=[p("url"), p("timeout", "10"), p("verify", "True")], returns="Client"),
            sym("pkg.gone_module", kind="module"),
            sym("pkg.gone_module.helper"),
        ],
    )
    new = surface(
        "2.0",
        [
            sym("pkg.Model", kind="class"),
            sym(
                "pkg.Model.model_validate",
                kind="method",
                sig="model_validate(obj: Any) -> Self",
                doc="Parse an object.",
            ),
            sym(
                "pkg.Model.model_dump",
                kind="method",
                sig="model_dump(*, include=None, mode='python') -> dict",
                doc="Dump to dict.",
            ),
            sym("pkg.connect", params=[p("url"), p("timeout", "30"), p("retries")], returns="AsyncClient"),
        ],
    )
    entries = diff_surfaces(old, new)
    kinds = {(e.kind, e.path, e.new_path) for e in entries}
    assert ("renamed", "pkg.Model.parse_obj", "pkg.Model.model_validate") in kinds
    assert ("removed", "pkg.Model.dict", None) in kinds  # signature changed too, so not a confident rename
    assert ("removed", "pkg.gone_module", None) in kinds
    assert not any(e.path == "pkg.gone_module.helper" for e in entries)  # collapsed under the module
    details = {e.detail for e in entries if e.path == "pkg.connect"}
    assert "`timeout` default 10 → 30" in details
    assert "parameter `verify` removed" in details
    assert "new required parameter `retries`" in details
    assert "returns Client → AsyncClient" in details


def test_diff_render_groups_by_module() -> None:
    old = surface("1.0", [sym("pkg.a.f"), sym("pkg.b.g")])
    new = surface("2.0", [])
    out = render.diff(REF, "1.0", "2.0", diff_surfaces(old, new), 800)
    assert "pkg.a:" in out and "pkg.b:" in out and "removed f" in out
