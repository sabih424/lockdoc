"""Cold extraction and warm lookup/search latency on the fixture projects.

Usage: .venv/bin/python eval/latency.py [--runs 200]
Writes eval/results/latency.json. Uses a throwaway cache directory.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures"

LOOKUPS = {
    "py_uv_project": [
        "pydantic.BaseModel.model_validate",
        "pydantic.Field",
        "pydantic.BaseModel.dict",
        "attrs.define",
        "acme_internal.Client.get",
    ],
    "node_npm_project": ["zod:z.string", "zod:z.object", "openai:OpenAI"],
}
SEARCHES = {
    "py_uv_project": [("validate json", "pydantic"), ("serializer", "pydantic")],
    "node_npm_project": [("object", "zod")],
}


def pct(xs: list[float], q: float) -> float:
    s = sorted(xs)
    return s[min(len(s) - 1, round(q * (len(s) - 1)))]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=200)
    args = ap.parse_args()
    os.environ["LOCKDOC_CACHE_DIR"] = tempfile.mkdtemp(prefix="lockdoc-latency-")
    from lockdoc.service import Workspace

    cold: dict[str, float] = {}
    lookup_ms: list[float] = []
    search_ms: list[float] = []
    for proj, paths in LOOKUPS.items():
        ws = Workspace(FIX / proj)
        for r in ws.refs:
            if r.direct and r.installed_version:
                s = ws.surface(r)
                cold[f"{r.ecosystem}:{r.name}=={r.version}"] = s.extract_seconds
        # Warm: a new Workspace per batch reads from SQLite, as a restarted server would.
        for i in range(args.runs):
            ws2 = Workspace(FIX / proj, store=ws.store)
            ws2._surfaces = {}  # force the SQLite path, not the in-process memo
            _ = ws2.refs
            p = paths[i % len(paths)]
            t = time.perf_counter()
            out = ws2.lookup(p)
            lookup_ms.append((time.perf_counter() - t) * 1000)
            assert "not found" not in out, out
        for i in range(max(20, args.runs // 4)):
            q, pkg = SEARCHES[proj][i % len(SEARCHES[proj])]
            t = time.perf_counter()
            ws.search(q, pkg, 10)
            search_ms.append((time.perf_counter() - t) * 1000)

    commit = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=False
    ).stdout.strip()
    result = {
        "date": time.strftime("%Y-%m-%d"),
        "commit": commit,
        "machine": f"{platform.system()} {platform.machine()}, Python {platform.python_version()}",
        "runs": args.runs,
        "cold_extract_seconds": cold,
        "warm_lookup_ms": {
            "p50": round(pct(lookup_ms, 0.5), 2),
            "p95": round(pct(lookup_ms, 0.95), 2),
            "n": len(lookup_ms),
        },
        "search_ms": {
            "p50": round(pct(search_ms, 0.5), 2),
            "p95": round(pct(search_ms, 0.95), 2),
            "n": len(search_ms),
        },
        "note": "warm lookup = new Workspace reading the SQLite cache (resolution of installed packages excluded), lookup + render",
    }
    out = ROOT / "eval" / "results" / "latency.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))
    print(f"mean lookup {statistics.mean(lookup_ms):.2f} ms", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
