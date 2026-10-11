from __future__ import annotations

import json
from pathlib import Path

import pytest

from lockdoc.models import InstalledDist, LockEntry
from lockdoc.resolve import node_locks, python_locks
from lockdoc.resolve.versions import merge

from conftest import FIXTURES


def by_name(entries: list[LockEntry]) -> dict[str, LockEntry]:
    return {e.name: e for e in entries}


def needs_file(path: Path) -> pytest.MarkDecorator:
    return pytest.mark.skipif(
        not path.exists(), reason=f"{path.name} not generated yet (tests/fixtures/build.py --lock)"
    )


# ---------- Python


@needs_file(FIXTURES / "py_uv_project" / "uv.lock")
def test_uv_lock() -> None:
    root = FIXTURES / "py_uv_project"
    e = by_name(python_locks.find_python_locks(root))
    assert e["pydantic"].version == "2.13.5" and e["pydantic"].direct
    assert e["attrs"].direct
    assert "pydantic-core" in e and not e["pydantic-core"].direct
    assert e["acme-internal"].version == "2.1.0"
    assert e["pydantic"].lockfile == "uv.lock"


@needs_file(FIXTURES / "py_poetry_project" / "poetry.lock")
def test_poetry_lock() -> None:
    e = by_name(python_locks.find_python_locks(FIXTURES / "py_poetry_project"))
    assert e["requests"].version == "2.34.2" and e["requests"].direct
    assert "urllib3" in e and not e["urllib3"].direct


@needs_file(FIXTURES / "py_pipenv_project" / "Pipfile.lock")
def test_pipfile_lock() -> None:
    e = by_name(python_locks.find_python_locks(FIXTURES / "py_pipenv_project"))
    assert e["packaging"].version == "26.3" and e["packaging"].direct


def test_requirements_pins_includes_and_ranges() -> None:
    e = by_name(python_locks.find_python_locks(FIXTURES / "py_requirements_project"))
    assert e["attrs"].version == "25.3.0"
    assert e["packaging"].version == "26.3"  # via -r requirements-dev.txt
    assert "pytest" not in e  # a range is not a pin


def test_requirements_extras_markers_and_name_normalisation(tmp_path: Path) -> None:
    (tmp_path / "requirements.txt").write_text(
        "Typing_Extensions[foo]==4.12.2 ; python_version < '3.13'\nrequests===2.0\n"
    )
    e = by_name(python_locks.find_python_locks(tmp_path))
    assert e["typing-extensions"].version == "4.12.2"
    assert e["requests"].version == "2.0"


# ---------- Node


@needs_file(FIXTURES / "node_npm_project" / "package-lock.json")
def test_package_lock_v3() -> None:
    root = FIXTURES / "node_npm_project"
    e = by_name(node_locks.find_node_locks(root))
    assert e["zod"].version == "4.6.5" and e["zod"].direct
    assert e["openai"].version == "7.27.0"
    assert e["zod"].integrity and e["zod"].integrity.startswith("sha512-")


def test_package_lock_v1(tmp_path: Path) -> None:
    (tmp_path / "package.json").write_text(json.dumps({"dependencies": {"left-pad": "^1.3.0"}}))
    (tmp_path / "package-lock.json").write_text(
        json.dumps(
            {
                "lockfileVersion": 1,
                "dependencies": {"left-pad": {"version": "1.3.0", "integrity": "sha512-x"}},
            }
        )
    )
    e = by_name(node_locks.find_node_locks(tmp_path))
    assert e["left-pad"].version == "1.3.0" and e["left-pad"].direct


def test_package_lock_ignores_nested_copies(tmp_path: Path) -> None:
    lock = {
        "lockfileVersion": 3,
        "packages": {
            "": {"dependencies": {"a": "1"}},
            "node_modules/a": {"version": "1.0.0"},
            "node_modules/b/node_modules/a": {"version": "0.9.0"},
        },
    }
    (tmp_path / "package-lock.json").write_text(json.dumps(lock))
    assert by_name(node_locks.find_node_locks(tmp_path))["a"].version == "1.0.0"


