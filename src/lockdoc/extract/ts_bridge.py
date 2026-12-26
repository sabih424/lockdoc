"""Run the Node sidecar (TypeScript compiler API) and turn its output into a PackageSurface."""

from __future__ import annotations

import json
import os
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from lockdoc.extract.deprecations import from_jsdoc
from lockdoc.models import Extraction, PackageRef, PackageSurface, Param, Symbol
from lockdoc.resolve.python_env import which

PROTOCOL = 1
TIMEOUT_S = 120


class SidecarError(Exception):
    pass


def sidecar_path() -> Path:
    here = Path(__file__).resolve().parent.parent
    for cand in (
        here / "_sidecar" / "index.js",  # installed wheel (CommonJS bundle + lib.*.d.ts)
        here.parent.parent / "ts-sidecar" / "dist" / "index.js",  # source checkout
    ):
        if cand.exists():
            return cand
    raise SidecarError(
        "TypeScript sidecar not found: reinstall lockdoc with Node 20+ and npm on PATH, "
        "or in a checkout run `npm --prefix ts-sidecar ci && npm --prefix ts-sidecar run build`"
    )


def node_binary() -> str:
    node = os.environ.get("LOCKDOC_NODE") or which("node", Path.cwd())
    if not node:
        raise SidecarError("node not found on PATH (set LOCKDOC_NODE); TypeScript packages need Node 20+")
    return node


class Sidecar:
    """One long-lived node process; requests are serialised."""

    _instance: Sidecar | None = None
    _lock = threading.Lock()

    def __init__(self) -> None:
        self.proc = subprocess.Popen(
            [node_binary(), str(sidecar_path())],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            bufsize=1,
        )
        self.next_id = 0
        hello = self.request({"op": "hello"})
        if hello.get("protocol") != PROTOCOL:
            raise SidecarError(f"sidecar protocol {hello.get('protocol')} != {PROTOCOL}")
        self.typescript = str(hello.get("typescript"))

    @classmethod
    def get(cls) -> Sidecar:
        with cls._lock:
            if cls._instance is None or cls._instance.proc.poll() is not None:
                cls._instance = Sidecar()
            return cls._instance

    def request(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.next_id += 1
        payload = {**payload, "id": self.next_id}
        assert self.proc.stdin and self.proc.stdout
        self.proc.stdin.write(json.dumps(payload) + "\n")
        self.proc.stdin.flush()
        result: list[str] = []

        def read() -> None:
            assert self.proc.stdout
            result.append(self.proc.stdout.readline())

        t = threading.Thread(target=read, daemon=True)
        t.start()
        t.join(TIMEOUT_S)
        if not result or not result[0]:
            self.proc.kill()
            raise SidecarError(f"sidecar gave no answer within {TIMEOUT_S}s")
        resp: dict[str, Any] = json.loads(result[0])
        if resp.get("id") != self.next_id:
            raise SidecarError("sidecar answered out of order")
        if not resp.get("ok"):
            raise SidecarError(str(resp.get("error")))
        return resp


def _symbol(raw: dict[str, Any]) -> Symbol:
    dep = raw.get("deprecation")
    return Symbol(
        path=raw["path"],
        name=raw["name"],
        kind=raw["kind"],
        signature=raw.get("signature"),
        params=[Param(**p) for p in raw.get("params", [])],
        returns=raw.get("returns"),
        doc=raw.get("doc"),
        deprecation=from_jsdoc(dep.get("message")) if dep else None,
        file=raw.get("file"),
        line=raw.get("line"),
        canonical=raw.get("canonical"),
    )


def extract_node(ref: PackageRef, root: Path | None = None) -> PackageSurface:
    started = time.perf_counter()
    if not ref.location:
        return PackageSurface(
            ecosystem="node",
            name=ref.name,
            version=ref.version or "unknown",
            extraction="failed",
            errors=["not installed in node_modules"],
        )
    pkg_dir = Path(ref.location)
    types_roots = [str(p) for p in pkg_dir.parents if p.name == "node_modules"][:1]
    if root is not None:
        types_roots.append(str(root / "node_modules"))
    try:
        resp = Sidecar.get().request(
            {"op": "extract", "package_dir": str(pkg_dir), "name": ref.name, "types_roots": types_roots}
        )
    except SidecarError as exc:
        return PackageSurface(
            ecosystem="node",
            name=ref.name,
            version=ref.version or "unknown",
            extraction="failed",
            errors=[str(exc)],
            extract_seconds=round(time.perf_counter() - started, 3),
            content_hash=ref.content_hash,
        )
    symbols = [_symbol(s) for s in resp.get("symbols", [])]
    errors = [str(e) for e in resp.get("errors", [])]
    # Ambient-only entry points (`vite/client` declares globals) have no exports to miss.
    real_errors = [e for e in errors if "global declarations only" not in e]
    extraction: Extraction = "failed" if not symbols else ("partial" if real_errors else "full")
    return PackageSurface(
        ecosystem="node",
        name=ref.name,
        version=ref.version or "unknown",
        extraction=extraction,
        symbols=symbols,
        errors=errors,
        extract_seconds=round(time.perf_counter() - started, 3),
        content_hash=ref.content_hash,
    )
