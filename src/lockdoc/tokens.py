"""Token estimate for output budgets. Signatures and paths run about 3.5 characters per token."""

from __future__ import annotations

CHARS_PER_TOKEN = 3.5
DEFAULT_BUDGET = 800


def estimate(text: str) -> int:
    return int(len(text) / CHARS_PER_TOKEN + 0.999)


def fit(lines: list[str], budget: int, overflow: str = "… (output cut to the {budget}-token budget)") -> str:
    """Join lines until the next one would exceed the budget, then add one overflow line."""
    out: list[str] = []
    used = 0
    for i, line in enumerate(lines):
        cost = estimate(line + "\n")
        if used + cost > budget and i > 0:
            out.append(overflow.format(budget=budget, remaining=len(lines) - i))
            break
        out.append(line)
        used += cost
    return "\n".join(out)
