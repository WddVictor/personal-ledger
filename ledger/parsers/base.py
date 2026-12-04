from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from ..models import Capabilities, ParseResult, ParsedRow, ParserKey


class UnsupportedFormat(Exception):
    """Raised when no registered parser matches a file."""


@dataclass(frozen=True)
class FileProbe:
    suffix: str
    head_text: str
    sheet_names: list[str]
    first_page_text: str


@dataclass(frozen=True)
class ParserSpec:
    key: ParserKey
    capabilities: Capabilities
    detect: Callable[[FileProbe], bool]
    parse: Callable[[Path], ParseResult]


__all__ = [
    "Capabilities",
    "FileProbe",
    "ParseResult",
    "ParsedRow",
    "ParserKey",
    "ParserSpec",
    "UnsupportedFormat",
]
