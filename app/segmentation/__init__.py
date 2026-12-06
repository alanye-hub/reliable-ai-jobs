"""Split long text into speakable segments without ever changing the text.

The model decides *where* to break (semantic boundaries). Code guarantees *what*
comes out (every character of the source, in order, exactly once).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Protocol

from app.segmentation.fallback import fallback_groups
from app.segmentation.units import Limits, Unit, batches, split_units
from app.segmentation.validate import InvalidGrouping, validate_groups


class GroupingModel(Protocol):
    def propose_groups(self, units: list[Unit], limits: Limits) -> Any:
        """Return [{"unit_ids": [1, 2], "reason": "..."}, ...]. May raise."""


class IntegrityError(RuntimeError):
    """The output would not reproduce the input. Should be unreachable."""


@dataclass(frozen=True)
class Segment:
    index: int
    text: str
    chars: int
    pause_ms: int
    reason: str
    source: str


@dataclass
class SegmentationResult:
    segments: list[Segment]
    strategy: str  # "model", "mixed" or "fallback"
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "strategy": self.strategy,
            "warnings": self.warnings,
            "segments": [asdict(s) for s in self.segments],
        }


def pause_after(text: str) -> int:
    if text.endswith(("\n\n", "\r\n\r\n")):
        return 480
    stripped = text.rstrip()
    if stripped and (stripped[-1] in "。！？!?；;." or stripped[-1] in "\"'”’」』）》】)"):
        return 320
    return 240


def segment(text: str, model: GroupingModel, *, max_chars: int = 150) -> SegmentationResult:
    limits = Limits.for_maximum(max_chars)
    units = split_units(text, max_unit_chars=min(80, limits.maximum))
    groups = []
    warnings: list[str] = []
    fallback_batches = 0
    all_batches = batches(units)
    for number, batch in enumerate(all_batches, start=1):
        try:
            groups.extend(validate_groups(batch, model.propose_groups(batch, limits), limits))
        except Exception as exc:  # noqa: BLE001 - any model failure degrades to rules
            fallback_batches += 1
            groups.extend(fallback_groups(batch, limits))
            kind = "invalid grouping" if isinstance(exc, InvalidGrouping) else "model error"
            warnings.append(f"batch {number}: {kind} ({exc}); used sentence-boundary fallback")

    by_id = {unit.id: unit for unit in units}
    segments = []
    for index, group in enumerate(groups, start=1):
        body = "".join(by_id[unit_id].text for unit_id in group.unit_ids)
        segments.append(
            Segment(index, body, len(body), pause_after(body), group.reason, group.source)
        )
    if segments:
        last = segments[-1]
        segments[-1] = Segment(last.index, last.text, last.chars, 0, last.reason, last.source)

    # Final guarantee, independent of everything above.
    if "".join(s.text for s in segments) != text:
        raise IntegrityError("segments do not reproduce the source text")

    if fallback_batches == 0:
        strategy = "model"
    elif fallback_batches == len(all_batches):
        strategy = "fallback"
    else:
        strategy = "mixed"
    return SegmentationResult(segments, strategy, warnings)
