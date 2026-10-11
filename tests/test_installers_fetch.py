from __future__ import annotations

import io
import json
import tarfile
import tomllib
from pathlib import Path

import pytest

from lockdoc import installers
from lockdoc.diff import fetch


def test_claude_snippet_and_merge(tmp_path: Path) -> None:
    (tmp_path / ".mcp.json").write_text(json.dumps({"mcpServers": {"other": {"command": "x"}}}))
    text, target, content = installers.instructions("claude", tmp_path)
    assert "claude mcp add --scope project lockdoc -- uvx lockdoc serve" in text
    assert target == tmp_path / ".mcp.json"
    data = json.loads(content or "")
    assert data["mcpServers"]["other"] == {"command": "x"}
    assert data["mcpServers"]["lockdoc"] == {"command": "uvx", "args": ["lockdoc", "serve"]}


def test_codex_toml_is_valid(tmp_path: Path) -> None:
    text, target, content = installers.instructions(
        "codex", tmp_path, ["uvx", "--from", "git+https://github.com/sabih424/lockdoc", "lockdoc", "serve"]
    )
    assert "codex mcp add lockdoc --" in text
    parsed = tomllib.loads(content or "")
    assert parsed["mcp_servers"]["lockdoc"]["command"] == "uvx"
    assert target == tmp_path / ".codex" / "config.toml"


def test_cursor_has_stdio_type(tmp_path: Path) -> None:
    _, target, content = installers.instructions("cursor", tmp_path)
    assert target == tmp_path / ".cursor" / "mcp.json"
    assert json.loads(content or "")["mcpServers"]["lockdoc"]["type"] == "stdio"


def test_invalid_existing_json_is_not_overwritten(tmp_path: Path) -> None:
    (tmp_path / ".mcp.json").write_text("{not json")
    with pytest.raises(ValueError):
        installers.instructions("claude", tmp_path)


@pytest.mark.parametrize("url", ["http://pypi.org/x", "https://evil.example/pkg.whl", "file:///etc/passwd"])
def test_fetch_refuses_other_hosts(url: str) -> None:
    with pytest.raises(fetch.FetchError):
        fetch._get(url)


def test_tar_extraction_rejects_path_traversal(tmp_path: Path) -> None:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        data = b"x"
        info = tarfile.TarInfo("../escape.txt")
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))
    buf.seek(0)
    with tarfile.open(fileobj=buf) as tf, pytest.raises(tarfile.FilterError):
        fetch._safe_extract_tar(tf, tmp_path)
    assert not (tmp_path.parent / "escape.txt").exists()