@needs_file(FIXTURES / "node_pnpm_project" / "pnpm-lock.yaml")
def test_pnpm_lock() -> None:
    e = by_name(node_locks.find_node_locks(FIXTURES / "node_pnpm_project"))
    assert e["next"].version == "15.5.27" and e["next"].direct
    assert e["@types/react"].direct


def test_pnpm_v6_keys_and_peer_suffixes(tmp_path: Path) -> None:
    (tmp_path / "pnpm-lock.yaml").write_text(
        "lockfileVersion: '6.0'\ndependencies:\n  react-dom:\n    specifier: ^18\n    version: 18.2.0(react@18.2.0)\n"
        "packages:\n  /react@18.2.0:\n    resolution: {integrity: sha512-x}\n  /@scope/pkg@1.0.0:\n    resolution: {integrity: sha512-y}\n"
    )
    e = by_name(node_locks.find_node_locks(tmp_path))
    assert e["react-dom"].version == "18.2.0" and e["react-dom"].direct
    assert e["react"].version == "18.2.0"
    assert e["@scope/pkg"].version == "1.0.0"


@needs_file(FIXTURES / "node_yarn_project" / "yarn.lock")
def test_yarn_v1() -> None:
    e = by_name(node_locks.find_node_locks(FIXTURES / "node_yarn_project"))
    assert e["zod"].version == "3.25.76" and e["zod"].direct


def test_yarn_berry(tmp_path: Path) -> None:
    (tmp_path / "package.json").write_text(json.dumps({"dependencies": {"zod": "^3"}}))
    (tmp_path / "yarn.lock").write_text(
        '__metadata:\n  version: 8\n  cacheKey: 10c0\n\n"zod@npm:^3":\n  version: 3.25.76\n  resolution: "zod@npm:3.25.76"\n  checksum: 10c0/abc\n  languageName: node\n  linkType: hard\n\n'
        '"root@workspace:.":\n  version: 0.0.0-use.local\n  resolution: "root@workspace:."\n'
    )
    e = by_name(node_locks.find_node_locks(tmp_path))
    assert e["zod"].version == "3.25.76" and e["zod"].direct
    assert "root" not in e


def test_yarn_v1_scoped_and_multi_range(tmp_path: Path) -> None:
    (tmp_path / "yarn.lock").write_text(
        '# yarn lockfile v1\n\n"@babel/core@^7.0.0", "@babel/core@^7.1.0":\n  version "7.24.0"\n  integrity sha512-q\n\nzod@^3.0.0:\n  version "3.22.0"\n'
    )
    e = by_name(node_locks.find_node_locks(tmp_path))
    assert e["@babel/core"].version == "7.24.0" and e["@babel/core"].integrity == "sha512-q"
    assert e["zod"].version == "3.22.0"


# ---------- merge


def test_merge_installed_wins_and_flags_mismatch() -> None:
    installed = [
        InstalledDist(
            ecosystem="python", name="attrs", version="25.4.0", location="/x", import_names=["attr", "attrs"]
        )
    ]
    locked = [
        LockEntry(
            ecosystem="python", name="attrs", version="25.3.0", lockfile="requirements.txt", direct=True
        )
    ]
    (ref,) = merge(installed, locked)
    assert ref.version == "25.4.0" and ref.mismatch and ref.direct
    assert ref.source == "installed; lockfile says 25.3.0"


def test_merge_lockfile_only_and_installed_only() -> None:
    refs = merge(
        [InstalledDist(ecosystem="node", name="b", version="2.0.0", location="/b")],
        [LockEntry(ecosystem="node", name="a", version="1.0.0", lockfile="package-lock.json")],
    )
    a, b = refs
    assert a.installed_version is None and a.source == "lockfile only; not installed"
    assert b.lockfile_version is None and not b.mismatch
