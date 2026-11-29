"""Small text-table helpers with East Asian display-width support."""

from __future__ import annotations

import unicodedata
from collections.abc import Mapping, Sequence, Set


def display_width(text: str) -> int:
    width = 0
    for char in text:
        if unicodedata.combining(char):
            continue
        width += 2 if unicodedata.east_asian_width(char) in ("W", "F") else 1
    return width


def truncate(text: str, limit: int) -> str:
    if display_width(text) <= limit:
        return text
    if limit <= 1:
        return "…"[:limit]
    result: list[str] = []
    width = 0
    for char in text:
        char_width = (
            0
            if unicodedata.combining(char)
            else 2 if unicodedata.east_asian_width(char) in ("W", "F") else 1
        )
        if width + char_width > limit - 1:
            break
        result.append(char)
        width += char_width
    return "".join(result) + "…"


def pad(text: str, width: int, *, right: bool = False) -> str:
    text = truncate(text, width)
    padding = " " * max(0, width - display_width(text))
    return padding + text if right else text + padding


def render_table(
    headers: Sequence[str],
    rows: Sequence[Sequence[str]],
    right_aligned: Set[int] | None = None,
    max_widths: Mapping[int, int] | None = None,
) -> str:
    """Render a plain-text table; columns are sized to their widest cell."""
    right_aligned = right_aligned or set()
    max_widths = max_widths or {}
    widths: list[int] = []
    for index, header in enumerate(headers):
        header_width = display_width(header)
        data_width = 0
        for row in rows:
            data_width = max(data_width, display_width(row[index]))
        data_width = min(data_width, max_widths.get(index, 10_000))
        widths.append(max(header_width, data_width))

    lines = [
        "  ".join(
            pad(header, widths[index], right=index in right_aligned)
            for index, header in enumerate(headers)
        ).rstrip()
    ]
    for row in rows:
        lines.append(
            "  ".join(
                pad(cell, widths[index], right=index in right_aligned)
                for index, cell in enumerate(row)
            ).rstrip()
        )
    return "\n".join(lines)
