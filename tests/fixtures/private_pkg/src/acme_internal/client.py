"""The Acme API client."""

from __future__ import annotations

from acme_internal._compat import deprecated

DEFAULT_TIMEOUT = 10.0


class Client:
    """Client for the internal Acme API."""

    def __init__(self, base_url: str, *, timeout: float = DEFAULT_TIMEOUT, retries: int = 3) -> None:
        self.base_url = base_url
        self.timeout = timeout
        self.retries = retries

    def get(self, path: str, params: dict[str, str] | None = None) -> dict[str, object]:
        """Fetch one resource as JSON."""
        return {"path": path, "params": params or {}}

    @deprecated("Client.fetch is deprecated since 2.0; use `Client.get` instead.")
    def fetch(self, path: str) -> dict[str, object]:
        """Fetch one resource (old name)."""
        return self.get(path)

    def close(self) -> None:
        """Release connections."""


def connect(url: str, *, retries: int = 3) -> Client:
    """Create a client for `url`."""
    return Client(url, retries=retries)
