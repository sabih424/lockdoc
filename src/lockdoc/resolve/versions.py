"""Merge lockfile entries with what is installed. Installed wins: that is what runs."""

from __future__ import annotations

import hashlib

from lockdoc.models import InstalledDist, LockEntry, PackageRef


def merge(installed: list[InstalledDist], locked: list[LockEntry]) -> list[PackageRef]:
    refs: dict[tuple[str, str], PackageRef] = {}
    for lock in locked:
        key = (lock.ecosystem, lock.name)
        if key in refs:
            # First lockfile wins; a later one only upgrades `direct`.
            if lock.direct and not refs[key].direct:
                refs[key] = refs[key].model_copy(update={"direct": True})
            continue
        refs[key] = PackageRef(
            ecosystem=lock.ecosystem,
            name=lock.name,
            lockfile_version=lock.version,
            lockfile=lock.lockfile,
            direct=lock.direct,
            content_hash=lock.integrity or "",
        )
    for dist in installed:
        key = (dist.ecosystem, dist.name)
        ref = refs.get(key) or PackageRef(ecosystem=dist.ecosystem, name=dist.name)
        refs[key] = ref.model_copy(
            update={
                "installed_version": dist.version,
                "location": dist.location,
                "import_names": dist.import_names,
                # The install location is part of the key, so one project's files never answer for another's.
                "content_hash": dist.record_hash
                + (":" + ref.content_hash if ref.content_hash else "")
                + "@"
                + hashlib.sha256(dist.location.encode()).hexdigest()[:12],
            }
        )
    return sorted(refs.values(), key=lambda r: (r.ecosystem, r.name))


def major(version: str | None) -> int | None:
    if not version:
        return None
    head = version.split(".", 1)[0].lstrip("v")
    return int(head) if head.isdigit() else None
