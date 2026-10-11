"""Data that crosses module boundaries. Everything is a pydantic model."""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field

Ecosystem = Literal["python", "node"]
SymbolKind = Literal[
    "module",
    "class",
    "function",
    "method",
    "property",
    "attribute",
    "type_alias",
    "interface",
    "enum",
    "variable",
    "namespace",
]
ParamKind = Literal[
    "positional_only", "positional_or_keyword", "var_positional", "keyword_only", "var_keyword"
]
Extraction = Literal["full", "partial", "failed"]


def normalize_name(name: str) -> str:
    """PEP 503 normalisation for Python distributions; npm names are already canonical."""
    return re.sub(r"[-_.]+", "-", name).lower()


class Param(BaseModel):
    name: str
    kind: ParamKind = "positional_or_keyword"
    annotation: str | None = None
    default: str | None = None


class Deprecation(BaseModel):
    message: str
    since: str | None = None
    replacement: str | None = None
    source: Literal["pep702", "docstring", "warnings_warn", "jsdoc", "runtime"]


class Symbol(BaseModel):
    """One public API item. `path` is how users import it (`pydantic.BaseModel` or `zod:z.string`)."""

    path: str
    name: str
    kind: SymbolKind
    signature: str | None = None
    params: list[Param] = Field(default_factory=list)
    returns: str | None = None
    decorators: list[str] = Field(default_factory=list)
    doc: str | None = None
    deprecation: Deprecation | None = None
    canonical: str | None = None
    # Canonical paths of base classes; inherited members are resolved through them.
    bases: list[str] = Field(default_factory=list)
    file: str | None = None
    line: int | None = None


class PackageSurface(BaseModel):
    ecosystem: Ecosystem
    name: str
    version: str
    extraction: Extraction
    symbols: list[Symbol] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    extract_seconds: float = 0.0
    content_hash: str = ""
    # Names (and compiled modules) whose definitions static analysis can't see.
    incomplete: list[str] = Field(default_factory=list)


class InstalledDist(BaseModel):
    """A distribution found in the project's environment."""

    ecosystem: Ecosystem
    name: str
    version: str
    location: str
    import_names: list[str] = Field(default_factory=list)
    record_hash: str = ""


class LockEntry(BaseModel):
    ecosystem: Ecosystem
    name: str
    version: str
    lockfile: str
    direct: bool = False
    integrity: str | None = None


class PackageRef(BaseModel):
    """What we know about one package after merging lockfiles and the environment."""

    ecosystem: Ecosystem
    name: str
    installed_version: str | None = None
    lockfile_version: str | None = None
    lockfile: str | None = None
    direct: bool = False
    location: str | None = None
    import_names: list[str] = Field(default_factory=list)
    content_hash: str = ""

    @property
    def version(self) -> str | None:
        """The version that actually runs: installed wins over the lockfile."""
        return self.installed_version or self.lockfile_version

    @property
    def mismatch(self) -> bool:
        return (
            self.installed_version is not None
            and self.lockfile_version is not None
            and self.installed_version != self.lockfile_version
        )

    @property
    def source(self) -> str:
        if self.installed_version and self.lockfile_version:
            return (
                "installed; lockfile agrees"
                if not self.mismatch
                else f"installed; lockfile says {self.lockfile_version}"
            )
        if self.installed_version:
            return "installed; not in a lockfile"
        return "lockfile only; not installed"


class DiffEntry(BaseModel):
    kind: Literal[
        "removed",
        "renamed",
        "signature_changed",
        "default_changed",
        "return_changed",
        "kind_changed",
        "added",
    ]
    path: str
    detail: str
    new_path: str | None = None
