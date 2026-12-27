# Releasing lockdoc

Release-ready, not published. Each step below is public; run them yourself when you're ready.

## Before
- CI green on `main`.
- Bump `version` in `pyproject.toml`, `src/lockdoc/__init__.py` and `plugin/.claude-plugin/plugin.json` together.

## PyPI
`.github/workflows/release.yml` runs the CI checks, builds the package, checks its metadata, runs the built wheel and publishes it. It uses [trusted publishing](https://docs.pypi.org/trusted-publishers/), so no token is stored anywhere.

First release only: on PyPI, under Publishing, add a pending publisher with project `lockdoc`, owner `sabih424`, repository `lockdoc`, workflow `release.yml` and environment `pypi`. The name is reserved by the first upload, not by this step.

Then start **Release** from the Actions tab on `main`, or push a tag that matches the version:
```bash
git tag v0.1.0 && git push origin v0.1.0
```
A published version can't be replaced, so bump the version for every release. Check afterwards on a clean machine: `uvx lockdoc doctor` in any project.

## Claude Code plugin
Users install from this repo once it's public on GitHub (it already is):
```bash
claude plugin marketplace add sabih424/lockdoc
claude plugin install lockdoc@lockdoc
```
`plugin/.claude-plugin/plugin.json` runs the installed `lockdoc serve`, so it needs `uv tool install git+https://github.com/sabih424/lockdoc`; once lockdoc is on PyPI, `uv tool install lockdoc` replaces it. Validate with `claude plugin validate ./plugin`.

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
