from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from lockdoc.check import check_source
from lockdoc.cli import app
from lockdoc.service import Workspace

from conftest import FIXTURES, needs_env

UV = FIXTURES / "py_uv_project"

CODE = """
import pydantic
from pydantic import BaseModel, validator
from pydantic import ModelValidat
from acme_internal import Client


class User(BaseModel):
    name: str


u = User.parse_raw('{"name": "x"}')
u2 = User.model_validate({"name": "x"})
data = pydantic.BaseModel.model_dum
c = Client("http://x")
c.fetch("/a")  # instance attribute: not checked
Client.fetch
import json
json.loads("{}")
"""


@pytest.fixture(scope="module")
def uv() -> Workspace:
    return Workspace(UV)


@needs_env("py_uv_project")
def test_flags_missing_and_deprecated_but_not_valid_or_stdlib(uv: Workspace) -> None:
    findings = {f.path: f for f in check_source(uv, CODE)}
    assert (
        "pydantic.ModelValidat" in findings and "does not exist" in findings["pydantic.ModelValidat"].message
    )
    assert "pydantic.validator" in findings and "deprecated" in findings["pydantic.validator"].message
    assert "pydantic.BaseModel.model_dum" in findings
    assert "did you mean" in findings["pydantic.BaseModel.model_dum"].message
    assert "acme_internal.Client.fetch" in findings  # class attribute access is checked
    assert not any(p.startswith("json") for p in findings)
    assert "pydantic.BaseModel" not in findings
    # `User.parse_raw` goes through a local class: not checked (no type inference).
    assert not any("parse_raw" in p for p in findings)


@needs_env("py_uv_project")
def test_hook_emits_additional_context(tmp_path: Path) -> None:
    f = tmp_path / "x.py"
    f.write_text("from pydantic import validator\n")
    event = {"cwd": str(UV), "tool_name": "Write", "tool_input": {"file_path": str(f)}}
    r = CliRunner().invoke(app, ["hook"], input=json.dumps(event))
    data = json.loads(r.output)
    assert data["hookSpecificOutput"]["hookEventName"] == "PostToolUse"
    assert "pydantic.validator" in data["hookSpecificOutput"]["additionalContext"]


def test_hook_ignores_non_python_and_bad_input() -> None:
    r = CliRunner().invoke(app, ["hook"], input=json.dumps({"tool_input": {"file_path": "/x/readme.md"}}))
    assert r.exit_code == 0 and r.output == ""
    r = CliRunner().invoke(app, ["hook"], input="not json")
    assert r.exit_code == 0 and r.output == ""
