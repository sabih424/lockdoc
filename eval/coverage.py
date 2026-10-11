"""Extraction coverage over popular packages (SPEC section 8.1).

Usage:
    .venv/bin/python eval/coverage.py pypi --top 100
    .venv/bin/python eval/coverage.py npm --top 50

PyPI: the top-N list by 30-day downloads from hugovk/top-pypi-packages,
each installed with `uv pip install --no-deps` into a scratch venv (static
analysis doesn't need dependencies; this also avoids resolver conflicts).
Packages that can't be installed on this platform are reported, not counted.

npm: there is no official "top packages" list, so a candidate list of widely
used packages is ranked by real last-month downloads (api.npmjs.org) and the
top N are installed with --ignore-scripts. A package without bundled types
also gets its @types/<name> package when one exists, as a TS project would.

Writes eval/results/coverage-<registry>.json.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORK = ROOT / "eval" / ".work"
RESULTS = ROOT / "eval" / "results"
TOP_PYPI = "https://hugovk.github.io/top-pypi-packages/top-pypi-packages.min.json"

NPM_CANDIDATES = [
    "react",
    "react-dom",
    "next",
    "vue",
    "svelte",
    "@angular/core",
    "express",
    "koa",
    "fastify",
    "hono",
    "axios",
    "node-fetch",
    "undici",
    "zod",
    "yup",
    "joi",
    "ajv",
    "lodash",
    "lodash-es",
    "underscore",
    "ramda",
    "date-fns",
    "dayjs",
    "moment",
    "luxon",
    "uuid",
    "nanoid",
    "chalk",
    "commander",
    "yargs",
    "inquirer",
    "ora",
    "debug",
    "dotenv",
    "cross-env",
    "rimraf",
    "glob",
    "minimatch",
    "fast-glob",
    "chokidar",
    "fs-extra",
    "semver",
    "ws",
    "socket.io",
    "socket.io-client",
    "typescript",
    "eslint",
    "prettier",
    "jest",
    "vitest",
    "mocha",
    "chai",
    "sinon",
    "webpack",
    "vite",
    "rollup",
    "esbuild",
    "@babel/core",
    "postcss",
    "tailwindcss",
    "autoprefixer",
    "redux",
    "@reduxjs/toolkit",
    "react-redux",
    "zustand",
    "mobx",
    "rxjs",
    "immer",
    "graphql",
    "@apollo/client",
    "openai",
    "@anthropic-ai/sdk",
    "langchain",
    "mongoose",
    "sequelize",
    "prisma",
    "@prisma/client",
    "pg",
    "mysql2",
    "redis",
    "ioredis",
    "knex",
    "typeorm",
    "jsonwebtoken",
    "bcrypt",
    "bcryptjs",
    "passport",
    "cors",
    "body-parser",
    "cookie-parser",
    "helmet",
    "morgan",
    "winston",
    "pino",
    "classnames",
    "clsx",
    "@tanstack/react-query",
    "swr",
    "formik",
    "react-hook-form",
    "styled-components",
    "@emotion/react",
    "three",
    "d3",
    "chart.js",
    "marked",
    "sharp",
    "jsdom",
    "cheerio",
    "puppeteer",
    "playwright",
    "yaml",
    "js-yaml",
    "qs",
    "query-string",
]


def get_json(url: str) -> object:
    with urllib.request.urlopen(
        urllib.request.Request(url, headers={"User-Agent": "lockdoc-eval"}), timeout=60
    ) as r:
        return json.loads(r.read())


def summarize(rows: list[dict[str, object]]) -> dict[str, object]:
    done = [r for r in rows if r["status"] in ("full", "partial", "failed")]
    n = len(done)
    secs = [float(r["seconds"]) for r in done]  # type: ignore[arg-type]

    def share(s: str) -> float:
        return round(100 * sum(r["status"] == s for r in done) / n, 1) if n else 0.0

    return {
        "extracted": n,
        "not_installable": sum(r["status"] == "install_failed" for r in rows),
        "full_pct": share("full"),
        "partial_pct": share("partial"),
        "failed_pct": share("failed"),
        "cold_extract_p50_s": round(statistics.median(secs), 3) if secs else None,
        "cold_extract_p95_s": round(sorted(secs)[int(0.95 * (len(secs) - 1))], 3) if secs else None,
    }


def pypi(top: int) -> dict[str, object]:
    data = get_json(TOP_PYPI)
    names = [r["project"] for r in data["rows"]][:top]  # type: ignore[index]
    venv = WORK / "cov-pypi"
    shutil.rmtree(venv, ignore_errors=True)
    subprocess.run(["uv", "venv", "-q", "--python", "3.12", str(venv)], check=True)
    py = str(venv / "bin" / "python")
    installed: set[str] = set()
    for name in names:
        r = subprocess.run(
            ["uv", "pip", "install", "-q", "--python", py, "--no-deps", name],
            capture_output=True,
            text=True,
            check=False,
        )
        if r.returncode == 0:
            installed.add(name)
    os.environ["LOCKDOC_CACHE_DIR"] = tempfile.mkdtemp(prefix="lockdoc-cov-")
    from lockdoc.extract.python_griffe import extract_python
    from lockdoc.models import normalize_name
    from lockdoc.resolve.python_env import Interpreter, probe, site_paths

    pr = probe(Interpreter(path=py, source="eval"), ROOT)
    dists = {d.name: d for d in pr.dists}
    rows: list[dict[str, object]] = []
    for name in names:
        norm = normalize_name(name)
        if name not in installed or norm not in dists:
            rows.append({"name": name, "status": "install_failed"})
            continue
        d = dists[norm]
        from lockdoc.models import PackageRef

        ref = PackageRef(
            ecosystem="python",
            name=d.name,
            installed_version=d.version,
            location=d.location,
            import_names=d.import_names,
        )
        t = time.perf_counter()
        s = extract_python(ref, site_paths(pr))
        rows.append(
            {
                "name": name,
                "version": d.version,
                "status": s.extraction,
                "symbols": len(s.symbols),
                "seconds": round(time.perf_counter() - t, 3),
                "errors": s.errors[:3],
            }
        )
        print(f"{name:30} {s.extraction:8} {len(s.symbols):6} {rows[-1]['seconds']}s", flush=True)
    return {
        "registry": "pypi",
        "source": TOP_PYPI,
        "list_last_update": data.get("last_update"),
        "top": top,
        "rows": rows,
    }  # type: ignore[union-attr]


def npm(top: int) -> dict[str, object]:
    downloads: dict[str, int] = {}
    unscoped = [c for c in NPM_CANDIDATES if not c.startswith("@")]
    for i in range(0, len(unscoped), 100):
        batch = get_json(
            "https://api.npmjs.org/downloads/point/last-month/" + ",".join(unscoped[i : i + 100])
        )
        for name, info in batch.items():  # type: ignore[union-attr]
            if info:
                downloads[name] = int(info["downloads"])
    for c in NPM_CANDIDATES:
        if c.startswith("@"):
            info = get_json(f"https://api.npmjs.org/downloads/point/last-month/{c}")
            downloads[c] = int(info["downloads"])  # type: ignore[index]
    ranked = sorted(downloads, key=lambda n: -downloads[n])[:top]
    proj = WORK / "cov-npm"
    shutil.rmtree(proj, ignore_errors=True)
    proj.mkdir(parents=True)
    (proj / "package.json").write_text(json.dumps({"name": "cov", "private": True}))
    rows: list[dict[str, object]] = []
    os.environ["LOCKDOC_CACHE_DIR"] = tempfile.mkdtemp(prefix="lockdoc-cov-")
    from lockdoc.extract.ts_bridge import extract_node
    from lockdoc.models import PackageRef

    for name in ranked:
        r = subprocess.run(
            ["npm", "install", "--ignore-scripts", "--no-audit", "--no-fund", "--legacy-peer-deps", name],
            cwd=proj,
            capture_output=True,
            text=True,
            check=False,
        )
        pkg_dir = proj / "node_modules" / name
        if r.returncode != 0 or not (pkg_dir / "package.json").exists():
            rows.append({"name": name, "downloads": downloads[name], "status": "install_failed"})
            continue
        meta = json.loads((pkg_dir / "package.json").read_text())
        ref = PackageRef(
            ecosystem="node", name=name, installed_version=meta["version"], location=str(pkg_dir)
        )
        s = extract_node(ref)
        types_pkg = None
        if s.extraction == "failed" and any("no type declarations" in e for e in s.errors):
            types_pkg = "@types/" + (name[1:].replace("/", "__") if name.startswith("@") else name)
            subprocess.run(
                [
                    "npm",
                    "install",
                    "--ignore-scripts",
                    "--no-audit",
                    "--no-fund",
                    "--legacy-peer-deps",
                    types_pkg,
                ],
                cwd=proj,
                capture_output=True,
                check=False,
            )
            s = extract_node(ref, proj)
        rows.append(
            {
                "name": name,
                "version": meta["version"],
                "downloads": downloads[name],
                "status": s.extraction,
                "symbols": len(s.symbols),
                "seconds": s.extract_seconds,
                "types_from": types_pkg,
                "errors": s.errors[:3],
            }
        )
        print(
            f"{name:30} {s.extraction:8} {len(s.symbols):6} {s.extract_seconds}s {types_pkg or ''}",
            flush=True,
        )
    return {
        "registry": "npm",
        "candidates": len(NPM_CANDIDATES),
        "ranked_by": "api.npmjs.org last-month downloads",
        "top": top,
        "rows": rows,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("registry", choices=["pypi", "npm"])
    ap.add_argument("--top", type=int, default=100)
    args = ap.parse_args()
    WORK.mkdir(parents=True, exist_ok=True)
    started = time.strftime("%Y-%m-%d")
    result = pypi(args.top) if args.registry == "pypi" else npm(args.top)
    commit = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=False
    ).stdout.strip()
    result.update({"date": started, "commit": commit, "summary": summarize(result["rows"])})  # type: ignore[arg-type]
    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / f"coverage-{args.registry}.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result["summary"], indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
