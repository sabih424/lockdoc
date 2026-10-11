"""Find the project's Python interpreter and list what is installed in it.

The probe runs in that interpreter as a subprocess and only reads
distribution metadata (importlib.metadata). It imports no user package.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from pydantic import BaseModel

from lockdoc.models import InstalledDist, normalize_name


class Interpreter(BaseModel):
    path: str
    source: str
    warning: str | None = None


class ProbeResult(BaseModel):
    interpreter: Interpreter
    version: str
    sys_path: list[str]
    dists: list[InstalledDist]


class EnvError(Exception):
    pass


def _venv_python(venv: Path) -> Path | None:
    for rel in ("bin/python", "bin/python3", "Scripts/python.exe"):
        p = venv / rel
        if p.exists():
            return p
    return None


def _run(argv: list[str], cwd: Path, timeout: float = 20) -> str | None:
    try:
        r = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def find_interpreter(root: Path, explicit: str | None = None) -> Interpreter:
    """Order: --python, VIRTUAL_ENV, .venv/, uv project env, poetry env, conda, system python3."""
    if explicit:
        p = Path(explicit)
        if p.is_dir():
            found = _venv_python(p)
            if found is None:
                raise EnvError(f"--python {explicit}: no interpreter in that directory")
            p = found
        if not p.exists():
            raise EnvError(f"--python {explicit}: not found")
        return Interpreter(path=str(p), source="--python")
    if venv := os.environ.get("VIRTUAL_ENV"):
        found = _venv_python(Path(venv))
        if found and Path(venv).resolve().is_relative_to(root.resolve()):
            return Interpreter(path=str(found), source="VIRTUAL_ENV")
    for name in (".venv", "venv"):
        found = _venv_python(root / name)
        if found:
            return Interpreter(path=str(found), source=f"{name}/")
    if (root / "uv.lock").exists() and shutil.which("uv"):
        out = _run(["uv", "python", "find", "--project", str(root)], root)
        if out and Path(out).exists():
            return Interpreter(path=out, source="uv")
    if (root / "poetry.lock").exists() and shutil.which("poetry"):
        out = _run(["poetry", "env", "info", "-p"], root)
        if out:
            found = _venv_python(Path(out))
            if found:
                return Interpreter(path=str(found), source="poetry")
    if conda := os.environ.get("CONDA_PREFIX"):
        found = _venv_python(Path(conda)) or (
            Path(conda) / "python.exe" if (Path(conda) / "python.exe").exists() else None
        )
        if found:
            return Interpreter(path=str(found), source="conda")
    system = shutil.which("python3") or shutil.which("python") or sys.executable
    return Interpreter(
        path=system,
        source="system",
        warning="no virtual environment found; using the system interpreter, which may not match the project",
    )


# Runs inside the target interpreter. Standard library only, imports nothing from site-packages.
PROBE = r"""
import json, sys, importlib.metadata as md, hashlib
out = {"version": sys.version.split()[0], "sys_path": [p for p in sys.path if p], "dists": []}
seen = set()
for d in md.distributions():
    name = d.metadata["Name"]
    if not name or name.lower() in seen:
        continue
    seen.add(name.lower())
    tops = set()
    tl = d.read_text("top_level.txt")
    if tl:
        tops.update(t.strip() for t in tl.splitlines() if t.strip())
    record = d.read_text("RECORD") or ""
    paths = [line.split(",")[0] for line in record.splitlines()]
    has_init = {p.split("/")[0] for p in paths if p.count("/") == 1 and p.rsplit("/", 1)[1] in ("__init__.py", "__init__.pyi")}
    namespaces = set()
    for path in paths:
        parts = path.split("/")
        first = parts[0]
        if not first or first.endswith((".dist-info", ".data")) or first in ("..", "__pycache__", "bin"):
            continue
        if len(parts) > 1 and first not in has_init and not first.endswith("-stubs"):
            # Namespace package (google/protobuf/...): the import name is one level down.
            namespaces.add(first)
            second = parts[1]
            if second != "__pycache__" and (len(parts) > 2 or second.endswith((".py", ".pyi"))):
                tops.add(first + "." + second.split(".")[0])
        elif len(parts) > 1:
            tops.add(first)
        elif path.endswith((".py", ".pyi")):
            tops.add(first.rsplit(".", 1)[0])
    tops -= namespaces
    loc = str(d.locate_file("")) if hasattr(d, "locate_file") else ""
    out["dists"].append({
        "name": name,
        "version": d.version,
        "location": loc,
        "import_names": sorted(t for t in tops if all(x.isidentifier() for x in t.split("."))),
        "record_hash": hashlib.sha256(record.encode()).hexdigest()[:16] if record else "",
    })
print(json.dumps(out))
"""


def probe(interp: Interpreter, root: Path, timeout: float = 30) -> ProbeResult:
    # -I: isolated (no user site, no PYTHON* env, cwd not on sys.path), so nothing in the project is imported.
    try:
        r = subprocess.run(
            [interp.path, "-I", "-c", PROBE],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            env={"PATH": os.environ.get("PATH", ""), "LANG": "C.UTF-8"},
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise EnvError(f"could not run {interp.path}: {exc}") from exc
    if r.returncode != 0:
        raise EnvError(f"probe failed in {interp.path}: {r.stderr.strip()[-400:]}")
    data = json.loads(r.stdout)
    dists = [
        InstalledDist(
            ecosystem="python",
            name=normalize_name(d["name"]),
            version=d["version"],
            location=d["location"],
            import_names=d["import_names"],
            record_hash=d["record_hash"],
        )
        for d in data["dists"]
    ]
    return ProbeResult(interpreter=interp, version=data["version"], sys_path=data["sys_path"], dists=dists)


def site_paths(result: ProbeResult) -> list[str]:
    """sys.path entries that hold installed packages (site-packages and editable roots)."""
    return [p for p in result.sys_path if Path(p).is_dir() and not p.endswith(".zip")]


def short_hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]
