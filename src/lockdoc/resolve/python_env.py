"""Find the project's Python environment and list what is installed in it.

Metadata is read by lockdoc's own process (importlib.metadata over the
environment's site-packages). An interpreter inside the project directory is
never run: it belongs to whoever wrote the project. One outside it is only
asked where its site-packages is, with `-I -S`, so no .pth file or
sitecustomize runs either.
"""

from __future__ import annotations

import hashlib
import importlib.metadata as md
import json
import os
import re
import shutil
import subprocess
import sys
import sysconfig
from collections.abc import Iterable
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


def which(name: str, root: Path) -> str | None:
    """shutil.which, minus relative PATH entries, the current directory and the project itself."""
    dirs = [
        d
        for d in os.environ.get("PATH", "").split(os.pathsep)
        if d and Path(d).is_absolute() and not _inside(Path(d), root)
    ]
    found = shutil.which(name, path=os.pathsep.join(dirs))
    # Windows also looks in the current directory, whatever `path` says.
    if found is None or not Path(found).is_absolute() or _inside(Path(found).parent, root):
        return None
    return found


def _inside(path: Path, root: Path) -> bool:
    return path.absolute().is_relative_to(root.absolute()) or path.resolve().is_relative_to(root.resolve())


def _run(argv: list[str], cwd: Path, timeout: float = 20) -> str | None:
    try:
        r = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def find_interpreter(root: Path, explicit: str | None = None) -> Interpreter:
    """Order: --python, VIRTUAL_ENV, .venv/ (also uv's project env), poetry env, conda, system python3."""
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
    if (root / "poetry.lock").exists() and (poetry := which("poetry", root)):
        out = _run([poetry, "env", "info", "-p"], root)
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
    system = which("python3", root) or which("python", root) or sys.executable
    return Interpreter(
        path=system,
        source="system",
        warning="no virtual environment found; using the system interpreter, which may not match the project",
    )


# Runs in an interpreter outside the project, with -I -S: standard library only, no site-packages, no .pth files.
LOCATE = r"""
import json, site, sys, sysconfig
paths = sysconfig.get_paths()
print(json.dumps({
    "version": sys.version.split()[0],
    "stdlib": [paths["stdlib"], paths["platstdlib"]],
    "site": site.getsitepackages() + [paths["purelib"], paths["platlib"]],
}))
"""


def _venv_site(venv: Path) -> list[str]:
    return [
        str(p)
        for p in (*sorted(venv.glob("lib*/python3*/site-packages")), venv / "Lib" / "site-packages")
        if p.is_dir()
    ]


def _venv_version(venv: Path, site: list[str]) -> str:
    cfg = venv / "pyvenv.cfg"
    if cfg.is_file():
        m = re.search(
            r"^version(?:_info)?\s*=\s*(\d+\.\d+(?:\.\d+)?)",
            cfg.read_text(encoding="utf-8", errors="replace"),
            re.M,
        )
        if m:
            return m.group(1)
    m = re.search(r"python(3\.\d+)", site[0]) if site else None
    return m.group(1) if m else "unknown"


def _with_pth(site: Iterable[str]) -> list[str]:
    """site dirs plus the plain directories their .pth files add (editable installs). `import` lines are skipped."""
    out: list[str] = []
    for d in site:
        if d in out or not Path(d).is_dir():
            continue
        out.append(d)
        for pth in sorted(Path(d).glob("*.pth")):
            try:
                lines = pth.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            for line in lines:
                line = line.strip()
                if not line or line.startswith(("#", "import ", "import\t")):
                    continue
                extra = str((Path(d) / line).resolve())
                if extra not in out and Path(extra).is_dir():
                    out.append(extra)
    return out


def _dist(d: md.Distribution) -> InstalledDist | None:
    name = d.metadata["Name"]
    if not name or not d.version:
        return None
    tops = {t.strip() for t in (d.read_text("top_level.txt") or "").splitlines() if t.strip()}
    record = d.read_text("RECORD") or ""
    paths = [line.split(",")[0] for line in record.splitlines()]
    has_init = {
        p.split("/")[0]
        for p in paths
        if p.count("/") == 1 and p.rsplit("/", 1)[1] in ("__init__.py", "__init__.pyi")
    }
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
    return InstalledDist(
        ecosystem="python",
        name=normalize_name(name),
        version=d.version,
        location=str(d.locate_file("")),
        import_names=sorted(t for t in tops if all(x.isidentifier() for x in t.split("."))),
        record_hash=short_hash(record) if record else "",
    )


def probe(interp: Interpreter, root: Path, timeout: float = 30) -> ProbeResult:
    exe = Path(interp.path)
    venv = exe.parent.parent
    if (venv / "pyvenv.cfg").is_file() or _inside(exe.parent, root):
        site = _venv_site(venv)
        if not site:
            raise EnvError(f"no site-packages in {venv}")
        version = _venv_version(venv, site)
        stdlib = [sysconfig.get_path("stdlib"), sysconfig.get_path("platstdlib")]
    else:
        try:
            r = subprocess.run(
                [interp.path, "-I", "-S", "-c", LOCATE],
                cwd=exe.parent,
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
        version, stdlib, site = data["version"], data["stdlib"], data["site"]
    paths = _with_pth(site)
    dists: dict[str, InstalledDist] = {}
    for d in md.distributions(path=paths):
        found = _dist(d)
        if found is not None:
            dists.setdefault(found.name, found)
    return ProbeResult(
        interpreter=interp,
        version=version,
        sys_path=list(dict.fromkeys([*stdlib, *paths])),
        dists=list(dists.values()),
    )


def site_paths(result: ProbeResult) -> list[str]:
    """sys.path entries that hold installed packages (site-packages and editable roots)."""
    return [p for p in result.sys_path if Path(p).is_dir() and not p.endswith(".zip")]


def short_hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]
