"""Opt-in runtime fallback (--allow-import) for compiled modules with no stubs.

This imports third-party code, so it only runs when the user asks, and then:
in a separate interpreter process, with a 10 s timeout, a cleared
environment, an empty temp directory as cwd, and no network where Linux user
namespaces allow it (`unshare -rn`). Failures are reported, never cached as
success.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from lockdoc.extract.deprecations import clean
from lockdoc.models import PackageRef, PackageSurface, Symbol

TIMEOUT_S = 10
MAX_RUNTIME_SYMBOLS = 3000

SCRIPT = r"""
import importlib, inspect, json, sys
name = sys.argv[1]
out = []
mod = importlib.import_module(name)
names = getattr(mod, "__all__", None) or [n for n in dir(mod) if not n.startswith("_")]
for n in names[:3000]:
    try:
        obj = getattr(mod, n)
    except Exception:
        continue
    kind = "class" if inspect.isclass(obj) else "function" if callable(obj) else "attribute"
    try:
        sig = n + str(inspect.signature(obj)) if callable(obj) else None
    except (TypeError, ValueError):
        sig = None
    doc = (inspect.getdoc(obj) or "").strip().split("\n", 1)[0] if kind != "attribute" else ""
    out.append({"path": name + "." + n, "name": n, "kind": kind, "signature": sig, "doc": doc[:200]})
print(json.dumps(out))
"""


def _sandbox_prefix() -> list[str]:
    if sys.platform.startswith("linux") and shutil.which("unshare"):
        try:
            ok = (
                subprocess.run(
                    ["unshare", "-rn", "true"], capture_output=True, timeout=5, check=False
                ).returncode
                == 0
            )
        except (OSError, subprocess.TimeoutExpired):
            ok = False
        if ok:
            return ["unshare", "-rn"]
    return []


def runtime_symbols(interpreter: str, import_name: str) -> tuple[list[Symbol], str | None]:
    env = {
        "PATH": "/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "PYTHONNOUSERSITE": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "http_proxy": "http://127.0.0.1:9",
        "https_proxy": "http://127.0.0.1:9",
        "no_proxy": "",
    }
    with tempfile.TemporaryDirectory(prefix="lockdoc-rt-") as tmp:
        try:
            r = subprocess.run(
                [*_sandbox_prefix(), interpreter, "-c", SCRIPT, import_name],
                cwd=tmp,
                env=env,
                capture_output=True,
                text=True,
                timeout=TIMEOUT_S,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return [], f"runtime import of {import_name} timed out after {TIMEOUT_S}s"
        except OSError as exc:
            return [], f"runtime import of {import_name} failed: {exc}"
    if r.returncode != 0:
        return [], f"runtime import of {import_name} failed: {clean(r.stderr[-300:])}"
    try:
        rows = json.loads(r.stdout)
    except json.JSONDecodeError:
        return [], f"runtime import of {import_name} printed unexpected output"
    syms = [
        Symbol(
            path=x["path"],
            name=x["name"],
            kind=x["kind"],
            signature=x["signature"],
            doc=clean(x["doc"]) or None,
        )
        for x in rows[:MAX_RUNTIME_SYMBOLS]
    ]
    return syms, None


def merge_runtime(surface: PackageSurface, ref: PackageRef, interpreter: str, root: Path) -> PackageSurface:
    have = {s.path for s in surface.symbols}
    added: list[Symbol] = []
    errors = list(surface.errors)
    for name in ref.import_names or [ref.name.replace("-", "_")]:
        syms, err = runtime_symbols(interpreter, name)
        if err:
            errors.append(err)
        added += [s for s in syms if s.path not in have]
    if not added:
        return surface.model_copy(update={"errors": errors})
    return surface.model_copy(
        update={
            "symbols": surface.symbols + added,
            "errors": [*errors, f"{len(added)} symbols from runtime inspection (--allow-import)"],
            "extraction": "partial",
        }
    )
