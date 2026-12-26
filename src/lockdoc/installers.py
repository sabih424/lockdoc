"""MCP config snippets for coding agents (formats checked against each tool's docs, 2026-10-10).

- Claude Code: `claude mcp add [options] <name> -- <command> [args...]`, project file `.mcp.json`
  with an `mcpServers` object.
- Codex CLI: `codex mcp add <name> -- <command>`, or `[mcp_servers.<name>]` in
  `~/.codex/config.toml` (project: `.codex/config.toml`, trusted projects only).
- Cursor: `.cursor/mcp.json` (project) or `~/.cursor/mcp.json`, `mcpServers` with `type: "stdio"`.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

Agent = Literal["claude", "codex", "cursor"]

# The installed command: agents start the version you installed, with no download.
DEFAULT_COMMAND = ["lockdoc", "serve"]

CLAUDE_MD_SNIPPET = """\
## Third-party APIs
Before writing code against a third-party package, call the lockdoc MCP tools
(`lookup_symbol` or `search_api`) to check the API of the version installed here.
If lookup_symbol says "not found", use one of its suggestions instead of guessing."""


def check_target(target: Path, root: Path) -> None:
    """The file to write must be the project's own, not a link to somewhere else."""
    if not target.resolve().is_relative_to(root.resolve()) or target.is_symlink():
        raise ValueError(f"{target} points outside the project; not written")


def server_entry(command: list[str], with_type: bool = False) -> dict[str, object]:
    entry: dict[str, object] = {"command": command[0], "args": command[1:]}
    if with_type:
        entry = {"type": "stdio", **entry}
    return entry


def merged_json(path: Path, entry: dict[str, object]) -> str:
    """Existing JSON config with lockdoc added under mcpServers; other servers untouched."""
    data: dict[str, object] = {}
    if path.exists():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path} is not valid JSON; fix it or edit by hand: {exc}") from exc
    servers = data.get("mcpServers")
    servers = dict(servers) if isinstance(servers, dict) else {}
    servers["lockdoc"] = entry
    data["mcpServers"] = servers
    return json.dumps(data, indent=2) + "\n"


def codex_toml(command: list[str]) -> str:
    args = ", ".join(json.dumps(a) for a in command[1:])
    return f"[mcp_servers.lockdoc]\ncommand = {json.dumps(command[0])}\nargs = [{args}]\n"


def instructions(
    agent: Agent, root: Path, command: list[str] | None = None
) -> tuple[str, Path | None, str | None]:
    """(text to print, file to write if --write, content for that file)."""
    cmd = command or DEFAULT_COMMAND
    shell = " ".join(cmd)
    if agent == "claude":
        target = root / ".mcp.json"
        content = merged_json(target, server_entry(cmd))
        text = (
            f"Add lockdoc to Claude Code for this project:\n\n  claude mcp add --scope project lockdoc -- {shell}\n\n"
            f"or write {target.name} (lockdoc install claude --write):\n\n{content}\n"
            f"Optional, for CLAUDE.md:\n\n{CLAUDE_MD_SNIPPET}\n"
        )
        return text, target, content
    if agent == "codex":
        target = root / ".codex" / "config.toml"
        text = (
            f"Add lockdoc to Codex CLI:\n\n  codex mcp add lockdoc -- {shell}\n\n"
            f"or add to ~/.codex/config.toml (or .codex/config.toml in a trusted project):\n\n{codex_toml(cmd)}\n"
            f"Optional, for AGENTS.md:\n\n{CLAUDE_MD_SNIPPET}\n"
        )
        existing = target.read_text(encoding="utf-8") if target.exists() else ""
        if "[mcp_servers.lockdoc]" in existing:
            return text, None, None
        return text, target, (existing.rstrip() + "\n\n" if existing.strip() else "") + codex_toml(cmd)
    target = root / ".cursor" / "mcp.json"
    content = merged_json(target, server_entry(cmd, with_type=True))
    text = f"Add lockdoc to Cursor for this project: write {target.relative_to(root)} (lockdoc install cursor --write):\n\n{content}"
    return text, target, content
