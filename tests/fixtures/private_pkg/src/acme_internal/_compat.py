from collections.abc import Callable
from typing import TypeVar

F = TypeVar("F", bound=Callable[..., object])


def deprecated(message: str) -> Callable[[F], F]:
    """Stand-in for typing_extensions.deprecated (PEP 702), so the fixture has no dependencies."""

    def wrap(fn: F) -> F:
        return fn

    return wrap
