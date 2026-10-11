"""TypeScript extraction through the Node sidecar on real node_modules."""

from __future__ import annotations

import pytest

from lockdoc.service import Workspace

from conftest import FIXTURES, needs_env, needs_node

pytestmark = needs_node()


@pytest.fixture(scope="module")
def npm() -> Workspace:
    return Workspace(FIXTURES / "node_npm_project")


@needs_env("node_npm_project")
def test_zod_v4_lookup(npm: Workspace) -> None:
    out = npm.lookup("zod:z.string")
    assert out.splitlines()[0] == "zod:4.6.5 (installed; lockfile agrees)"
    assert "function zod:z.string" in out
    assert "string(" in out


@needs_env("node_npm_project")
def test_zod_unknown_member_suggests(npm: Workspace) -> None:
    out = npm.lookup("zod:z.strng")
    assert "did you mean:" in out and "zod:z.string" in out


@needs_env("node_npm_project")
def test_zod_subpath_export(npm: Workspace) -> None:
    out = npm.search("object", package="zod", limit=20)
    assert "zod/v4:" in out or "zod/mini:" in out or "zod:z.object" in out


@needs_env("node_npm_project")
def test_openai_client_class(npm: Workspace) -> None:
    out = npm.lookup("openai:OpenAI")
    assert out.splitlines()[0] == "openai:7.27.0 (installed; lockfile agrees)"
    assert "class openai:OpenAI" in out
    assert "members:" in out


@needs_env("node_npm_project")
def test_jsdoc_deprecations_found(npm: Workspace) -> None:
    out = npm.list_deprecated("openai")
    assert "deprecated symbol" in out


@needs_env("node_pnpm_project")
def test_next_server_subpath_through_pnpm_symlinks() -> None:
    ws = Workspace(FIXTURES / "node_pnpm_project")
    out = ws.lookup("next/server:NextResponse")
    assert out.splitlines()[0] == "next:15.5.27 (installed; lockfile agrees)"
    assert "next/server:NextResponse" in out
    assert "json" in ws.lookup("next/server:NextResponse.json")


@needs_env("node_yarn_project")
def test_zod_v3_with_yarn_classic() -> None:
    out = Workspace(FIXTURES / "node_yarn_project").lookup("zod:z.string")
    assert out.splitlines()[0] == "zod:3.25.76 (installed; lockfile agrees)"


@needs_env("monorepo")
def test_monorepo_workspace_package_uses_hoisted_modules() -> None:
    ws = Workspace(FIXTURES / "monorepo" / "packages" / "web")
    out = ws.lookup("zod:z.string")
    assert out.splitlines()[0] == "zod:4.6.5 (installed; lockfile agrees)"
    assert "- zod:4.6.5" in ws.overview()
