"""Build eval/REPORT.md from eval/results/. Every number comes from those files.

Usage: .venv/bin/python eval/report.py
"""

from __future__ import annotations

import json
import statistics
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

EVAL = Path(__file__).resolve().parent
RESULTS = EVAL / "results"


def jsonl(name: str) -> list[dict[str, Any]]:
    p = RESULTS / name
    return [json.loads(line) for line in p.read_text().splitlines() if line.strip()] if p.exists() else []


def pct(xs: list[bool]) -> str:
    return f"{100 * sum(xs) / len(xs):.1f}%" if xs else "TBD"


def main() -> int:
    out = [
        "# lockdoc evaluation report",
        "",
        f"Generated {datetime.now(UTC).date()} by `eval/report.py` from `eval/results/`.",
        "",
    ]

    # Coverage
    out += ["## Extraction coverage", ""]
    for reg in ("pypi", "npm"):
        p = RESULTS / f"coverage-{reg}.json"
        if not p.exists():
            out.append(f"- {reg}: TBD")
            continue
        d = json.loads(p.read_text())
        s = d["summary"]
        out.append(
            f"- **{reg}** top {d['top']} ({d['date']}, commit {d['commit']}): full {s['full_pct']}% · partial {s['partial_pct']}% · "
            f"failed {s['failed_pct']}% · not installable {s['not_installable']} · cold extract p50 {s['cold_extract_p50_s']} s, p95 {s['cold_extract_p95_s']} s"
        )
        partial = [r for r in d["rows"] if r["status"] == "partial"]
        if partial:
            out.append(f"  - partial: {', '.join(r['name'] for r in partial)}")
    out.append("")

    # Latency
    lat = RESULTS / "latency.json"
    out += ["## Latency", ""]
    if lat.exists():
        d = json.loads(lat.read_text())
        out.append(
            f"- warm lookup p50 {d['warm_lookup_ms']['p50']} ms / p95 {d['warm_lookup_ms']['p95']} ms (n={d['warm_lookup_ms']['n']}); "
            f"search p50 {d['search_ms']['p50']} ms / p95 {d['search_ms']['p95']} ms ({d['date']}, commit {d['commit']}, {d['machine']})"
        )
        out.append(
            "- cold extraction: " + ", ".join(f"{k} {v} s" for k, v in d["cold_extract_seconds"].items())
        )
    else:
        out.append("- TBD")
    out.append("")

    # Task validation
    ref, naive = jsonl("agent-reference.jsonl"), jsonl("agent-naive.jsonl")
    out += ["## Benchmark tasks", ""]
    if ref and naive:
        tasks = sorted({r["task"] for r in ref})
        out.append(
            f"{len(tasks)} tasks (pydantic v1→v2, SQLAlchemy 1.x→2.x, NumPy 1.x→2.x). Harness check, not a model result: "
            f"reference solutions pass {sum(r['passed'] for r in ref)}/{len(ref)}; old-API solutions pass {sum(r['passed'] for r in naive)}/{len(naive)}."
        )
        out.append(
            f"API-misuse detector (`lockdoc check`): flags {sum(r['bad_api'] > 0 for r in ref)}/{len(ref)} correct solutions (false positives) "
            f"and {sum(r['bad_api'] > 0 for r in naive)}/{len(naive)} old-API solutions. It only sees module and class attributes, "
            "not instance methods (`user.json()`) or call shapes (`select([...])`), so it undercounts."
        )
    else:
        out.append("TBD")
    out.append("")

    # Agent runs
    agent_files = sorted(RESULTS.glob("agent-claude-code-*.jsonl"))
    out += ["## Agent benchmark (with vs without lockdoc)", ""]
    if not agent_files:
        out += ["No agent runs yet. Every number here is TBD.", ""]
    for f in agent_files:
        rows = jsonl(f.name)
        model = rows[0]["model"] if rows else "?"
        out += [
            f"### {model}",
            "",
            "| Condition | Runs | Pass rate (mean ± sd over runs) | Bad API usage | Tokens / task | Cost / task | Turns | Wall s |",
            "|---|---|---|---|---|---|---|---|",
        ]
        for cond in ("without", "with"):
            rs = [r for r in rows if r["condition"] == cond]
            if not rs:
                continue
            by_run: dict[int, list[bool]] = defaultdict(list)
            for r in rs:
                by_run[r["run"]].append(r["passed"])
            rates = [100 * sum(v) / len(v) for v in by_run.values()]
            sd = statistics.stdev(rates) if len(rates) > 1 else 0.0
            tokens = [r.get("input_tokens", 0) + r.get("output_tokens", 0) for r in rs]
            costs = [r["cost_usd"] for r in rs if r.get("cost_usd") is not None]
            turns = [r["turns"] for r in rs if r.get("turns") is not None]
            walls = [r["wall_s"] for r in rs if r.get("wall_s") is not None]
            cost = f"${statistics.mean(costs):.4f}" if costs else "TBD"
            turn = f"{statistics.mean(turns):.1f}" if turns else "TBD"
            wall = f"{statistics.mean(walls):.0f}" if walls else "TBD"
            out.append(
                f"| {cond} lockdoc | {len(by_run)} | {statistics.mean(rates):.1f}% ± {sd:.1f} | {pct([r['bad_api'] > 0 for r in rs])} "
                f"| {statistics.mean(tokens):.0f} | {cost} | {turn} | {wall} |"
            )
        out.append("")

    out += [
        "## Limitations",
        "",
        "- 15 tasks in three Python libraries, written for this project. Small N; task selection favours libraries with well-known breaking changes.",
        "- One agent (Claude Code) and one model per table; results don't transfer to other agents automatically.",
        "- Hidden tests treat DeprecationWarning as an error, so code that runs but uses a deprecated API fails. That is deliberate, and stricter than many real CI setups.",
        "- Runs are isolated in fresh directories, not containers.",
        "",
    ]
    (EVAL / "REPORT.md").write_text("\n".join(out) + "\n")
    print("\n".join(out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
