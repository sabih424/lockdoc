# Project rules
- SPEC.md is the source of truth. Follow its phases in order.
- One phase at a time: plan, build, then run all tests.
- Never execute third-party package code unless --allow-import is explicitly in scope.
- Never invent results. Unmeasured numbers are TBD in METRICS.md.
- Explain key decisions in 2-4 sentences.
- End of phase: show test output, list commands a maintainer must run, update METRICS.md.
- Never publish to PyPI/npm/registries or push tags without approval.

## Spec deviations (checked against current APIs)
- MCP Python SDK 2.x renamed FastMCP to MCPServer (`from mcp.server.mcpserver import MCPServer`).
- ts-sidecar uses typescript 6.0.3: TypeScript 7 is the native Go port and does not ship the classic JS compiler API.

## Status
- Phases 0, 1, 3, 4: done (tags phase-0, phase-1, phase-3, phase-4).
- Phase 2: done (tag phase-2; transcript in eval/results/phase2-transcript.jsonl).
- Phase 5: agent runs done with claude-haiku-5-5, no effect measured (METRICS.md). Needs harder tasks.
- Phase 6: plugin, agent snippets, hook, monorepo and private-package support done; PyPI release pending. See RELEASE.md.
- Phase 7 not started.

## Commands
- Python 3.12 venv in `.venv` (uv); Node 20+ for ts-sidecar.
- `.venv/bin/python -m pytest -q`, `.venv/bin/ruff check src tests eval`, `.venv/bin/mypy`
- `npm run --prefix ts-sidecar build`; `.venv/bin/python tests/fixtures/build.py` for fixture environments
