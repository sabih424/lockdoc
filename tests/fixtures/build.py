"""Create the fixture projects' environments (and, with --lock, their lockfiles).

Usage, from the repo root:
    .venv/bin/python tests/fixtures/build.py            # install envs from the committed lockfiles
    .venv/bin/python tests/fixtures/build.py --lock     # regenerate lockfiles with the real tools first
    .venv/bin/python tests/fixtures/build.py --only node_npm_project

Needs network, uv, and Node (npx). Lockfiles are committed; .venv/ and
node_modules/ are not. Every lockfile here is produced by the tool that owns
the format, never written by hand.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent

POETRY = "poetry==2.5.1"
PIPENV = "pipenv==2026.8.0"
PNPM = "pnpm@12.9.0"
YARN = "yarn@1.22.22"


def sh(cmd: list[str], cwd: Path, env: dict[str, str] | None = None) -> None:
    print(f"  $ {' '.join(cmd)}   (in {cwd.name})", flush=True)
    subprocess.run(cmd, cwd=cwd, check=True, env={**os.environ, **(env or {})})


def py_uv(d: Path, lock: bool) -> None:
    if lock or not (d / "uv.lock").exists():
        sh(["uv", "lock", "--python", "3.12"], d)
    sh(["uv", "sync", "--frozen", "--python", "3.12", "--no-install-project"], d)


def py_poetry(d: Path, lock: bool) -> None:
    if lock or not (d / "poetry.lock").exists():
        sh(["uvx", "--from", POETRY, "poetry", "lock"], d)
    sh(["uv", "venv", "--python", "3.12", ".venv"], d)
    sh(["uv", "pip", "install", "--python", ".venv/bin/python", "requests==2.34.2"], d)


def py_requirements(d: Path, lock: bool) -> None:
    sh(["uv", "venv", "--python", "3.12", ".venv"], d)
    # attrs deliberately differs from the pin in requirements.txt (25.3.0): the mismatch case.
    sh(["uv", "pip", "install", "--python", ".venv/bin/python", "attrs==25.4.0", "packaging==26.3"], d)


def py_pipenv(d: Path, lock: bool) -> None:
    if lock or not (d / "Pipfile.lock").exists():
        sh(
            ["uvx", "--python", "3.12", "--from", PIPENV, "pipenv", "lock"],
            d,
            {"PIPENV_VENV_IN_PROJECT": "1", "PIPENV_IGNORE_VIRTUALENVS": "1"},
        )
        shutil.rmtree(d / ".venv", ignore_errors=True)  # lockfile-only fixture


def node_npm(d: Path, lock: bool) -> None:
    if lock or not (d / "package-lock.json").exists():
        sh(["npm", "install", "--no-audit", "--no-fund"], d)
    else:
        sh(["npm", "ci", "--no-audit", "--no-fund"], d)


def node_pnpm(d: Path, lock: bool) -> None:
    frozen = [] if lock or not (d / "pnpm-lock.yaml").exists() else ["--frozen-lockfile"]
    sh(["npx", "-y", PNPM, "install", *frozen], d)


def node_yarn(d: Path, lock: bool) -> None:
    frozen = [] if lock or not (d / "yarn.lock").exists() else ["--frozen-lockfile"]
    sh(["npx", "-y", YARN, "install", "--non-interactive", *frozen], d)


FIXTURES = {
    "py_uv_project": py_uv,
    "py_poetry_project": py_poetry,
    "py_requirements_project": py_requirements,
    "py_pipenv_project": py_pipenv,
    "node_npm_project": node_npm,
    "node_pnpm_project": node_pnpm,
    "node_yarn_project": node_yarn,
    "monorepo": node_npm,
}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--lock", action="store_true", help="regenerate lockfiles")
    ap.add_argument("--only", action="append", default=[])
    args = ap.parse_args()
    for name, fn in FIXTURES.items():
        if args.only and name not in args.only:
            continue
        print(f"{name}:", flush=True)
        fn(HERE / name, args.lock)
    return 0


if __name__ == "__main__":
    sys.exit(main())
