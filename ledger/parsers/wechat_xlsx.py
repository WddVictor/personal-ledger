from __future__ import annotations

import re
from pathlib import Path

from openpyxl import load_workbook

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
from .tabular import to_cents


PARSER_KEY = ParserKey(Platform.WECHAT, "xlsx", "personal")
CAPABILITIES = Capabilities(
    has_summary=True,
    has_payment_method=True,
    has_running_balance=False,
    has_external_id=True,
    has_status=True,
)

REQUIRED_HEADERS = [
    "交易时间",
    "交易类型",
    "交易对方",
    "商品",
    "收/支",
    "金额(元)",
    "支付方式",
    "当前状态",
    "交易单号",
    "商户单号",
    "备注",
]


def _text(value: object) -> str:
    return "" if value is None else str(value).strip()


def _tail(raw: str) -> str:
    match = re.search(r"[\(（](\d{4})[\)）]", raw)
    return match.group(1) if match else ""


def _funding_account(raw: str) -> AccountRef | None:
    raw = (raw or "").strip()
    if raw in {"", "/"}:
        return None
    if "信用卡" in raw:
        institution = "招商银行" if "招商" in raw else raw.split("信用卡")[0]
        return AccountRef(AccountKind.CREDIT_CARD, institution, _tail(raw), raw)
    if "储蓄卡" in raw:
        institution = "招商银行" if "招商" in raw else raw.split("储蓄卡")[0]
        return AccountRef(AccountKind.BANK_CARD, institution, _tail(raw), raw)
    if "零钱通" in raw:
        return AccountRef(AccountKind.INVESTMENT, "微信", "", "零钱通")
    if "零钱" in raw:
        return AccountRef(AccountKind.WECHAT_WALLET, "微信", "", "微信零钱")
    return None


def _parse_meta(rows: list[tuple]) -> BillMeta:
    meta = BillMeta()
    for row in rows[:17]:
        line = " ".join(_text(cell) for cell in row if _text(cell))
        if not line:
            continue
        match = re.search(r"共\s*(\d+)\s*笔记录", line)
        if match:
            meta.declared_count = int(match.group(1))
        match = re.search(r"收入[：:]\s*(\d+)\s*笔\s*([\d,.]+)\s*元", line)
        if match:
            meta.extra["declared_income_count"] = int(match.group(1))
            meta.declared_income_cents = to_cents(match.group(2))
        match = re.search(r"支出[：:]\s*(\d+)\s*笔\s*([\d,.]+)\s*元", line)
        if match:
            meta.extra["declared_expense_count"] = int(match.group(1))
            meta.declared_expense_cents = to_cents(match.group(2))
        match = re.search(r"中性交易[：:]\s*(\d+)\s*笔\s*([\d,.]+)\s*元", line)
        if match:
            meta.extra["declared_neutral_count"] = int(match.group(1))
            meta.declared_neutral_cents = to_cents(match.group(2))
        match = re.search(r"起始时间[：:]\s*\[?([0-9-]+ [0-9:]+)\]?", line)
        if match:
            meta.period_start = match.group(1)
        match = re.search(r"终止时间[：:]\s*\[?([0-9-]+ [0-9:]+)\]?", line)
        if match:
            meta.period_end = match.group(1)
    return meta


def _find_header(rows: list[tuple]) -> int:
    for index, row in enumerate(rows[:30]):
        values = {_text(cell) for cell in row}
        if all(name in values for name in REQUIRED_HEADERS):
            return index
    raise ValueError("WeChat header not found")


def parse(path: Path) -> ParseResult:
    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        ws = wb[wb.sheetnames[0]]
        rows = list(ws.iter_rows(values_only=True))
    finally:
        wb.close()

    header_index = _find_header(rows)
    header = [_text(cell) for cell in rows[header_index]]
    index = {name: position for position, name in enumerate(header)}
    meta = _parse_meta(rows)
    parsed: list[ParsedRow] = []
    warnings: list[str] = []

    for row in rows[header_index + 1 :]:
        time_value = _text(row[index["交易时间"]])
        if not time_value:
            continue
        direction_raw = _text(row[index["收/支"]])
        if direction_raw == "收入":
            direction = Direction.INFLOW
        elif direction_raw == "支出":
            direction = Direction.OUTFLOW
        elif direction_raw in {"", "/"}:
            direction = Direction.NEUTRAL
        else:
            warnings.append(f"unknown direction: {direction_raw!r}")
            direction = Direction.NEUTRAL
        status = _text(row[index["当前状态"]])
        pay_method = _text(row[index["支付方式"]])
        funding = _funding_account(pay_method)
        if funding is None and pay_method not in {"", "/"}:
            warnings.append(f"unknown payment method: {pay_method!r}")
        channel = funding if funding and funding.kind in {
            AccountKind.WECHAT_WALLET,
            AccountKind.INVESTMENT,
        } else None
        trans_type = _text(row[index["交易类型"]])
        is_refund = "退款" in status or "退款" in trans_type
        parsed.append(
            ParsedRow(
                platform=Platform.WECHAT,
                occurred_at=time_value,
                amount_cents=to_cents(row[index["金额(元)"]]),
                direction=direction,
                counterparty=_text(row[index["交易对方"]]),
                description=_text(row[index["商品"]]),
                source_status=status,
                is_successful=("失败" not in status and "关闭" not in status),
                channel_account=channel,
                funding_account=funding,
                external_id=_text(row[index["交易单号"]]),
                merchant_order_id=_text(row[index["商户单号"]]),
                pay_method_raw=pay_method,
                is_refund=is_refund,
                raw=dict(zip(header, row)),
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
        probe.suffix == ".xlsx"
        and "微信支付账单明细" in probe.head_text
        and "交易时间" in probe.head_text
    )


SPEC = ParserSpec(PARSER_KEY, CAPABILITIES, detect, parse)


def register() -> None:
    register_parser(SPEC)


__all__ = ["PARSER_KEY", "SPEC", "detect", "parse", "register"]
