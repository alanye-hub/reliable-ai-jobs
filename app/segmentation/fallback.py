"""Deterministic grouping used when the model's answer is unusable."""

from __future__ import annotations

from app.segmentation.units import Limits, Unit
from app.segmentation.validate import Group


def _ends_paragraph(text: str) -> bool:
    return text.rstrip(" \t").endswith(("\n\n", "\r\n\r\n"))


def fallback_groups(units: list[Unit], limits: Limits) -> list[Group]:
    """Greedy: close a group at the target length, before exceeding the maximum,
    or at a paragraph break once the group has reached the minimum."""
    groups: list[Group] = []
    current: list[Unit] = []
    chars = 0
    for unit in units:
        if current:
            paragraph = _ends_paragraph(current[-1].text)
            if (
                chars + unit.chars > limits.maximum
                or chars >= limits.target
                or (paragraph and chars >= limits.minimum)
            ):
                reason = "paragraph break" if paragraph else "length"
                groups.append(Group(tuple(u.id for u in current), reason, "fallback"))
                current, chars = [], 0
        current.append(unit)
        chars += unit.chars
    if current:
        groups.append(Group(tuple(u.id for u in current), "length", "fallback"))
    return groups
