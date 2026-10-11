"""Static extraction straight from the private fixture's source tree: no environment needed."""

from __future__ import annotations

from pathlib import Path

import pytest

from lockdoc.extract.python_griffe import compiled_only_modules, extract_python, render_signature
from lockdoc.models import PackageRef, PackageSurface, Param, Symbol

from conftest import FIXTURES

SRC = FIXTURES / "private_pkg" / "src"
SO = b"not-really-an-elf"  # only the file name matters to the check


@pytest.fixture(scope="module")
def surface() -> PackageSurface:
    ref = PackageRef(
        ecosystem="python",
        name="acme-internal",
        installed_version="2.1.0",
        location=str(SRC),
        import_names=["acme_internal"],
    )
    return extract_python(ref, [str(SRC)])


def get(surface: PackageSurface, path: str) -> Symbol:
    return next(s for s in surface.symbols if s.path == path)


def test_full_extraction(surface: PackageSurface) -> None:
    assert surface.extraction == "full", surface.errors
    assert surface.version == "2.1.0"


def test_reexports_use_public_path_and_record_canonical(surface: PackageSurface) -> None:
    c = get(surface, "acme_internal.Client")
    assert c.kind == "class"
    assert c.canonical == "acme_internal.client.Client"
    assert c.signature == "Client(base_url: str, *, timeout: float = DEFAULT_TIMEOUT, retries: int = 3)"
    assert c.file == "acme_internal/client.py" and c.line == 10


def test_methods_drop_self(surface: PackageSurface) -> None:
    m = get(surface, "acme_internal.Client.get")
    assert m.kind == "method"
    assert m.signature == "get(path: str, params: dict[str, str] | None = None) -> dict[str, object]"
    assert m.doc == "Fetch one resource as JSON."


def test_private_names_are_skipped(surface: PackageSurface) -> None:
    paths = {s.path for s in surface.symbols}
    assert not any("._" in p for p in paths)


def test_all_three_deprecation_styles(surface: PackageSurface) -> None:
    fetch = get(surface, "acme_internal.Client.fetch").deprecation
    assert (
        fetch is not None
        and fetch.source == "pep702"
        and fetch.replacement == "Client.get"
        and fetch.since == "2.0"
    )
    old = get(surface, "acme_internal.old_connect").deprecation
    assert old is not None and old.source == "docstring" and old.since == "2.0"
    many = get(surface, "acme_internal.fetch_all").deprecation
    assert many is not None and many.source == "warnings_warn" and many.replacement == "Client.get"
    assert get(surface, "acme_internal.connect").deprecation is None


def test_render_signature_markers() -> None:
    params = [
        Param(name="a", kind="positional_only"),
        Param(name="b", annotation="int", default="1"),
        Param(name="args", kind="var_positional"),
        Param(name="c", kind="keyword_only", annotation="str"),
        Param(name="kw", kind="var_keyword"),
    ]
    assert render_signature("f", params, "None") == "f(a, /, b: int = 1, *args, c: str, **kw) -> None"
    assert render_signature("g", [Param(name="x", kind="keyword_only")], None) == "g(*, x)"


def test_only_public_compiled_modules_without_stubs_count(tmp_path: Path) -> None:
    pkg = tmp_path / "fast"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "speed.cpython-312-x86_64-linux-gnu.so").write_bytes(SO)  # public, no stub
    (pkg / "typed.cpython-312-x86_64-linux-gnu.so").write_bytes(SO)
    (pkg / "typed.pyi").write_text("def f() -> int: ...\n")
    (pkg / "_private.cpython-312-x86_64-linux-gnu.so").write_bytes(SO)  # implementation detail
    (pkg / "tests").mkdir()
    (pkg / "tests" / "helper.cpython-312-x86_64-linux-gnu.so").write_bytes(SO)
    assert compiled_only_modules(pkg) == ["speed.cpython-312-x86_64-linux-gnu.so"]


def test_reexport_from_compiled_module_marks_partial(tmp_path: Path) -> None:
    pkg = tmp_path / "fastpkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text(
        "from fastpkg._core import add\nfrom fastpkg.pure import mul\n__all__ = ['add', 'mul']\n"
    )
    (pkg / "pure.py").write_text("def mul(a: int, b: int) -> int:\n    return a * b\n")
    (pkg / "_core.cpython-312-x86_64-linux-gnu.so").write_bytes(SO)
    ref = PackageRef(
        ecosystem="python",
        name="fastpkg",
        installed_version="1.0",
        location=str(tmp_path),
        import_names=["fastpkg"],
    )
    s = extract_python(ref, [str(tmp_path)])
    assert s.extraction == "partial"
    assert "fastpkg.mul" in {x.path for x in s.symbols}
    assert any("compiled code without stubs" in e for e in s.errors)


def test_missing_package_fails_cleanly(tmp_path: Path) -> None:
    ref = PackageRef(ecosystem="python", name="nope", installed_version="1.0", import_names=["nope_pkg"])
    s = extract_python(ref, [str(tmp_path)])
    assert s.extraction == "failed" and s.errors
