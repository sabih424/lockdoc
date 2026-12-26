# Releasing lockdoc

Release-ready, not published. Each step below is public; run them yourself when you're ready.

## Before
- CI green on `main`.
- Bump `version` in `pyproject.toml`, `src/lockdoc/__init__.py` and `plugin/.claude-plugin/plugin.json` together.

## PyPI (`uvx lockdoc`)
```bash
npm ci --prefix ts-sidecar && npm run --prefix ts-sidecar build
rm -rf dist && uv build                       # wheel includes lockdoc/_sidecar (checked: 1.8 MB)
uv publish --token <your PyPI token>          # or: configure trusted publishing on PyPI first
```
Check afterwards on a clean machine: `uvx lockdoc doctor` in any project.

## Claude Code plugin
Users install from this repo once it's public on GitHub (it already is):
```bash
claude plugin marketplace add sabih424/lockdoc
claude plugin install lockdoc@lockdoc
```
`plugin/.claude-plugin/plugin.json` runs `uvx lockdoc serve`. Until the PyPI release, that only works after `uv tool install git+https://github.com/sabih424/lockdoc`; drop that step from the README once it is published. Validate with `claude plugin validate ./plugin`.

## Registries (Phase 7)
- Official MCP Registry, Glama, Smithery, mcp.so, awesome-mcp-servers: submit after PyPI is live.
- npm shim: not built yet. If wanted, a tiny `lockdoc` npm package whose bin runs `uvx lockdoc "$@"`.

## Agent benchmark (needed for the README table)
```bash
export ANTHROPIC_API_KEY=...
.venv/bin/python eval/run_eval.py --solver claude-code --model claude-sonnet-5-5 --condition both --runs 3          # prints a cost estimate
.venv/bin/python eval/run_eval.py --solver claude-code --model claude-sonnet-5-5 --condition both --runs 3 --yes
.venv/bin/python eval/report.py
```
Then copy the numbers into METRICS.md and the README table.
