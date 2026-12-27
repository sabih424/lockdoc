# lockdoc

**Your coding agent knows the pydantic from its training data. lockdoc tells it about the pydantic you have installed.**

An offline MCP server and CLI that gives AI coding agents (Claude Code, Codex, Cursor) the exact API of the package versions in your project: signatures, deprecations and version diffs, read from your lockfile and your environment. Works with private packages. No network, no hosted index.

<!-- 30-second GIF: agent writes @validator → lockdoc says deprecated → agent uses @field_validator (TBD) -->

| | |
|---|---|
| Agent pass rate on 15 breaking-change tasks, without → with lockdoc | 100% → 100% with Claude Code + claude-haiku-5-5 (no difference; see below) |
| Extraction coverage, top 100 PyPI / top 50 npm | 87% full, 13% partial, 0% failed / 100% full |
| Warm lookup latency | p50 0.10 ms, p95 0.38 ms |

## Quick start

Install it from this repo first (needs [uv](https://docs.astral.sh/uv/); Node 20+ with npm for TypeScript packages):

```bash
uv tool install git+https://github.com/sabih424/lockdoc
```

That puts the `lockdoc` command on your PATH:

```bash
lockdoc install claude          # prints: claude mcp add --scope project lockdoc -- lockdoc serve
lockdoc install codex           # prints the codex mcp add command and config.toml block
lockdoc install cursor --write  # writes .cursor/mcp.json
```

Claude Code plugin (MCP server, a skill that tells the agent when to call it, and an optional hook that flags nonexistent or deprecated APIs right after an edit). It runs the installed `lockdoc` command, so do the `uv tool install` step first:

```bash
claude plugin marketplace add sabih424/lockdoc
claude plugin install lockdoc@lockdoc
```

## What the agent gets

| Tool | Example | Returns |
|---|---|---|
| `lookup_symbol` | `pydantic.BaseModel.model_validate`, `zod:z.string`, `next/server:NextResponse` | signature, params, return type, one-line doc, deprecation, file:line |
| `search_api` | `"validate json"` in `pydantic` | ranked matches |
| `list_deprecated` | `pydantic` | deprecated symbols with replacements |
| `api_diff` | `pydantic 1.10.13` | removed / renamed / changed symbols up to the installed version |
| `resolve_version` | `attrs` | installed vs lockfile version, mismatch |
| `project_overview` | | direct dependencies, mismatches |

Every answer starts with `package==version (source)`. An unknown name gets the three closest real ones, which is how hallucinated APIs get corrected:

```
$ lockdoc lookup pydantic.BaseModel.model_validat
pydantic==2.13.5 (installed; lockfile agrees)
not found: pydantic.BaseModel.model_validat
did you mean:
  pydantic.BaseModel.model_validate  model_validate(obj: Any, *, strict: bool | None = None, ...) -> Self
```

## CLI

```
lockdoc lookup pydantic.BaseModel.model_validate
lockdoc search "retry" --package httpx
lockdoc diff pydantic 1.10.13 --fetch
lockdoc deprecated openai
lockdoc check app.py      # flag nonexistent or deprecated third-party APIs in a file
lockdoc index             # pre-build the cache for direct dependencies
lockdoc doctor            # interpreter, lockfiles, mismatches
lockdoc serve             # MCP server on stdio
```

## How it works

- **Which version runs:** finds the project's interpreter (`--python`, `VIRTUAL_ENV`, `.venv`, uv, poetry, conda), reads what is installed from the environment's metadata files without starting the project's own Python (only the opt-in `--allow-import` does that), parses `uv.lock`, `poetry.lock`, `Pipfile.lock`, pinned `requirements*.txt`, `package-lock.json`, `pnpm-lock.yaml` and `yarn.lock` (v1 and berry), and reports both versions when they differ. The installed one wins: that's what runs.
- **Python API:** static analysis with griffe; nothing is imported. Follows `__all__`, re-exports, lazy `__getattr__` exports, public submodules and inherited members. Names that come from compiled code without stubs make a package `partial`; `--allow-import` adds a sandboxed runtime fallback for those.
- **TypeScript API:** a bundled Node sidecar using the TypeScript compiler API on the package's `.d.ts` files, including subpath exports and `@types/*`.
- **Deprecations:** PEP 702 `@deprecated`, `.. deprecated::` and `Deprecated:` docstrings, `warnings.warn(..., DeprecationWarning)` as the first statement, JSDoc `@deprecated`.
- **Cache:** SQLite with FTS5 in `~/.cache/lockdoc`, keyed by version and a hash of the installed files.
- **Diffs:** downloads the older release from PyPI or npm only when asked (`--fetch` / `--allow-fetch`), verifies its hash, extracts both versions and compares them.

Monorepos: run from a workspace package; hoisted `node_modules` and the root lockfile are found. Windows: run lockdoc where the project's environment lives (inside WSL for a WSL project).

## Security

Static by default, read-only, network only for diffs you ask for, untrusted docstrings cleaned and capped. Details: [SECURITY.md](https://github.com/sabih424/lockdoc/blob/main/SECURITY.md).

## How it compares

| | lockdoc | Context7 / Ref / DeepWiki | local "installed API" readers | pyright / tsc |
|---|---|---|---|---|
| Version source | your lockfile + environment | the prompt | environment | environment |
| Offline, private packages | yes | no | yes | yes |
| Deprecations with replacements | yes | sometimes, from docs | no | no (deprecated APIs still type-check) |
| Version diffs | yes | no | no | no |
| When it helps | before the agent writes code | before | before | after |

## Limitations

- Python and TypeScript only.
- Compiled packages without stubs (pyarrow, greenlet, jiter, …) are partial; see [eval/REPORT.md](https://github.com/sabih424/lockdoc/blob/main/eval/REPORT.md).
- `lockdoc check` sees module and class attributes, not instance methods or call shapes.
- The agent benchmark shows no gain yet. Claude Code with claude-haiku-5-5 passed all 15 tasks in 3/3 runs both without and with lockdoc, and never used an outdated API either way; lockdoc added ~60% input tokens (9.4k → 15.2k per task). These breaking changes (pydantic 2, SQLAlchemy 2, NumPy 2) predate the model's training data, so the tasks are too easy to show an effect. Where lockdoc should matter is releases newer than the model and private packages; that benchmark isn't built yet.

## Development

```bash
uv venv --python 3.12 .venv && uv pip install --python .venv/bin/python -e . --group dev
npm ci --prefix ts-sidecar && npm run --prefix ts-sidecar build
.venv/bin/python tests/fixtures/build.py   # fixture environments (needs network)
.venv/bin/python -m pytest -q
```

Evaluation: `eval/coverage.py`, `eval/latency.py`, `eval/run_eval.py`, `eval/report.py`.

MIT licensed.
