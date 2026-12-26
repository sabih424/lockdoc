"""lockdoc command line."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from lockdoc import __version__, installers
from lockdoc.service import LookupError_, Workspace
from lockdoc.tokens import DEFAULT_BUDGET

app = typer.Typer(
    no_args_is_help=True,
    add_completion=False,
    help="Docs from your lockfile: the exact API of the packages installed in your project.",
)

ProjectOpt = Annotated[Path, typer.Option("--project", "-C", help="Project directory (default: current).")]
PythonOpt = Annotated[str | None, typer.Option("--python", help="Interpreter or venv to inspect.")]
BudgetOpt = Annotated[int, typer.Option("--budget", help="Approximate output tokens.")]
ImportOpt = Annotated[
    bool,
    typer.Option(
        "--allow-import",
        help="Opt in: import compiled modules in a sandboxed subprocess when static extraction is partial.",
    ),
]


def ws(
    project: Path,
    python: str | None,
    allow_import: bool = False,
    budget: int = DEFAULT_BUDGET,
    allow_fetch: bool = False,
) -> Workspace:
    return Workspace(
        project, python=python, allow_import=allow_import, budget=budget, allow_fetch=allow_fetch
    )


def out(text: str) -> None:
    typer.echo(text)


@app.command()
def lookup(
    path: str,
    project: ProjectOpt = Path("."),
    python: PythonOpt = None,
    budget: BudgetOpt = DEFAULT_BUDGET,
    allow_import: ImportOpt = False,
) -> None:
    """Signature and docs of a symbol: pydantic.BaseModel.model_validate or zod:z.string."""
    try:
        out(ws(project, python, allow_import, budget).lookup(path))
    except LookupError_ as exc:
        out(str(exc))
        raise typer.Exit(1) from exc


@app.command()
def search(
    query: str,
    package: Annotated[str | None, typer.Option("--package", "-p")] = None,
    limit: Annotated[int, typer.Option("--limit", "-n")] = 10,
    project: ProjectOpt = Path("."),
    python: PythonOpt = None,
    budget: BudgetOpt = DEFAULT_BUDGET,
) -> None:
    """Search installed APIs."""
    out(ws(project, python, budget=budget).search(query, package, limit))


@app.command()
def deprecated(
    package: str,
    project: ProjectOpt = Path("."),
    python: PythonOpt = None,
    budget: BudgetOpt = DEFAULT_BUDGET,
) -> None:
    """Deprecated symbols in the installed version."""
    out(ws(project, python, budget=budget).list_deprecated(package))


@app.command()
def diff(
    package: str,
    from_version: str,
    to_version: Annotated[str | None, typer.Argument()] = None,
    fetch: Annotated[
        bool, typer.Option("--fetch", help="Download the other version from PyPI/npm (verified hash).")
    ] = False,
    project: ProjectOpt = Path("."),
    python: PythonOpt = None,
    budget: BudgetOpt = 1500,
) -> None:
    """API changes from FROM_VERSION to the installed version (or TO_VERSION)."""
    from lockdoc.diff import api_diff

    out(api_diff(ws(project, python, budget=budget), package, from_version, to_version, fetch=fetch))


@app.command()
def index(
    project: ProjectOpt = Path("."),
    python: PythonOpt = None,
    all_packages: Annotated[
        bool, typer.Option("--all", help="Index every installed package, not just direct deps.")
    ] = False,
) -> None:
    """Pre-build the cache for the project's direct dependencies."""
    rows = ws(project, python).index(only_direct=not all_packages)
    for r in rows:
        out(
            f"{r.ecosystem:6} {r.name}=={r.version}  {r.extraction:7} {r.symbols:6} symbols  {r.seconds:.2f}s{' (cached)' if r.cached else ''}"
        )
    out(f"{len(rows)} packages")


