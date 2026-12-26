"""Download an old release to diff against. The only network code in lockdoc.

Runs only when the user or agent asks for a diff with fetching enabled. Talks
to pypi.org / files.pythonhosted.org / registry.npmjs.org only, verifies the
published sha256 (PyPI) or sha512 integrity (npm), and extracts with path
checks into the cache.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import re
import shutil
import tarfile
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

from lockdoc.cache.store import default_cache_dir

ALLOWED_HOSTS = {"pypi.org", "files.pythonhosted.org", "registry.npmjs.org"}
MAX_BYTES = 100 * 1024 * 1024
MAX_UNPACKED_BYTES = 500 * 1024 * 1024
MAX_MEMBERS = 50_000
TIMEOUT_S = 30
VERSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9.+!_-]{0,99}")
NAME = re.compile(r"(?:@[A-Za-z0-9][A-Za-z0-9._-]*/)?[A-Za-z0-9_][A-Za-z0-9._-]*")


class FetchError(Exception):
    pass


def _check_url(url: str) -> None:
    host = urllib.parse.urlparse(url).hostname or ""
    if urllib.parse.urlparse(url).scheme != "https" or host not in ALLOWED_HOSTS:
        raise FetchError(f"refusing to fetch from {host or url}")


class _SameHosts(urllib.request.HTTPRedirectHandler):
    """Redirects get the same https and host check as the first URL."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        _check_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _get(url: str) -> bytes:
    _check_url(url)
    req = urllib.request.Request(
        url, headers={"User-Agent": "lockdoc (+https://github.com/sabih424/lockdoc)"}
    )
    with urllib.request.build_opener(_SameHosts).open(req, timeout=TIMEOUT_S) as resp:
        data: bytes = resp.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise FetchError(f"{url} is larger than {MAX_BYTES // (1024 * 1024)} MB")
    return data


def _check_size(sizes: list[int]) -> None:
    if len(sizes) > MAX_MEMBERS or sum(sizes) > MAX_UNPACKED_BYTES:
        raise FetchError("archive unpacks to too many files or bytes")


def _safe_extract_zip(zf: zipfile.ZipFile, dest: Path) -> None:
    _check_size([m.file_size for m in zf.infolist()])
    for member in zf.infolist():
        target = (dest / member.filename).resolve()
        if not target.is_relative_to(dest.resolve()):
            raise FetchError(f"unsafe path in archive: {member.filename}")
    zf.extractall(dest)


def _safe_extract_tar(tf: tarfile.TarFile, dest: Path) -> None:
    _check_size([m.size for m in tf])
    tf.extractall(dest, filter="data")  # rejects absolute paths, .., links outside, devices


def dists_dir() -> Path:
    d = default_cache_dir() / "dists"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _dest(ecosystem: str, name: str, version: str) -> Path:
    """Cache folder of one release. Name and version come from tool arguments, so both are checked."""
    if not NAME.fullmatch(name) or not VERSION.fullmatch(version):
        raise FetchError(f"not a package version: {name[:80]!r} {version[:80]!r}")
    return dists_dir() / ecosystem / f"{name.replace('/', '__')}-{version}"


def fetch_python(name: str, version: str) -> tuple[Path, str]:
    """Extracted release and its sha256. Prefers a wheel (sources are the same on every platform)."""
    dest = _dest("pypi", name, version)
    marker = dest / ".lockdoc-sha256"
    if marker.exists():
        return _python_root(dest), marker.read_text().strip()
    meta = json.loads(
        _get(f"https://pypi.org/pypi/{urllib.parse.quote(name)}/{urllib.parse.quote(version, safe='')}/json")
    )
    files = [f for f in meta.get("urls", []) if not f.get("yanked")]
    wheels = [f for f in files if f["packagetype"] == "bdist_wheel"]
    pure = [f for f in wheels if f["filename"].endswith("-none-any.whl")]
    linux = [f for f in wheels if "manylinux" in f["filename"] and "x86_64" in f["filename"]]
    sdists = [f for f in files if f["packagetype"] == "sdist"]
    pick = (pure or linux or wheels or sdists or [None])[0]
    if pick is None:
        raise FetchError(f"no files published for {name}=={version}")
    data = _get(pick["url"])
    digest = hashlib.sha256(data).hexdigest()
    if digest != pick["digests"]["sha256"]:
        raise FetchError(f"sha256 mismatch for {pick['filename']}")
    tmp = dest.with_name(dest.name + ".tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    if pick["filename"].endswith(".whl") or pick["filename"].endswith(".zip"):
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            _safe_extract_zip(zf, tmp)
    else:
        with tarfile.open(fileobj=io.BytesIO(data)) as tf:
            _safe_extract_tar(tf, tmp)
    (tmp / ".lockdoc-sha256").write_text(digest)
    shutil.rmtree(dest, ignore_errors=True)
    tmp.rename(dest)
    return _python_root(dest), digest


def _python_root(dest: Path) -> Path:
    """Directory to put on the search path: the wheel root, or an sdist's src/ or top folder."""
    subdirs = [p for p in dest.iterdir() if p.is_dir()]
    if any(p.name.endswith(".dist-info") for p in subdirs):
        return dest
    if len(subdirs) == 1:
        top = subdirs[0]
        return top / "src" if (top / "src").is_dir() else top
    return dest


def fetch_node(name: str, version: str) -> tuple[Path, str]:
    dest = _dest("npm", name, version)
    marker = dest / ".lockdoc-integrity"
    if marker.exists():
        return dest / "package", marker.read_text().strip()
    meta = json.loads(
        _get(
            f"https://registry.npmjs.org/{urllib.parse.quote(name, safe='@')}/{urllib.parse.quote(version, safe='')}"
        )
    )
    dist = meta.get("dist") or {}
    url, integrity = dist.get("tarball"), dist.get("integrity")
    if not url or not integrity or not str(integrity).startswith("sha512-"):
        raise FetchError(f"{name}@{version}: registry gave no tarball with sha512 integrity")
    data = _get(url)
    if base64.b64encode(hashlib.sha512(data).digest()).decode() != integrity.split("-", 1)[1]:
        raise FetchError(f"integrity mismatch for {name}@{version}")
    tmp = dest.with_name(dest.name + ".tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    with tarfile.open(fileobj=io.BytesIO(data)) as tf:
        _safe_extract_tar(tf, tmp)
    # npm tarballs unpack into a top-level folder, usually "package/".
    tops = [p for p in tmp.iterdir() if p.is_dir()]
    if len(tops) == 1 and tops[0].name != "package":
        tops[0].rename(tmp / "package")
    (tmp / ".lockdoc-integrity").write_text(integrity)
    shutil.rmtree(dest, ignore_errors=True)
    tmp.rename(dest)
    return dest / "package", integrity


def cached_python(name: str, version: str) -> tuple[Path, str] | None:
    dest = _dest("pypi", name, version)
    marker = dest / ".lockdoc-sha256"
    return (_python_root(dest), marker.read_text().strip()) if marker.exists() else None


def cached_node(name: str, version: str) -> tuple[Path, str] | None:
    dest = _dest("npm", name, version)
    marker = dest / ".lockdoc-integrity"
    return (dest / "package", marker.read_text().strip()) if marker.exists() else None
