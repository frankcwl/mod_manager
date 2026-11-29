"""A tiny, dependency-free reader for Valve's KeyValues (VDF/ACF) text format.

Steam stores library metadata in ``libraryfolders.vdf`` and installed-app
metadata in ``appmanifest_<appid>.acf`` files.  Both use the same format::

    "AppState"
    {
        "appid"      "440"
        "name"       "Team Fortress 2"
        "InstalledDepots"
        {
            "441" { "manifest" "123" }
        }
    }

The parser deliberately keeps every leaf as a string: that is how Steam writes
the format, and callers can convert numbers only where they expect them.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any


class VDFError(ValueError):
    """Raised when a VDF/ACF document is malformed."""


@dataclass(frozen=True)
class _Token:
    kind: str  # "value", "{", or "}"
    value: str
    line: int
    column: int


def _read_quoted(text: str, start: int, line: int, column: int) -> tuple[str, int, int, int]:
    """Read a quoted token starting at ``text[start] == '"'``.

    Returns ``(value, next_index, line, column)``.
    """
    escapes = {"n": "\n", "t": "\t", "r": "\r", "\\": "\\", '"': '"'}
    chars: list[str] = []
    i = start + 1
    n = len(text)
    while i < n:
        char = text[i]
        if char == '"':
            return "".join(chars), i + 1, line, column + 1
        if char == "\\":
            i += 1
            if i >= n:
                break
            escaped = text[i]
            if escaped == "\n":
                line += 1
                column = 0
            else:
                chars.append(escapes.get(escaped, escaped))
                column += 1
            i += 1
            continue
        if char == "\n":
            line += 1
            column = 0
        else:
            column += 1
        chars.append(char)
        i += 1
    raise VDFError(f"unterminated quoted string starting at line {line}, column {column}")


def _tokenize(text: str) -> list[_Token]:
    tokens: list[_Token] = []
    i = 0
    line = 1
    column = 0
    n = len(text)
    if text.startswith("\ufeff"):
        i = 1

    while i < n:
        char = text[i]

        if char in " \t\r":
            i += 1
            column += 1
            continue
        if char == "\n":
            i += 1
            line += 1
            column = 0
            continue
        if char == "/" and i + 1 < n and text[i + 1] == "/":
            while i < n and text[i] != "\n":
                i += 1
            continue
        if char in "{}":
            tokens.append(_Token(char, char, line, column))
            i += 1
            column += 1
            continue
        if char == '"':
            value, i, line, column = _read_quoted(text, i, line, column)
            tokens.append(_Token("value", value, line, column))
            continue

        # Unquoted tokens are uncommon in Steam files, but accepting them
        # makes the reader tolerant of hand-edited VDF files.
        start = i
        start_column = column
        while i < n and text[i] not in " \t\r\n{}":
            if text[i] == "/" and i + 1 < n and text[i + 1] == "/":
                break
            i += 1
            column += 1
        if i == start:
            raise VDFError(f"unexpected character {text[i]!r} at line {line}, column {column}")
        tokens.append(_Token("value", text[start:i], line, start_column))

    return tokens


def parse_vdf(text: str) -> dict[str, Any]:
    """Parse a VDF/ACF document into nested ``dict`` objects."""
    tokens = _tokenize(text)

    def parse_object(index: int) -> tuple[dict[str, Any], int]:
        result: dict[str, Any] = {}
        while index < len(tokens):
            token = tokens[index]
            if token.kind == "}":
                return result, index + 1
            if token.kind != "value":
                raise VDFError(
                    f"expected a key at line {token.line}, column {token.column}, "
                    f"got {token.value!r}"
                )
            key = token.value
            index += 1
            if index >= len(tokens):
                raise VDFError(f"missing value for key {key!r} at end of file")
            value_token = tokens[index]
            if value_token.kind == "{":
                value, index = parse_object(index + 1)
            elif value_token.kind == "value":
                value = value_token.value
                index += 1
            else:
                raise VDFError(
                    f"missing value for key {key!r} at line {value_token.line}, "
                    f"column {value_token.column}"
                )
            result[key] = value
        raise VDFError("unexpected end of file: missing '}'")

    document: dict[str, Any] = {}
    index = 0
    while index < len(tokens):
        if tokens[index].kind != "value":
            raise VDFError(
                f"unexpected {tokens[index].value!r} at line {tokens[index].line}, "
                f"column {tokens[index].column}"
            )
        key = tokens[index].value
        index += 1
        if index >= len(tokens) or tokens[index].kind != "{":
            raise VDFError(f"top-level key {key!r} must contain an object")
        value, index = parse_object(index + 1)
        document[key] = value

    return document


def load_vdf(path: str | Path) -> dict[str, Any]:
    """Load and parse a VDF/ACF file as UTF-8 (with optional BOM)."""
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        raise VDFError(f"{path}: not valid UTF-8: {exc}") from exc
    return parse_vdf(text)
