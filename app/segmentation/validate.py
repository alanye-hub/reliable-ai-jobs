"""Check a model's proposed grouping before trusting it."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.segmentation.units import Limits, Unit


class InvalidGrouping(ValueError):
    pass


@dataclass(frozen=True)
class Group:
    unit_ids: tuple[int, ...]
    reason: str
    source: str  # "model" or "fallback"


def validate_groups(units: list[Unit], proposed: Any, limits: Limits) -> list[Group]:
    """Accept the proposal only if it covers every unit exactly once, in order,
    and no group exceeds the length limit. Anything else is rejected as a whole."""
    if not isinstance(proposed, list) or not proposed:
        raise InvalidGrouping("expected a non-empty list of groups")
    by_id = {unit.id: unit for unit in units}
    flattened: list[int] = []
    groups: list[Group] = []
    for item in proposed:
        if not isinstance(item, dict) or not isinstance(item.get("unit_ids"), list):
            raise InvalidGrouping("each group needs a unit_ids list")
        try:
            ids = tuple(int(value) for value in item["unit_ids"])
        except (TypeError, ValueError) as exc:
            raise InvalidGrouping("unit ids must be integers") from exc
        if not ids:
            raise InvalidGrouping("empty group")
        if any(unit_id not in by_id for unit_id in ids):
            raise InvalidGrouping("unknown unit id")
        chars = sum(by_id[unit_id].chars for unit_id in ids)
        if chars > limits.maximum:
            raise InvalidGrouping(f"group of {chars} chars exceeds maximum {limits.maximum}")
        flattened.extend(ids)
        reason = str(item.get("reason") or "semantic").strip()[:80] or "semantic"
        groups.append(Group(ids, reason, "model"))
    if flattened != [unit.id for unit in units]:
        raise InvalidGrouping("unit ids are missing, duplicated or out of order")
    return groups
