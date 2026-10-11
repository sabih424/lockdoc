"""Agent benchmark runner (SPEC section 8.2).

Usage (repo root):
    .venv/bin/python eval/run_eval.py --solver reference        # every task must pass
    .venv/bin/python eval/run_eval.py --solver naive            # every task must fail: proves it discriminates
    .venv/bin/python eval/run_eval.py --solver claude-code --model claude-sonnet-5-5 --condition both --runs 3 --yes

Each run gets a fresh directory with the task's starter file and a `.venv`
holding the pinned library (shared per library, built once with uv). The
claude-code solver runs `claude --bare -p` in that directory: with lockdoc
connected through `--mcp-config`, or without it. Same model, prompt and
tools otherwise. Bare mode keeps the host's CLAUDE.md, hooks and MCP config
out of the run.

Grading, identical for every solver:
- pass: hidden tests pass with `-W error::DeprecationWarning`
- bad_api: `lockdoc check` findings (nonexistent or deprecated third-party
  API) in the solution file
- tokens, cost, turns, wall time: from Claude Code's JSON output

Results: eval/results/agent-<solver>[-<model>-<condition>].jsonl
"""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "eval"))
from tasks import TASKS, Task  # noqa: E402

WORK = ROOT / "eval" / ".work"
RESULTS = ROOT / "eval" / "results"
LOCKDOC = ROOT / ".venv" / "bin" / "lockdoc"

TOOLS_BASE = "Read,Edit,Write,Glob,Grep,Bash(python *),Bash(.venv/bin/python *)"
# Rough upper bound for the pre-run estimate: tokens per run, both conditions.
EST_IN, EST_OUT = 60_000, 4_000
PRICES = {
    "claude-sonnet-5-5": (2.0, 10.0),
    "claude-haiku-5-5": (0.1, 0.5),
    "claude-opus-5-5": (4.0, 20.0),
}  # USD per 1M, checked 2026-10-06


def env_for(task: Task) -> Path:
    """One venv per requirement set, built once."""
    key = hashlib.sha256("\n".join(sorted(task.requirements)).encode()).hexdigest()[:12]
    d = WORK / "envs" / f"{task.library}-{key}"
    if not (d / "bin" / "python").exists():
        subprocess.run(["uv", "venv", "-q", "--python", "3.12", str(d)], check=True)
        subprocess.run(
            [
                "uv",
                "pip",
                "install",
                "-q",
                "--python",
                str(d / "bin" / "python"),
                "pytest==9.1.1",
                *task.requirements,
            ],
            check=True,
        )
    return d


def setup_run(task: Task, run_dir: Path) -> None:
    if run_dir.exists():
        shutil.rmtree(run_dir)
    run_dir.mkdir(parents=True)
    deps = ", ".join(f'"{r}"' for r in task.requirements)
    (run_dir / "pyproject.toml").write_text(
        f'[project]\nname = "task"\nversion = "0"\nrequires-python = ">=3.11"\ndependencies = [{deps}]\n'
    )
    (run_dir / "requirements.txt").write_text("\n".join(task.requirements) + "\n")
    (run_dir / ".venv").symlink_to(env_for(task))
    (run_dir / task.file).write_text(task.starter)


def grade(task: Task, run_dir: Path) -> dict[str, Any]:
    hidden = run_dir / "_hidden_tests"
    hidden.mkdir(exist_ok=True)
    (hidden / "test_task.py").write_text(task.tests)
    t = subprocess.run(
        [
            str(run_dir / ".venv" / "bin" / "python"),
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            "-W",
            "error::DeprecationWarning",
            str(hidden),
        ],
        cwd=run_dir,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
        env={**os.environ, "PYTHONPATH": str(run_dir), "PYTHONDONTWRITEBYTECODE": "1"},
    )
    shutil.rmtree(hidden)
    c = subprocess.run(
        [str(LOCKDOC), "check", str(run_dir / task.file), "-C", str(run_dir)],
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
        env={**os.environ, "LOCKDOC_CACHE_DIR": str(WORK / "cache")},
    )
    findings = [line.strip() for line in c.stdout.splitlines() if line.strip().startswith("line ")]
    return {
        "passed": t.returncode == 0,
        "test_tail": (t.stdout + t.stderr)[-600:],
        "bad_api": len(findings),
        "bad_api_detail": findings[:5],
    }


