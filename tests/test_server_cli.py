from __future__ import annotations

import asyncio
import json

from typer.testing import CliRunner

from lockdoc.cli import app
from lockdoc.server import build
from lockdoc.service import Workspace

from conftest import FIXTURES, needs_env

UV = FIXTURES / "py_uv_project"
runner = CliRunner()


def call(server, name: str, args: dict[str, object]) -> str:  # type: ignore[no-untyped-def]
    result = asyncio.run(server.call_tool(name, args))
    return "".join(getattr(c, "text", "") for c in result.content)


def test_tools_are_registered_with_short_descriptions() -> None:
    server = build(Workspace(UV))
    tools = asyncio.run(server.list_tools())
    names = {t.name for t in tools}
    assert names == {
        "resolve_version",
        "lookup_symbol",
        "search_api",
        "list_deprecated",
        "api_diff",
        "project_overview",
    }
    # Tool definitions are paid for on every request: keep them small.
    total = sum(len(t.description or "") + len(json.dumps(t.input_schema)) for t in tools)
    assert total < 3000, total


@needs_env("py_uv_project")
def test_lookup_over_mcp() -> None:
    server = build(Workspace(UV))
    out = call(server, "lookup_symbol", {"path": "pydantic.BaseModel.model_validate"})
    assert out.startswith("pydantic==2.13.5")
    assert "model_validate(obj: Any" in out


@needs_env("py_uv_project")
def test_api_diff_offline_says_fetch_needed() -> None:
    server = build(Workspace(UV))
    out = call(server, "api_diff", {"package": "pydantic", "from_version": "1.10.13"})
    assert "diff needs network" in out


@needs_env("py_uv_project")
def test_cli_lookup_search_doctor() -> None:
    r = runner.invoke(app, ["lookup", "pydantic.BaseModel.model_validate", "-C", str(UV)])
    assert r.exit_code == 0 and "model_validate(" in r.output
    r = runner.invoke(app, ["search", "serializer", "-p", "pydantic", "-C", str(UV)])
    assert r.exit_code == 0 and "result" in r.output
    r = runner.invoke(app, ["doctor", "-C", str(UV)])
    assert "interpreter:" in r.output and "uv.lock" in r.output


def test_cli_install_prints(tmp_path) -> None:  # type: ignore[no-untyped-def]
    r = runner.invoke(app, ["install", "claude", "-C", str(tmp_path)])
    assert r.exit_code == 0 and "claude mcp add" in r.output
    r = runner.invoke(app, ["install", "cursor", "--write", "-C", str(tmp_path)])
    assert (tmp_path / ".cursor" / "mcp.json").exists()
    r = runner.invoke(app, ["install", "vim", "-C", str(tmp_path)])
    assert r.exit_code == 2


@needs_env("py_uv_project")
def test_tool_output_is_plain_text_not_json() -> None:
    server = build(Workspace(UV))
    out = call(server, "resolve_version", {"package": "pydantic"})
    assert out.startswith("pydantic==2.13.5")
