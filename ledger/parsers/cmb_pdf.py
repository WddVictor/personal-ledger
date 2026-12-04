from __future__ import annotations

import re
from decimal import Decimal
from pathlib import Path

import pymupdf

from ..models import (
    AccountKind,
    AccountRef,
    BillMeta,
    Capabilities,
    Direction,
    ParseResult,
    ParsedRow,
    ParserKey,
    Platform,
)
from .base import FileProbe, ParserSpec
from .registry import register_parser


PARSER_KEY = ParserKey(Platform.CMB, "pdf", "savings")
CAPABILITIES = Capabilities(
    has_summary=False,
    has_payment_method=False,
    has_running_balance=True,
    has_external_id=False,
    has_status=False,
)

HEADER = ["记账日期", "货币", "交易金额", "联机余额", "交易摘要", "对手信息"]
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _clean(line: str) -> str:
    return line.replace("\u3000", " ").strip()


def _header_end(lines: list[str]) -> int | None:
    for index, line in enumerate(lines):
        if all(name in line for name in HEADER):
            return index
    for index in range(len(lines) - len(HEADER) + 1):
        if lines[index : index + len(HEADER)] == HEADER:
            return index + len(HEADER) - 1
    return None


def parse_text_lines(text: str) -> list[list[str]]:
    lines = [_clean(line) for line in text.splitlines() if _clean(line)]
    header_end = _header_end(lines)
    if header_end is None:
        return []
    body = lines[header_end + 1 :]
    expanded: list[str] = []
    for line in body:
        match = re.match(r"^(\d{4}-\d{2}-\d{2})\s+(.+)$", line)
        if match:
            expanded.extend([match.group(1), match.group(2)])
        else:
            expanded.append(line)
    body = expanded
    rows: list[list[str]] = []
    index = 0
    while index < len(body):
        if not DATE_RE.match(body[index]):
            index += 1
            continue
        date = body[index]
        index += 1
        parts: list[str] = []
        while index < len(body) and not DATE_RE.match(body[index]):
            line = body[index]
            if line.startswith("温馨提示") or line.startswith("————"):
                index = len(body)
                break
            parts.append(line)
            index += 1
        if len(parts) == 1 and len(parts[0].split()) >= 5:
            parts = parts[0].split(maxsplit=4)
        if len(parts) < 4:
            continue
        currency, amount, balance, summary = parts[:4]
        counterparty = " ".join(parts[4:]) if len(parts) > 4 else ""
        rows.append([date, currency, amount, balance, summary, counterparty])
    return rows


def parse_table(page: pymupdf.Page) -> list[list[str]]:
    try:
        tables = page.find_tables().tables
    except Exception:
        return []
    rows: list[list[str]] = []
    for table in tables:
        data = table.extract()
        header_at = None
        for index, row in enumerate(data):
            cells = [_clean("" if cell is None else str(cell)) for cell in row]
            if len(cells) >= 6 and all(name in cells[:6] for name in HEADER):
                header_at = index
                break
        if header_at is None:
            continue
        for row in data[header_at + 1 :]:
            cells = [_clean("" if cell is None else str(cell)) for cell in row]
            if len(cells) >= 6 and DATE_RE.match(cells[0]):
                rows.append(cells[:6])
    return rows


def _signed_cents(value: str) -> int:
    text = value.replace(",", "").replace("，", "").strip()
    return int((Decimal(text) * 100).to_integral_value())


def _metadata(text: str) -> BillMeta:
    meta = BillMeta()
    match = re.search(r"账号[：:]\s*(\d+)", text)
    if match:
        meta.account_number = match.group(1)
    match = re.search(r"户\s*名[：:]\s*(\S+)", text)
    if match:
        meta.owner_name = match.group(1)
    match = re.search(r"(\d{4}-\d{2}-\d{2})\s*--\s*(\d{4}-\d{2}-\d{2})", text)
    if match:
        meta.period_start = match.group(1)
        meta.period_end = match.group(2)
    return meta


def parse(path: Path) -> ParseResult:
    doc = pymupdf.open(path)
    try:
        if doc.needs_pass:
            raise ValueError("CMB PDF is password protected")
        first_text = doc[0].get_text()
        meta = _metadata(first_text)
        tail = meta.account_number[-4:] if meta.account_number else ""
        account = AccountRef(AccountKind.BANK_CARD, "招商银行", tail, f"招商银行储蓄卡({tail})")
        raw_rows: list[list[str]] = []
        for page in doc:
            text_rows = parse_text_lines(page.get_text())
            table_rows = parse_table(page)
            raw_rows.extend(text_rows if len(text_rows) >= len(table_rows) else table_rows)
    finally:
        doc.close()

    parsed: list[ParsedRow] = []
    warnings: list[str] = []
    for row in raw_rows:
        date, currency, amount_text, balance_text, summary, counterparty = row
        try:
            signed = _signed_cents(amount_text)
            balance = _signed_cents(balance_text)
        except Exception:
            warnings.append(f"amount parse failed: {date} {amount_text!r} {balance_text!r}")
            continue
        if signed < 0:
            direction = Direction.OUTFLOW
        elif signed > 0:
            direction = Direction.INFLOW
        else:
            direction = Direction.NEUTRAL
        parsed.append(
            ParsedRow(
                platform=Platform.CMB,
                occurred_at=f"{date}T00:00:00",
                amount_cents=abs(signed),
                direction=direction,
                counterparty=counterparty,
                description=summary,
                source_status=summary,
                is_successful=not any(word in summary for word in ("失败", "撤销")),
                funding_account=account,
                time_precision="day",
                balance_after_cents=balance,
                is_refund="退款" in summary,
                raw={"cells": row, "currency": currency},
            )
        )

    return ParseResult(
        parser_key=PARSER_KEY,
        capabilities=CAPABILITIES,
        rows=parsed,
        meta=meta,
        warnings=warnings,
    )


def detect(probe: FileProbe) -> bool:
    return (
        probe.suffix == ".pdf"
        and "招商银行交易流水" in probe.first_page_text
        and "记账日期" in probe.first_page_text
    )


SPEC = ParserSpec(PARSER_KEY, CAPABILITIES, detect, parse)


def register() -> None:
    register_parser(SPEC)


__all__ = ["PARSER_KEY", "SPEC", "detect", "parse", "parse_text_lines", "register"]
