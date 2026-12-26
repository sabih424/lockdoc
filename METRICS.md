# METRICS

Raw facts only. Every number comes from `eval/results/`; anything not measured is TBD.

## Coverage (2026-10-11, commit b863b9b)
PyPI top-100 (hugovk top-pypi-packages, 30 days): full 87.0% | partial 13.0% | failed 0.0% | cold extract p50 0.084 s, p95 2.445 s
npm top-50 (candidate list ranked by api.npmjs.org last-month downloads): full 100.0% | partial 0.0% | failed 0.0% | cold extract p50 0.182 s, p95 0.696 s

## Latency (2026-10-11, commit b863b9b, WSL2 Linux x86_64, Python 3.12.15)
warm lookup p50 0.10 ms / p95 0.38 ms (n=400) | search p50 1.67 ms / p95 2.13 ms
Warm = a fresh Workspace reading the SQLite cache; resolving the environment (one subprocess, once per server start) is excluded.
Cold extraction on fixtures: pydantic 2.13.5 0.54 s, attrs 26.1.0 0.08 s, zod 4.6.5 1.73 s, openai (npm) 7.27.0 1.17 s

## Agent benchmark (2026-10-12, commit f407841, Claude Code + claude-haiku-5-5, 15 tasks × 3 runs per condition)
pass rate: without 100.0% ± 0.0 → with 100.0% ± 0.0 (45/45 each)
nonexistent/deprecated API usage: without 0.0% → with 0.0%
tokens per task: without 9,379 → with 15,157 (+62%) | cost per task $0.0007 → $0.0008 | turns 4.4 → 4.7 | wall 10 s → 10 s
Result: no effect; ceiling. All three breaking changes predate the model's training data. Needs tasks on post-cutoff releases or private packages to measure anything.
Harness check (no model): reference solutions pass 15/15, old-API solutions 0/15; `lockdoc check` flags 0/15 reference and 8/15 old-API solutions.

## Diff spot check (2026-10-10)
`lockdoc diff pydantic 1.10.13` against installed 2.13.5 reports BaseSettings removed, Constrained* types removed, validator/root_validator deprecated → field_validator/model_validator, parse_obj_as → TypeAdapter.validate_python, conlist min_items removed, constr regex removed, matching pydantic's migration guide on those items.

## Tests
106 pytest tests (unit + real uv/poetry/requirements/npm/pnpm/yarn/monorepo/private-package environments, MCP server in-process, CLI); ruff and mypy --strict clean.

## Adoption (date TBD)
PyPI downloads (30d) TBD | npm TBD | stars TBD | external issues/PRs TBD | registries listed 0
