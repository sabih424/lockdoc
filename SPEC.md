# lockdoc — Build Spec
**Docs from your lockfile. An offline MCP server that gives AI coding agents the exact API of the package versions installed in your project.**

---

## 0. Instructions to the coding agent

You are helping build an open-source developer tool that real people will install.

Rules:
- **One phase at a time.** At the end of each phase: run the tests, show results, list the commands a maintainer must run, then stop and wait.
- **Explain key decisions in 2–4 sentences**, especially static vs runtime extraction, token budgeting, and eval design.
- **Never invent results.** Every number in README, METRICS.md or the eval report must come from a real run. Unmeasured → `TBD`.
- **Verify before coding.** Check the current versions and APIs of: the official MCP Python SDK (FastMCP), `griffe`, `typescript`, `tomli`/`tomllib`, `pyyaml`, and how Claude Code, Codex CLI and Cursor currently configure MCP servers. Pin exact versions.
- **Never execute third-party package code by default.** Static extraction first. Runtime import only as an opt-in fallback, in an isolated subprocess with a timeout.
- **Typed and tested.** Pydantic models for all data crossing module boundaries. No `Any` in core modules.
- **If something in this spec is wrong or impossible** (an API changed, a format behaves differently), say so, propose the closest alternative, and wait for approval.
- After each phase, update `METRICS.md` (see §11).

---

## 1. The problem

Coding agents write code against the API they remember from training data, not the version in your project:
- pydantic v1 calls in a v2 project
- the old OpenAI SDK interface after a major version change
- LangChain imports that moved packages
- deprecated functions that still type-check

Stack Overflow's surveys show agent use rising while trust in AI accuracy falls. The top frustration is "solutions that are almost right, but not quite."

Existing fixes miss the real source of truth: **the code already installed in the project.**

| Tool | What it does | Gap |
|---|---|---|
| Context7, Ref, DeepWiki, Docfork | Hosted docs lookups | Version comes from the prompt, not your lockfile. Needs network. Public libraries only. Can be token-heavy. |
| installed-api, mcp-pkg-local, pypreader-mcp | Read local packages | Raw source dumps or runtime-only inspection. No lockfile awareness, no deprecations, no version diffs, little adoption. |
| pyright / tsc | Type check after writing | Catch errors after the agent writes code. Don't flag deprecated APIs that still type-check. |

**lockdoc's pitch:** your agent knows pydantic from its training data; lockdoc tells it about the pydantic **you have installed**. It's offline, works with private packages, and is compact.

---

## 2. What we're building

### MCP tools (what the agent sees)
Keep tool descriptions short, since tool definitions cost context tokens on every request.

| Tool | Input | Returns |
|---|---|---|
| `resolve_version` | package name | Installed version, lockfile version, any mismatch, ecosystem |
| `lookup_symbol` | dotted path (`pydantic.BaseModel.model_validate`) or `pkg:export` for TS | Signature, params with types/defaults, return type, one-line doc, deprecation info, source location |
| `search_api` | query, optional package, limit | Top matching symbols (path + one-line signature), ranked |
| `list_deprecated` | package | Deprecated symbols with message and replacement if known |
| `api_diff` | package, from_version, to_version (default: installed) | Removed / renamed / signature-changed symbols, compact |
| `project_overview` | none | Key direct dependencies with installed versions, flagged major-version jumps |

Output is **compact plain text with a token budget** (default ~800 tokens per call, configurable), not JSON dumps. Every response starts with `package==version (source: lockfile|installed)`.

### CLI (for humans and debugging)
```
lockdoc lookup pydantic.BaseModel.model_validate
lockdoc search "retry" --package httpx
lockdoc diff pydantic 1.10.13
lockdoc deprecated openai
lockdoc index            # pre-build cache for the project
lockdoc doctor           # show detected interpreter, lockfiles, mismatches
lockdoc install claude|codex|cursor   # print or write the MCP config for that agent
lockdoc serve            # start the MCP server (stdio)
```

### Ecosystems
- **Python:** uv.lock, poetry.lock, Pipfile.lock, pinned requirements*.txt, plus `importlib.metadata` from the project's own interpreter
- **TypeScript/JavaScript:** package-lock.json (v2/v3), pnpm-lock.yaml, yarn.lock (v1 and berry), plus `node_modules`