def solve_claude(
    task: Task, run_dir: Path, model: str, with_lockdoc: bool, max_budget: float
) -> dict[str, Any]:
    argv = [
        "claude",
        "--bare",
        "-p",
        task.prompt,
        "--output-format",
        "json",
        "--model",
        model,
        "--permission-mode",
        "acceptEdits",
        "--max-budget-usd",
        str(max_budget),
    ]
    tools = TOOLS_BASE
    if with_lockdoc:
        cfg = run_dir.parent / f"{run_dir.name}-mcp.json"
        cfg.write_text(
            json.dumps(
                {
                    "mcpServers": {
                        "lockdoc": {"command": str(LOCKDOC), "args": ["serve", "--project", str(run_dir)]}
                    }
                }
            )
        )
        argv += ["--mcp-config", str(cfg), "--strict-mcp-config"]
        tools += ",mcp__lockdoc__*"
    argv += ["--allowedTools", tools]
    t0 = time.monotonic()
    p = subprocess.run(
        argv,
        cwd=run_dir,
        capture_output=True,
        text=True,
        timeout=900,
        check=False,
        env={**os.environ, "LOCKDOC_CACHE_DIR": str(WORK / "cache")},
    )
    wall = time.monotonic() - t0
    try:
        out = json.loads(p.stdout)
    except json.JSONDecodeError:
        return {"agent_error": (p.stderr or p.stdout)[-500:], "wall_s": round(wall, 1)}
    usage = out.get("usage") or {}
    return {
        "agent_error": out.get("result") if out.get("is_error") else None,
        "input_tokens": int(usage.get("input_tokens", 0))
        + int(usage.get("cache_read_input_tokens", 0))
        + int(usage.get("cache_creation_input_tokens", 0)),
        "output_tokens": int(usage.get("output_tokens", 0)),
        "cost_usd": out.get("total_cost_usd"),
        "turns": out.get("num_turns"),
        "wall_s": round(wall, 1),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--solver", choices=["reference", "naive", "claude-code"], required=True)
    ap.add_argument("--model", default="claude-sonnet-5-5")
    ap.add_argument("--condition", choices=["with", "without", "both"], default="both")
    ap.add_argument("--runs", type=int, default=1)
    ap.add_argument("--tasks", default="*")
    ap.add_argument("--max-budget-usd", type=float, default=1.0, help="per run, passed to claude")
    ap.add_argument("--yes", action="store_true")
    args = ap.parse_args()

    tasks = [t for t in TASKS if fnmatch.fnmatch(t.id, args.tasks)]
    conditions = ["with", "without"] if args.condition == "both" else [args.condition]
    if args.solver != "claude-code":
        conditions = ["-"]
        args.runs = 1
    else:
        if shutil.which("claude") is None:
            print("claude CLI not found", file=sys.stderr)
            return 2
        if not os.environ.get("ANTHROPIC_API_KEY"):
            print("set ANTHROPIC_API_KEY (bare mode does not use a subscription login)", file=sys.stderr)
            return 2
        n = len(tasks) * len(conditions) * args.runs
        price = PRICES.get(args.model)
        est = (
            f"~${n * (EST_IN * price[0] + EST_OUT * price[1]) / 1e6:.2f}"
            if price
            else "unknown (no price table entry)"
        )
        print(
            f"{n} runs with {args.model}; rough upper bound {est}; hard cap ${n * args.max_budget_usd:.2f} via --max-budget-usd"
        )
        if not args.yes:
            print("re-run with --yes to start", file=sys.stderr)
            return 3

    RESULTS.mkdir(parents=True, exist_ok=True)
    name = f"agent-{args.solver}" + (f"-{args.model}" if args.solver == "claude-code" else "")
    commit = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=False
    ).stdout.strip()
    failures = 0
    with (RESULTS / f"{name}.jsonl").open("a") as out:
        for task in tasks:
            for cond in conditions:
                for run in range(1, args.runs + 1):
                    run_dir = WORK / "runs" / name / f"{task.id}-{cond}-{run}"
                    setup_run(task, run_dir)
                    rec: dict[str, Any] = {
                        "task": task.id,
                        "library": task.library,
                        "solver": args.solver,
                        "condition": cond,
                        "run": run,
                        "model": args.model if args.solver == "claude-code" else None,
                        "commit": commit,
                        "started_at": datetime.now(UTC).isoformat(timespec="seconds"),
                    }
                    if args.solver == "reference":
                        (run_dir / task.file).write_text(task.reference)
                    elif args.solver == "naive":
                        (run_dir / task.file).write_text(task.naive)
                    else:
                        rec.update(
                            solve_claude(task, run_dir, args.model, cond == "with", args.max_budget_usd)
                        )
                    rec.update(grade(task, run_dir))
                    expected = {"reference": True, "naive": False}.get(args.solver)
                    if expected is not None and rec["passed"] != expected:
                        failures += 1
                    out.write(json.dumps(rec) + "\n")
                    out.flush()
                    print(
                        f"{task.id:28} {cond:7} r{run}  {'PASS' if rec['passed'] else 'fail'}  bad_api={rec['bad_api']}",
                        flush=True,
                    )
    if failures:
        print(f"{failures} task(s) did not behave as expected for solver {args.solver}", file=sys.stderr)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
