"""Split text into small numbered units ("atomic sentences").

The model never sees free text it could rewrite. It only sees these units and
answers with groups of unit ids. Works for Chinese and English punctuation.
"""

from __future__ import annotations

from dataclasses import dataclass

STRONG_ENDINGS = set("。！？!?；;")
CLOSING_MARKS = set("\"')]”’」』）》】")
MINOR_ENDINGS = set("，,、：:")


@dataclass(frozen=True)
class Limits:
    minimum: int
    target: int
    maximum: int

    @classmethod
    def for_maximum(cls, maximum: int) -> Limits:
        if not 50 <= maximum <= 500:
            raise ValueError("max_segment_chars must be between 50 and 500")
        return cls(
            minimum=max(30, round(maximum * 0.4)),
            target=max(40, round(maximum * 0.8)),
            maximum=maximum,
        )


@dataclass(frozen=True)
class Unit:
    id: int
    text: str

    @property
    def chars(self) -> int:
        return len(self.text)


def _is_strong_end(text: str, index: int) -> bool:
    char = text[index]
    if char in STRONG_ENDINGS:
        return True
    # An English full stop ends a sentence only when followed by whitespace or the end,
    # so "3.14" and "e.g.foo" are not split.
    return char == "." and (index + 1 == len(text) or text[index + 1].isspace())


def _preferred_cut(text: str, start: int, end: int, maximum: int) -> int:
    """Within an over-long run, cut after the last comma-like mark in the back half."""
    earliest = start + max(1, maximum // 2)
    for index in range(end - 1, earliest - 1, -1):
        if text[index] in MINOR_ENDINGS or text[index] in STRONG_ENDINGS or text[index] == " ":
            return index + 1
    return end


def _append_limited(parts: list[str], value: str, maximum: int) -> None:
    while len(value) > maximum:
        cut = _preferred_cut(value, 0, maximum, maximum)
        parts.append(value[:cut])
        value = value[cut:]
    if value:
        parts.append(value)


def split_units(text: str, *, max_unit_chars: int) -> list[Unit]:
    parts: list[str] = []
    start = index = 0
    length = len(text)
    while index < length:
        end = index + 1
        boundary = False
        if _is_strong_end(text, index):
            while end < length and text[end] in CLOSING_MARKS:
                end += 1
            while end < length and text[end] in " \t":
                end += 1
            while end < length and text[end] in "\r\n":
                end += 1
            boundary = True
        elif text[index] in "\r\n":
            newline_end = end
            while newline_end < length and text[newline_end] in "\r\n":
                newline_end += 1
            if newline_end - index >= 2:  # blank line = paragraph break
                end, boundary = newline_end, True
        if boundary:
            _append_limited(parts, text[start:end], max_unit_chars)
            start = index = end
            continue
        if index + 1 - start >= max_unit_chars:
            cut = _preferred_cut(text, start, index + 1, max_unit_chars)
            _append_limited(parts, text[start:cut], max_unit_chars)
            start = index = cut
            continue
        index += 1
    if start < length:
        _append_limited(parts, text[start:], max_unit_chars)
    return [Unit(id=i, text=part) for i, part in enumerate(parts, start=1)]


def batches(units: list[Unit], *, max_chars: int = 7_500, max_units: int = 80) -> list[list[Unit]]:
    """Keep each model request small; a failed batch only falls back locally."""
    result: list[list[Unit]] = []
    current: list[Unit] = []
    chars = 0
    for unit in units:
        if current and (chars + unit.chars > max_chars or len(current) >= max_units):
            result.append(current)
            current, chars = [], 0
        current.append(unit)
        chars += unit.chars
    if current:
        result.append(current)
    return result
