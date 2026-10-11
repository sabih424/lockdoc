"""End-to-end on real environments built by tests/fixtures/build.py."""

from __future__ import annotations

import pytest

from lockdoc.service import Workspace

from conftest import FIXTURES, needs_env

UV = FIXTURES / "py_uv_project"
REQ = FIXTURES / "py_requirements_project"
POETRY = FIXTURES / "py_poetry_project"


@pytest.fixture(scope="module")
def uv() -> Workspace:
    return Workspace(UV)


@needs_env("py_uv_project")
def test_lookup_model_validate_installed_signature(uv: Workspace) -> None:
    out = uv.lookup("pydantic.BaseModel.model_validate")
    lines = out.splitlines()
    assert lines[0] == "pydantic==2.13.5 (installed; lockfile agrees)"
    assert "method pydantic.BaseModel.model_validate" in out
    assert "model_validate(obj: Any, *, strict: bool | None = None" in out
    assert "-> Self" in out
    assert "pydantic/main.py:" in out


@needs_env("py_uv_project")
def test_canonical_path_maps_to_public(uv: Workspace) -> None:
    assert "method pydantic.BaseModel.model_dump" in uv.lookup("pydantic.main.BaseModel.model_dump")


@needs_env("py_uv_project")
def test_v1_api_is_flagged_deprecated_with_replacement(uv: Workspace) -> None:
    out = uv.lookup("pydantic.BaseModel.dict")
    assert "DEPRECATED" in out and "→ use model_dump" in out


@needs_env("py_uv_project")
def test_unknown_symbol_suggests_real_names(uv: Workspace) -> None:
    out = uv.lookup("pydantic.BaseModel.model_validat")
    assert "not found: pydantic.BaseModel.model_validat" in out
    assert "pydantic.BaseModel.model_validate" in out.split("did you mean:")[1]


@needs_env("py_uv_project")
def test_hallucinated_v1_style_method_gets_suggestions(uv: Workspace) -> None:
    out = uv.lookup("pydantic.BaseModel.validate_model")
    assert "did you mean:" in out


@needs_env("py_uv_project")
def test_private_package_from_path_dependency(uv: Workspace) -> None:
    out = uv.lookup("acme_internal.Client.fetch")
    assert out.splitlines()[0] == "acme-internal==2.1.0 (installed; lockfile agrees)"
    assert "→ use Client.get" in out


@needs_env("py_uv_project")
def test_search_and_deprecated_and_overview(uv: Workspace) -> None:
    s = uv.search("validate json", package="pydantic", limit=5)
    assert "model_validate_json" in s
    d = uv.list_deprecated("pydantic")
    assert "deprecated symbol" in d and "pydantic.BaseModel.dict" in d
    o = uv.overview()
    assert "- pydantic==2.13.5" in o and "- attrs==26.1.0" in o


@needs_env("py_uv_project")
def test_second_lookup_hits_the_cache(uv: Workspace) -> None:
    uv.lookup("pydantic.BaseModel")
    fresh = Workspace(UV, store=uv.store)
    ref = fresh.ref("pydantic")
    assert ref is not None
    assert fresh.store.get("python", "pydantic", "2.13.5", ref.content_hash) is not None


@needs_env("py_requirements_project")
def test_mismatch_reports_both_and_answers_for_installed() -> None:
    ws = Workspace(REQ)
    v = ws.resolve_version("attrs")
    assert "installed: 25.4.0" in v and "lockfile: 25.3.0 (requirements.txt)" in v and "MISMATCH" in v
    out = ws.lookup("attrs.define")
    assert out.splitlines()[0] == "attrs==25.4.0 (installed; lockfile says 25.3.0)"
    assert "MISMATCH lockfile 25.3.0" in ws.overview()


@needs_env("py_requirements_project")
def test_import_name_differs_from_distribution() -> None:
    ws = Workspace(REQ)
    assert ws.ref("attr") is not None  # attrs installs both `attr` and `attrs`
    assert "attrs==25.4.0" in ws.lookup("attr.s").splitlines()[0]


@needs_env("py_poetry_project")
def test_poetry_project() -> None:
    out = Workspace(POETRY).lookup("requests.get")
    assert out.splitlines()[0] == "requests==2.34.2 (installed; lockfile agrees)"
    assert "get(url" in out


def test_unknown_package() -> None:
    assert "package not found" in Workspace(REQ).lookup("notapkg.thing")


@needs_env("py_uv_project")
def test_reexport_from_sibling_import_name(uv: Workspace) -> None:
    # attrs re-exports from `attr._next_gen`, a second top-level package of the same distribution.
    out = uv.lookup("attrs.define")
    assert "function attrs.define" in out
    assert "DEPRECATED" not in out


@needs_env("py_uv_project")
def test_inherited_member_found_through_bases(uv: Workspace) -> None:
    # Classes store their own members; inherited ones resolve through `bases` at lookup time.
    out = uv.lookup("pydantic.RootModel.model_dump_json")
    assert "model_dump_json(" in out and "not found" not in out
