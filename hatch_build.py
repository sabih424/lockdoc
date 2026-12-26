"""Build hook: bundle the TypeScript sidecar into the wheel.

`ts-sidecar/dist` is git-ignored, so an install straight from git has to build it.
Without npm the wheel is still built: Python packages work, TypeScript lookups say
what is missing.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Any

from hatchling.builders.hooks.plugin.interface import BuildHookInterface


class SidecarHook(BuildHookInterface):
    PLUGIN_NAME = "custom"

    def initialize(self, version: str, build_data: dict[str, Any]) -> None:
        if version == "editable":
            return  # a checkout uses ts-sidecar/dist directly
        sidecar = Path(self.root) / "ts-sidecar"
        dist = sidecar / "dist"
        if not (dist / "index.js").exists():
            self._build(sidecar)
        if self.target_name == "wheel" and (dist / "index.js").exists():
            build_data["force_include"][str(dist)] = "lockdoc/_sidecar"

    def _build(self, sidecar: Path) -> None:
        npm = shutil.which("npm")
        if npm is None:
            self.app.display_warning("npm not found: building lockdoc without TypeScript support")
            return
        for args in (["ci", "--no-audit", "--no-fund"], ["run", "build"]):
            subprocess.run([npm, *args], cwd=sidecar, check=True)
