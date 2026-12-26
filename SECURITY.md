# Security

lockdoc runs inside your project with your agent, so it is built to read, not run.

## Defaults

- **Static analysis only.** Python packages are parsed with griffe with inspection disabled; TypeScript packages are read from `.d.ts` files by the TypeScript compiler. No third-party code is imported or executed.
- **Environment probe imports nothing.** Installed versions are read from the environment's metadata files by lockdoc's own process. A Python inside the project directory (`.venv/bin/python`) is not run, unless you turn on `--allow-import` below. A Python outside it is asked once where its site-packages is, with `-I -S`, so no package, `.pth` file or `sitecustomize` runs.
- **Read-only.** lockdoc writes only to its cache (`~/.cache/lockdoc`, or `LOCKDOC_CACHE_DIR`) and, when you run `lockdoc install --write`, to that one agent config file. Existing entries in that file are kept; invalid JSON is not overwritten.
- **Path scope.** It reads the project directory (`-r` includes that leave it are skipped), the interpreter's `sys.path` package directories and `node_modules`. It doesn't read `.env` files, keys or home-directory dotfiles.

## Opt-in runtime fallback (`--allow-import`)

For compiled modules without stubs. When enabled, lockdoc imports the module in a separate interpreter process with a 10 s timeout, an empty temp directory as the working directory, a cleared environment (no tokens or keys are inherited), proxies pointed at a dead address, and, on Linux where user namespaces allow, no network at all (`unshare -rn`). A failed import is reported and never cached as a successful extraction.

## Network

Only `api_diff` / `lockdoc diff` with fetching enabled (`--fetch` on the CLI, `--allow-fetch` on the server) uses the network, and only to `pypi.org`, `files.pythonhosted.org` and `registry.npmjs.org` over HTTPS. Downloads are checked against the published sha256 (PyPI) or sha512 integrity (npm), capped at 100 MB, and extracted with path checks (zip) or the `data` filter (tar), which rejects absolute paths, `..` and links leaving the directory. Everything else works offline.

## Tool output is data

Docstrings and JSDoc are written by package authors and could contain text aimed at your agent. lockdoc returns only the first line of a docstring, strips control characters and caps its length. Names that contain line breaks or control characters are dropped. The server's instructions tell the agent the output is reference data.

## Hook

The optional plugin hook runs `lockdoc hook` after `Write`/`Edit` on a `.py` file. It only reads that file and the cache, never blocks the edit, and on any error exits silently.

## Reporting

Please use a [private security advisory](https://github.com/sabih424/lockdoc/security/advisories/new).
