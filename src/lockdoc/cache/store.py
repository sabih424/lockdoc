"""SQLite cache of extracted API surfaces, with an FTS5 index for search.

Keyed by (ecosystem, name, version, content_hash): the content hash comes from
the installed metadata (RECORD / package.json), the lockfile integrity and the
install location: a reinstall is a cache miss, and projects don't share entries.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
from collections.abc import Sequence
from pathlib import Path

from lockdoc.models import PackageSurface, Symbol

# Bump when the table layout or what extraction produces changes: old caches are dropped.
SCHEMA_VERSION = 5


def default_cache_dir() -> Path:
    if env := os.environ.get("LOCKDOC_CACHE_DIR"):
        return Path(env)
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "lockdoc"


class Store:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or default_cache_dir() / "lockdoc.db"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self.db = sqlite3.connect(self.path, check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.fts = self._has_fts5()
        self._migrate()

    def _has_fts5(self) -> bool:
        try:
            self.db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS temp._fts_probe USING fts5(x)")
            self.db.execute("DROP TABLE temp._fts_probe")
            return True
        except sqlite3.OperationalError:
            return False

    def _migrate(self) -> None:
        with self._lock, self.db:
            version = self.db.execute("PRAGMA user_version").fetchone()[0]
            if version != SCHEMA_VERSION:
                for t in ("symbols_fts", "symbols", "packages"):
                    self.db.execute(f"DROP TABLE IF EXISTS {t}")
            self.db.execute(
                """CREATE TABLE IF NOT EXISTS packages(
                    id INTEGER PRIMARY KEY, ecosystem TEXT, name TEXT, version TEXT, content_hash TEXT,
                    extraction TEXT, errors TEXT, incomplete TEXT, extract_seconds REAL, created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(ecosystem, name, version, content_hash))"""
            )
            self.db.execute(
                """CREATE TABLE IF NOT EXISTS symbols(
                    id INTEGER PRIMARY KEY, package_id INTEGER REFERENCES packages(id) ON DELETE CASCADE,
                    path TEXT, name TEXT, kind TEXT, deprecated INTEGER, canonical TEXT, data TEXT)"""
            )
            self.db.execute("CREATE INDEX IF NOT EXISTS symbols_pkg_path ON symbols(package_id, path)")
            self.db.execute("CREATE INDEX IF NOT EXISTS symbols_pkg_canon ON symbols(package_id, canonical)")
            if self.fts:
                self.db.execute(
                    "CREATE VIRTUAL TABLE IF NOT EXISTS symbols_fts USING fts5(path, name, doc, tokenize='unicode61 tokenchars ''_''')"
                )
            self.db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")

    def _package_id(self, ecosystem: str, name: str, version: str, content_hash: str) -> int | None:
        row = self.db.execute(
            "SELECT id FROM packages WHERE ecosystem=? AND name=? AND version=? AND content_hash=?",
            (ecosystem, name, version, content_hash),
        ).fetchone()
        return int(row[0]) if row else None

    def get(self, ecosystem: str, name: str, version: str, content_hash: str) -> PackageSurface | None:
        with self._lock:
            pid = self._package_id(ecosystem, name, version, content_hash)
            if pid is None:
                return None
            meta = self.db.execute(
                "SELECT extraction, errors, extract_seconds, incomplete FROM packages WHERE id=?", (pid,)
            ).fetchone()
            rows = self.db.execute(
                "SELECT data FROM symbols WHERE package_id=? ORDER BY id", (pid,)
            ).fetchall()
        return PackageSurface(
            ecosystem=ecosystem,  # type: ignore[arg-type]
            name=name,
            version=version,
            extraction=meta[0],
            errors=json.loads(meta[1]),
            extract_seconds=meta[2],
            incomplete=json.loads(meta[3] or "[]"),
            content_hash=content_hash,
            symbols=[Symbol.model_validate_json(r[0]) for r in rows],
        )

    def meta(
        self, ecosystem: str, name: str, version: str, content_hash: str
    ) -> tuple[int, PackageSurface] | None:
        """Package id plus a symbol-less surface (for headers), without loading every symbol."""
        with self._lock:
            pid = self._package_id(ecosystem, name, version, content_hash)
            if pid is None:
                return None
            row = self.db.execute("SELECT extraction, errors FROM packages WHERE id=?", (pid,)).fetchone()
        return pid, PackageSurface(
            ecosystem=ecosystem,  # type: ignore[arg-type]
            name=name,
            version=version,
            extraction=row[0],
            errors=json.loads(row[1]),
            content_hash=content_hash,
        )

    def symbol(self, pid: int, path: str) -> Symbol | None:
        with self._lock:
            row = self.db.execute(
                "SELECT data FROM symbols WHERE package_id=? AND path=?", (pid, path)
            ).fetchone()
        return Symbol.model_validate_json(row[0]) if row else None

    def public_path(self, pid: int, canonical: str) -> str | None:
        with self._lock:
            row = self.db.execute(
                "SELECT path FROM symbols WHERE package_id=? AND canonical=? ORDER BY length(path) LIMIT 1",
                (pid, canonical),
            ).fetchone()
        return str(row[0]) if row else None

    def children(self, pid: int, prefix: str) -> list[Symbol]:
        """Direct members of `prefix` (one more path segment), via an index range scan."""
        lo = prefix + "."
        with self._lock:
            rows = self.db.execute(
                "SELECT path, data FROM symbols WHERE package_id=? AND path > ? AND path < ? ORDER BY id",
                (pid, lo, lo + chr(0x10FFFF)),
            ).fetchall()
        return [Symbol.model_validate_json(d) for p, d in rows if "." not in p[len(lo) :]]

    def put(self, s: PackageSurface) -> None:
        # Failed extractions are not cached as success: they are retried next time.
        if s.extraction == "failed":
            return
        with self._lock, self.db:
            old = self._package_id(s.ecosystem, s.name, s.version, s.content_hash)
            if old is not None:
                self._delete(old)
            # Drop older entries for the same package version at the same location (e.g. after a reinstall).
            _, _, where = s.content_hash.rpartition("@")
            for pid, content_hash in self.db.execute(
                "SELECT id, content_hash FROM packages WHERE ecosystem=? AND name=? AND version=?",
                (s.ecosystem, s.name, s.version),
            ).fetchall():
                if ("@" in content_hash or "@" in s.content_hash) and not content_hash.endswith("@" + where):
                    continue
                self._delete(pid)
            cur = self.db.execute(
                "INSERT INTO packages(ecosystem, name, version, content_hash, extraction, errors, extract_seconds, incomplete) VALUES (?,?,?,?,?,?,?,?)",
                (
                    s.ecosystem,
                    s.name,
                    s.version,
                    s.content_hash,
                    s.extraction,
                    json.dumps(s.errors),
                    s.extract_seconds,
                    json.dumps(s.incomplete),
                ),
            )
            pid = int(cur.lastrowid or 0)
            for sym in s.symbols:
                c = self.db.execute(
                    "INSERT INTO symbols(package_id, path, name, kind, deprecated, canonical, data) VALUES (?,?,?,?,?,?,?)",
                    (
                        pid,
                        sym.path,
                        sym.name,
                        sym.kind,
                        1 if sym.deprecation else 0,
                        sym.canonical,
                        sym.model_dump_json(exclude_defaults=True),
                    ),
                )
                if self.fts:
                    self.db.execute(
                        "INSERT INTO symbols_fts(rowid, path, name, doc) VALUES (?,?,?,?)",
                        (c.lastrowid, _split_path(sym.path), _split_ident(sym.name), sym.doc or ""),
                    )

    def _delete(self, pid: int) -> None:
        if self.fts:
            self.db.execute(
                "DELETE FROM symbols_fts WHERE rowid IN (SELECT id FROM symbols WHERE package_id=?)", (pid,)
            )
        self.db.execute("DELETE FROM symbols WHERE package_id=?", (pid,))
        self.db.execute("DELETE FROM packages WHERE id=?", (pid,))

    def search(self, query: str, package_ids: list[int], limit: int) -> list[tuple[Symbol, float]]:
        terms = [t for t in re.findall(r"[A-Za-z0-9]+", query.lower()) if t]
        if not terms or not package_ids:
            return []
        marks = ",".join("?" * len(package_ids))
        with self._lock:
            if self.fts:
                match = " OR ".join(f'"{t}"*' for t in terms)
                rows = self.db.execute(
                    f"""SELECT s.data, bm25(symbols_fts, 2.0, 5.0, 1.0) AS rank FROM symbols_fts
                        JOIN symbols s ON s.id = symbols_fts.rowid
                        WHERE symbols_fts MATCH ? AND s.package_id IN ({marks})
                        ORDER BY rank LIMIT ?""",
                    (match, *package_ids, limit * 8),
                ).fetchall()
                scored = [(Symbol.model_validate_json(d), -float(r)) for d, r in rows]
            else:
                like = " OR ".join("lower(s.path) LIKE ?" for _ in terms)
                rows = self.db.execute(
                    f"SELECT s.data FROM symbols s WHERE s.package_id IN ({marks}) AND ({like}) LIMIT ?",
                    (*package_ids, *[f"%{t}%" for t in terms], limit * 8),
                ).fetchall()
                scored = [(Symbol.model_validate_json(d), 1.0) for (d,) in rows]
        return rerank(scored, terms)[:limit]

    def ids_for(self, keys: Sequence[tuple[str, str, str, str]]) -> list[int]:
        with self._lock:
            return [pid for k in keys if (pid := self._package_id(*k)) is not None]

    def close(self) -> None:
        self.db.close()


LEGACY = {"v1", "compat", "_compat", "legacy", "deprecated", "_deprecated"}


def _split_ident(name: str) -> str:
    """`model_validate_json` / `modelValidateJson` -> searchable words too."""
    words = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", name).replace("_", " ")
    return f"{name} {words}"


def _split_path(path: str) -> str:
    return " ".join(_split_ident(p) for p in re.split(r"[.:/]", path))


def rerank(scored: list[tuple[Symbol, float]], terms: list[str]) -> list[tuple[Symbol, float]]:
    """bm25 plus small, explainable boosts: exact name hits, shallow paths, not deprecated."""
    out = []
    for sym, base in scored:
        score = base
        name = sym.name.lower()
        if name in terms or name.replace("_", "") == "".join(terms):
            score += 3.0
        elif all(t in name for t in terms):
            score += 1.5
        score -= 0.15 * sym.path.count(".")
        if sym.kind in ("method", "property", "attribute"):
            score -= 0.2
        if sym.deprecation:
            score -= 1.0
        # Legacy namespaces kept for migration (pydantic.v1, *.compat) should not outrank the current API.
        if any(seg in LEGACY for seg in sym.path.replace(":", ".").split(".")):
            score -= 2.0
        out.append((sym, score))
    out.sort(key=lambda x: -x[1])
    return out


def deprecated_of(store: Store, package_id: int) -> list[Symbol]:
    rows = store.db.execute(
        "SELECT data FROM symbols WHERE package_id=? AND deprecated=1 ORDER BY path", (package_id,)
    ).fetchall()
    return [Symbol.model_validate_json(r[0]) for r in rows]