@app.command()
def doctor(project: ProjectOpt = Path("."), python: PythonOpt = None) -> None:
    """Show the detected project, interpreter, lockfiles and mismatches."""
    w = ws(project, python)
    p = w.project
    out(f"lockdoc {__version__}")
    out(f"project: {p.root}  (python: {'yes' if p.python else 'no'}, node: {'yes' if p.node else 'no'})")
    if w.py_probe:
        out(
            f"interpreter: {w.py_probe.interpreter.path} ({w.py_probe.interpreter.source}), Python {w.py_probe.version}"
        )
    lockfiles = sorted({r.lockfile for r in w.refs if r.lockfile})
    out(f"lockfiles: {', '.join(lockfiles) or 'none'}")
    out(f"cache: {w.store.path} (fts5: {'yes' if w.store.fts else 'no, using LIKE'})")
    if p.node:
        from lockdoc.extract.ts_bridge import SidecarError, node_binary, sidecar_path

        try:
            out(f"node: {node_binary()}, sidecar: {sidecar_path()}")
        except SidecarError as exc:
            out(f"node: {exc}")
    mism = [r for r in w.refs if r.mismatch]
    missing = [r for r in w.refs if r.direct and r.installed_version is None]
    out(f"packages: {len(w.refs)} ({sum(r.direct for r in w.refs)} direct)")
    for r in mism:
        out(f"  MISMATCH {r.name}: installed {r.installed_version}, {r.lockfile} says {r.lockfile_version}")
    for r in missing:
        out(f"  NOT INSTALLED {r.name} ({r.lockfile} {r.lockfile_version})")
    for n in w.notes:
        out(f"note: {n}")


@app.command()
def install(
    agent: Annotated[str, typer.Argument(help="claude | codex | cursor")],
    write: Annotated[
        bool, typer.Option("--write", help="Write the project config file instead of printing it.")
    ] = False,
    command: Annotated[
        str | None, typer.Option("--command", help='Server command, default "lockdoc serve".')
    ] = None,
    project: ProjectOpt = Path("."),
) -> None:
    """Print (or write) the MCP config for an agent."""
    if agent not in ("claude", "codex", "cursor"):
        out("agent must be claude, codex or cursor")
        raise typer.Exit(2)
    cmd = command.split() if command else None
    text, target, content = installers.instructions(agent, project.resolve(), cmd)  # type: ignore[arg-type]
    if write:
        if target is None or content is None:
            out("already configured; nothing written")
            return
        try:
            installers.check_target(target, project)
        except ValueError as exc:
            out(str(exc))
            raise typer.Exit(1) from exc
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        out(f"wrote {target}")
    else:
        out(text)


@app.command()
def serve(
    project: ProjectOpt = Path("."),
    python: PythonOpt = None,
    allow_import: ImportOpt = False,
    allow_fetch: Annotated[
        bool, typer.Option("--allow-fetch", help="Let api_diff download other versions from PyPI/npm.")
    ] = False,
) -> None:
    """Start the MCP server on stdio."""
    from lockdoc.server import serve as run

    run(project, python, allow_import, allow_fetch)


@app.command()
def check(files: list[Path], project: ProjectOpt = Path("."), python: PythonOpt = None) -> None:
    """Flag third-party APIs in Python files that don't exist, or are deprecated, in the installed versions."""
    from lockdoc.check import check_source, format_findings

    w = ws(project, python)
    total = 0
    for f in files:
        findings = check_source(w, f.read_text(encoding="utf-8"))
        total += len(findings)
        if findings:
            out(format_findings(str(f), findings))
    raise typer.Exit(1 if total else 0)


@app.command(hidden=True)
def hook() -> None:
    """PostToolUse hook: read the event from stdin, check an edited .py file, answer with additionalContext."""
    import json
    import sys

    from lockdoc.check import check_source, format_findings

    try:
        event = json.loads(sys.stdin.read() or "{}")
        file = (event.get("tool_input") or {}).get("file_path") or ""
        if not file.endswith(".py") or not Path(file).is_file():
            return
        w = ws(Path(event.get("cwd") or "."), None)
        findings = check_source(w, Path(file).read_text(encoding="utf-8"))
    except Exception:
        return  # a hook must never break the agent's edit
    if findings:
        out(
            json.dumps(
                {
                    "hookSpecificOutput": {
                        "hookEventName": "PostToolUse",
                        "additionalContext": format_findings(file, findings),
                    }
                }
            )
        )


@app.command()
def version() -> None:
    """Print the lockdoc version."""
    out(__version__)


def main() -> None:
    app()
