from __future__ import annotations

import csv
import io
from decimal import Decimal
from pathlib import Path


def read_text_rows(path: Path) -> list[list[str]]:
    data = Path(path).read_bytes()
    for encoding in ("utf-8-sig", "gb18030", "gbk", "latin-1"):
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        text = data.decode("utf-8", errors="replace")
    return [list(row) for row in csv.reader(io.StringIO(text))]


def find_header(rows: list[list[str]], required: list[str]) -> int:
    for index, row in enumerate(rows):
        normalized = {cell.strip() for cell in row}
        if all(name in normalized for name in required):
            return index
    raise ValueError(f"header not found; required={required!r}")


def to_cents(value: str | int | float | Decimal) -> int:
    if isinstance(value, (int, float, Decimal)):
        return int(Decimal(str(value)) * 100)
    text = str(value).replace(",", "").replace("¥", "").replace("￥", "").strip()
    if not text or text in {"-", "/"}:
        raise ValueError(f"cannot parse amount: {value!r}")
    return int(Decimal(text) * 100)


__all__ = ["find_header", "read_text_rows", "to_cents"]