### Out of scope for v1
- Other languages
- A hosted service
- An LLM inside lockdoc (it's pure static analysis)
- A VS Code extension
- Fetching web docs

---

## 3. Tech stack

| Part | Choice |
|---|---|
| Language | Python 3.11+ |
| MCP | Official MCP Python SDK (FastMCP), stdio transport |
| Python extraction | `griffe` (static analysis of installed packages and `.pyi` stubs) |
| TS extraction | Node sidecar using the `typescript` compiler API on `.d.ts`, talking JSON over stdio |
| Models | Pydantic v2 |
| Cache | SQLite with FTS5, at `~/.cache/lockdoc/` |
| Lockfile parsing | `tomllib`, `json`, `pyyaml`, plus a small yarn v1 parser |
| CLI | `typer` |
| Tests | `pytest` with fixture projects; `vitest` or node test runner for the sidecar |
| Packaging | PyPI (`uvx lockdoc`), npm shim that runs it, Claude Code plugin manifest |
| Eval | Python harness in Docker, using an agent with and without lockdoc |

---

## 4. Repo structure

```
lockdoc/
  SPEC.md  CLAUDE.md  README.md  METRICS.md  SECURITY.md
  pyproject.toml
  src/lockdoc/
    models.py            # Symbol, Param, Deprecation, PackageRef, DiffEntry, ...
    project.py           # find project root, detect ecosystems
    resolve/
      python_env.py      # find interpreter: .venv, VIRTUAL_ENV, uv, poetry, conda
      python_locks.py    # uv.lock, poetry.lock, Pipfile.lock, requirements
      node_locks.py      # package-lock, pnpm-lock, yarn.lock
      versions.py        # merge lockfile vs installed, flag mismatches
    extract/
      python_griffe.py   # static extraction
      python_runtime.py  # opt-in fallback: inspect in isolated subprocess
      ts_bridge.py       # spawns the Node sidecar
      deprecations.py    # PEP 702 @deprecated, docstring markers, warnings.warn patterns, JSDoc
    diff/
      python_diff.py     # griffe breaking-change detection between versions
      ts_diff.py         # symbol-level diff of .d.ts surfaces
      fetch.py           # download old wheels/tarballs into cache (network, optional)
    cache/
      store.py           # SQLite + FTS5, keyed by (ecosystem, name, version, content_hash)
    render.py            # compact text output with token budget
    tokens.py            # token estimate
    server.py            # MCP tools
    cli.py
    installers.py        # agent config snippets
  ts-sidecar/
    package.json  src/index.ts   # exports extraction via TS compiler API
  tests/
    fixtures/
      py_uv_project/  py_poetry_project/  py_requirements_project/
      node_npm_project/  node_pnpm_project/  node_yarn_project/
      monorepo/  private_pkg/
  eval/
    tasks/               # one folder per task (see §8)
    run_eval.py  report.py  Dockerfile
    results/
```

---

## 5. Core details

### 5.1 Python environment resolution
1. **Find the interpreter** in this order: `--python` flag, `VIRTUAL_ENV`, `.venv/`, `uv` project env, `poetry env info -p`, conda prefix, then system `python3` (with a warning).
2. **Run a tiny probe script in that interpreter** (subprocess) that prints `sys.path`, `sys.version` and installed distributions via `importlib.metadata`. This doesn't import user packages.
3. **Map import names to distributions** using `top_level.txt` / `RECORD` (e.g. `PIL` ↔ `pillow`, `yaml` ↔ `PyYAML`).
4. **Parse lockfiles**, then compare against installed versions. If they differ, report both and use the installed one (that's what actually runs).

### 5.2 Python extraction (griffe)
- Load packages statically from the probed `sys.path`, preferring `.pyi` stubs when present.
- Collect public symbols only: respect `__all__`, skip `_private`, include re-exports and resolve aliases to their real path.
- For each symbol, record:
  - kind
  - signature (params with name, kind, annotation, default)
  - return annotation, decorators
  - first docstring line
  - deprecation info (see §5.4)
  - file and line number
- **Compiled-only modules** (C extensions without stubs) have no static info. Mark them `extraction: partial`. Runtime fallback only if `--allow-import` is set: run `inspect.signature` in a separate subprocess with a 10 s timeout, no network, cleared env, and don't cache failures as success.

### 5.3 TypeScript extraction (Node sidecar)
- **Find the types entry point:** `package.json` → `types`/`typings`, then `exports` with `types` conditions, then `@types/<name>`.
- **Load it with the TypeScript compiler API** (`createProgram` on the declaration files), then `checker.getExportsOfModule` → for each export: kind, `typeToString` / signature printing, JSDoc summary, `@deprecated` tag, file and line number.
- Handle subpath exports (`zod/v4`, `next/server`) as separate entry points.
- **Protocol:** Python sends `{"op": "extract", "package_dir": ..., "entry": ...}`; the sidecar returns symbols as JSON. Include a version handshake on startup.

### 5.4 Deprecation detection
- Python:
  - PEP 702 `@deprecated` / `typing_extensions.deprecated`
  - `.. deprecated::` and `Deprecated:` in docstrings
  - a function body whose first statement is `warnings.warn(..., DeprecationWarning)`
  - known decorator patterns (e.g. pydantic's `typing_extensions.deprecated`)
- TS: JSDoc `@deprecated`.
- Record the message, the `since` version if present, and the replacement symbol if the message names one.

### 5.5 Version diff
- **Python:** fetch the old version's wheel or sdist from PyPI into the cache (only when the user or agent asks for a diff), load both with griffe, and use griffe's breaking-change detection. Summarize removed, renamed (heuristic: same signature and docstring, different path), parameter changes, and default changes.
- **TS:** fetch the old tarball from the npm registry, extract both surfaces, and diff by export path and signature string.
- **Offline mode:** return "diff needs network: run `lockdoc diff --fetch`" rather than failing silently.
- Cap output at the token budget, grouping by module.

### 5.6 Cache
- Key: `(ecosystem, name, version, content_hash of RECORD or package.json + lockfile integrity)`.
- An FTS5 table over symbol path, name and first doc line, for `search_api`.
- Invalidate when the lockfile or installed version changes. `lockdoc index` pre-warms the direct dependencies.
- Measure and record: cold extraction time per package, warm lookup latency p50/p95.

### 5.7 Rendering + token budget
- Each lookup prints one header line (`pydantic==2.x (installed; lockfile agrees)`), then the signature, then a short doc and any deprecation line.
- When a search has more results than fit the budget, return the top N plus a "+K more, refine query" line.
- Unknown symbol: suggest the 3 closest real names using fuzzy match over the package's symbols. This is the hallucination-catching feature, so make it good.

---

## 6. Security (put this in SECURITY.md)
- **Default is static analysis only.** No third-party code is imported or executed unless `--allow-import` is set, and even then only in an isolated subprocess with a timeout, a cleared environment, and no network.
- **Read-only.** lockdoc never writes to the project except its own config, and only when the user runs `lockdoc install`.
- **Path scope.** Only reads the project directory, the probed site-packages and `node_modules`. Never reads `.env`, keys, or home-directory dotfiles.
- **Network only when asked.** Only `api_diff` with fetch enabled touches the network, and only to pypi.org / registry.npmjs.org. Verify downloaded wheels and tarballs against published hashes.
- **Tool outputs are data.** Docstrings could contain prompt-injection text. Strip control characters, cap docstring length, and never include full docstrings by default.

---

## 7. Agent integration
- **Claude Code:** `lockdoc install claude` prints the `claude mcp add` command (or writes a project `.mcp.json`) and an optional snippet for `CLAUDE.md`: "Before using any third-party API, call lookup_symbol or search_api."
- **Codex CLI / Cursor:** print their MCP config snippets. Check each tool's current docs for the exact format.
- **Claude Code plugin:** a manifest bundling the MCP server plus an optional skill telling the agent when to use it. Check the current plugin format.
- **Optional (Phase 6):** a PostToolUse hook that checks newly edited files' imports and attribute accesses against the index and warns about unknown or deprecated symbols.

---

## 8. Evaluation (this is the credibility)

### 8.1 Extraction coverage
- Take the top ~100 PyPI and top ~50 npm packages by downloads. Install them in a scratch environment and run extraction.
- Report the share extracted fully, partially or failed, plus cold time per package.
- Fix the biggest failure classes.

### 8.2 Agent task benchmark
- **Tasks:** 15–30 small tasks in libraries with real breaking changes. Examples, verified against current versions before use:
  - pydantic v1→v2
  - OpenAI Python SDK major versions
  - SQLAlchemy 1.4→2.0 style
  - LangChain package splits
  - NumPy 2.0 removals
  - zod major versions
  - openai-node major versions
- **Task format:** a tiny repo pinned to the new version, a prompt ("add a validator that…", "stream a completion and…"), and hidden tests.
- **Setup:** same agent, same model, same prompt, with vs without lockdoc. Run headless:
  - preferably the Claude Code CLI in print mode with an MCP config file
  - or a minimal scripted tool-calling loop with a cheap API model
  - Choose with the maintainer, and estimate cost first.
- **Runs:** at least 3 runs per task per condition, reporting mean and spread. Docker isolates each run.
- **Metrics:**
  - pass rate (tests pass)
  - share of runs using a nonexistent or deprecated API, detected by a script checking the diff against the extracted surface
  - total tokens
  - tool calls
  - wall time
- **Report:** `eval/REPORT.md` with tables generated from `eval/results/*.jsonl`, plus an honest limitations section (small N, one model, task selection bias).

---

## 9. Phases

### Phase 0 — Setup (1–2 days)
- Project scaffolding, `pyproject.toml`, lint/test/CI on GitHub Actions, fixture projects for each lockfile format.
- Confirm current MCP SDK, griffe and TS compiler API usage with tiny spikes.
- **Done when:** CI is green and each fixture project installs.

### Phase 1 — Python resolve + extract + CLI (≈1 week)
- `python_env`, `python_locks`, `versions`, `python_griffe`, `deprecations` (Python part), `render`, CLI `lookup`/`search`/`doctor`.
- **Done when:** `lockdoc lookup pydantic.BaseModel.model_validate` prints the installed signature on a fixture project; mismatch detection is tested; unknown symbols return close suggestions.

### Phase 2 — MCP server + cache (≈1 week)
- `server.py` with all tools except `api_diff`, the SQLite/FTS5 cache, and `lockdoc install claude`.
- **Done when:**
  - Claude Code, connected via MCP, answers "what does model_validate accept in this project?" using lockdoc and without reading site-packages itself (show the transcript)
  - warm lookup p50/p95 are recorded in METRICS.md

### Phase 3 — TypeScript (≈1 week)
- Sidecar, Node lockfile parsers, subpath exports, JSDoc deprecations.
- **Done when:** lookups and searches work for `zod`, `openai` and `next` in the fixture projects, with tests.

### Phase 4 — Diffs (≈1 week)
- `api_diff` for both ecosystems, fetch with hash verification, offline behaviour.
- **Done when:** `lockdoc diff pydantic 1.10.x` returns a compact, correct list of removed/renamed/changed symbols, spot-checked against the official migration guide.

### Phase 5 — Evaluation (≈1 week)
- Coverage run (§8.1) and agent benchmark (§8.2).
- **Done when:** REPORT.md is generated from real runs, and METRICS.md is updated with coverage, pass rates with vs without, and token changes.

### Phase 6 — Packaging + polish (3–5 days)
- PyPI release (`uvx lockdoc`), npm shim, Claude Code plugin, Codex and Cursor snippets, optional PostToolUse hook, monorepo and private-package support.
- **Done when:** a fresh machine goes from install to first answer with one command per agent, following only the README.

### Phase 7 — Launch (ongoing)
- Write the README:
  - one-line pitch and 30-second GIF
  - an eval table at the top
  - quick start per agent
  - "how it works"
  - security
  - an honest comparison table
- Publish to the official MCP Registry, Glama, Smithery, mcp.so, the Claude Code plugin marketplace, and awesome-mcp-servers.
- Post to Show HN (lead with the eval table and offline/private packages), r/ClaudeAI, r/cursor, r/ChatGPTCoding and r/LocalLLaMA, and write one technical blog post.
- **Done when:** it's live in the registries, the posts are out, and the first external issue or PR appears.

---

## 11. METRICS.md (raw facts only)
```
## Coverage (date, commit)
PyPI top-N: full X% | partial Y% | failed Z% | cold extract p50 … s
npm top-N:  full X% | partial Y% | failed Z%
## Latency
warm lookup p50 … ms / p95 … ms | search p50 … ms
## Agent benchmark (model, agent, N tasks × runs)
pass rate: without …% → with …%
nonexistent/deprecated API usage: without …% → with …%
tokens per task: without … → with … (…%)
## Adoption (date)
PyPI downloads (30d) … | npm … | stars … | external issues/PRs … | registries listed …
```

---
