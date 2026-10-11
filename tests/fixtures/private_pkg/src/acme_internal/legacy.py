"""Old entry points kept for compatibility."""

from __future__ import annotations

import warnings

from acme_internal.client import Client


def old_connect(url: str) -> Client:
    """Connect the 1.x way.

    .. deprecated:: 2.0
       Use :func:`acme_internal.connect` instead.
    """
    return Client(url)


def fetch_all(client: Client, paths: list[str]) -> list[dict[str, object]]:
    """Fetch many paths."""
    warnings.warn("fetch_all is deprecated; use `Client.get` in a loop", DeprecationWarning, stacklevel=2)
    return [client.get(p) for p in paths]
