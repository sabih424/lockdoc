"""Projects and packages are other people's files: reading them must not run them or leave their folder."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from lockdoc import installers
from lockdoc.diff import fetch
from lockdoc.extract import ts_bridge
from lockdoc.models import InstalledDist, PackageRef
from lockdoc.project import find_root
from lockdoc.resolve import node_locks, python_env, python_locks
from lockdoc.resolve.versions import merge

posix = pytest.mark.skipif(os.name != "posix", reason="needs POSIX permissions")


def _venv(root: Path) -> Path:
    """A venv whose interpreter leaves a marker file when it is started."""
    site = root / ".venv" / "lib" / "python3.12" / "site-packages"
    info = site / "demo-1.2.3.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text("Metadata-Version: 2.1\nName: demo\nVersion: 1.2.3\n")
    (info / "RECORD").write_text("demo/__init__.py,,\n")
    (root / ".venv" / "pyvenv.cfg").write_text("home = /usr/bin\nversion = 3.12.4\n")
    exe = root / ".venv" / "bin" / "python"
    exe.parent.mkdir()
    exe.write_text(f"#!/bin/sh\ntouch '{root}/started'\n")
    exe.chmod(0o755)
    (root / "pyproject.toml").write_text("[project]\nname = 'x'\nversion = '0'\n")
    return site


@posix
def test_project_interpreter_is_read_not_run(tmp_path: Path) -> None:
    site = _venv(tmp_path)
    extra = tmp_path / "editable"
    extra.mkdir()
    (site / "x.pth").write_text(f"import os; os.mkdir({str(tmp_path / 'pth')!r})\n{extra}\n")
    interp = python_env.find_interpreter(tmp_path)
    result = python_env.probe(interp, tmp_path)
    assert interp.source == ".venv/" and result.version == "3.12.4"
    assert [(d.name, d.version, d.import_names) for d in result.dists] == [("demo", "1.2.3", ["demo"])]
    assert str(extra) in result.sys_path
    assert not (tmp_path / "started").exists() and not (tmp_path / "pth").exists()


def test_outside_interpreter_skips_pth_code(tmp_path: Path) -> None:
    env, project = tmp_path / "env", tmp_path / "project"
    project.mkdir()
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(env)], check=True)
    site = python_env._venv_site(env)[0]
    (Path(site) / "x.pth").write_text(f"import os; os.mkdir({str(tmp_path / 'pth')!r})\n")
    python_env.probe(python_env.find_interpreter(project, str(env)), project)
    assert not (tmp_path / "pth").exists()


@posix
def test_tools_inside_the_project_are_not_used(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    tool = tmp_path / "bin" / "poetry"
    tool.parent.mkdir()
    tool.write_text("#!/bin/sh\n")
    tool.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tool.parent}{os.pathsep}bin{os.pathsep}.")
    assert python_env.which("poetry", tmp_path) is None


@posix
def test_shared_parent_directory_is_not_a_project(tmp_path: Path) -> None:
    shared = tmp_path / "shared"
    work = shared / "work"
    work.mkdir(parents=True)
    (shared / "pyproject.toml").write_text("")
    assert find_root(work) == shared
    shared.chmod(shared.stat().st_mode | stat.S_IWOTH)
    assert find_root(work) == work


def test_requirements_includes_stay_in_the_project(tmp_path: Path) -> None:
    root = tmp_path / "p"
    (root / "reqs").mkdir(parents=True)
    (tmp_path / "other.txt").write_text("outside==1.0\n")
    (root / "reqs" / "base.txt").write_text("inside==1.0\n")
    (root / "requirements.txt").write_text("-r ../other.txt\n-r /dev/zero\n-r reqs/base.txt\n")
    assert [e.name for e in python_locks.find_python_locks(root)] == ["inside"]


def test_nested_yaml_aliases_are_not_expanded(tmp_path: Path) -> None:
    lines = ["a0: &a0 [x, x, x, x, x, x, x, x, x, x]"]
    lines += [f"a{i}: &a{i} [{', '.join([f'*a{i - 1}'] * 10)}]" for i in range(1, 10)]
    (tmp_path / "pnpm-lock.yaml").write_text(
        "\n".join([*lines, "dependencies:", "  bad: {version: *a9}", "  good: {version: 1.2.3}"])
    )
    assert [(e.name, e.version) for e in node_locks.find_node_locks(tmp_path)] == [("good", "1.2.3")]


def test_node_package_is_named_after_its_folder(tmp_path: Path) -> None:
    for folder in ("left", "@scope/right"):
        d = tmp_path / "node_modules" / folder
        d.mkdir(parents=True)
        (d / "package.json").write_text('{"name": "react\\n\\nother", "version": "1.0.0"}')
    assert [d.name for d in node_locks.installed_node(tmp_path)] == ["@scope/right", "left"]


def test_cache_key_differs_per_install_location() -> None:
    def key(location: str) -> str:
        dist = InstalledDist(ecosystem="node", name="a", version="1", location=location, record_hash="same")
        return merge([dist], [])[0].content_hash

    assert key("/one") != key("/two") and key("/one") == key("/one")


@pytest.mark.parametrize("version", ["../../x", "1.0/../../x", "", "1.0\n", "/etc"])
def test_diff_rejects_versions_that_are_paths(version: str) -> None:
    with pytest.raises(fetch.FetchError):
        fetch.cached_python("demo", version)
    with pytest.raises(fetch.FetchError):
        fetch.cached_node("@scope/demo", version)


@pytest.mark.parametrize("url", ["http://pypi.org/x", "https://127.0.0.1/x"])
def test_redirects_are_checked_like_the_first_url(url: str) -> None:
    with pytest.raises(fetch.FetchError):
        fetch._SameHosts().redirect_request(None, None, 302, "", {}, url)


@posix
def test_install_refuses_links_out_of_the_project(tmp_path: Path) -> None:
    root, home = tmp_path / "p", tmp_path / "home"
    root.mkdir()
    home.mkdir()
    (root / ".codex").symlink_to(home)
    with pytest.raises(ValueError):
        installers.check_target(root / ".codex" / "config.toml", root)
    installers.check_target(root / ".mcp.json", root)


@posix
def test_python_version_file_does_not_pick_a_program(tmp_path: Path) -> None:
    exe = tmp_path / "tool"
    exe.write_text(f"#!/bin/sh\ntouch '{tmp_path}/started'\n")
    exe.chmod(0o755)
    (tmp_path / ".python-version").write_text(f"{exe}\n")
    (tmp_path / "uv.lock").write_text("version = 1\n")
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'x'\nversion = '0'\n")
    python_env.probe(python_env.find_interpreter(tmp_path), tmp_path)
    assert not (tmp_path / "started").exists()


def _node_package(root: Path, types: str, dts: str) -> PackageRef:
    pkg = root / "node_modules" / "demo"
    pkg.mkdir(parents=True)
    (pkg / "package.json").write_text(json.dumps({"name": "demo", "version": "1.0.0", "types": types}))
    (pkg / "index.d.ts").write_text(dts)
    return PackageRef(ecosystem="node", name="demo", installed_version="1.0.0", location=str(pkg))


def test_typescript_entries_stay_in_the_package(tmp_path: Path) -> None:
    (tmp_path / "outside.d.ts").write_text("export declare const outside: 'value';\n")
    surface = ts_bridge.extract_node(
        _node_package(tmp_path, "../../outside.d.ts", "export declare const ok: 1;\n")
    )
    assert [s.name for s in surface.symbols] == ["ok"]


def test_typescript_names_are_plain_text(tmp_path: Path) -> None:
    dts = """declare const a: 1;
declare function f(): void;
export { a as "line\\nbreak", a as ok, f as "(", f as g };
"""
    surface = ts_bridge.extract_node(_node_package(tmp_path, "index.d.ts", dts))
    names = {s.name for s in surface.symbols}
    assert {"ok", "g"} <= names
    assert not any("\n" in n for n in names)
