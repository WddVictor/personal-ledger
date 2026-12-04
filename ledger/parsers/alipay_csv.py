from __future__ import annotations

import re
from pathlib import Path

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
from .tabular import find_header, read_text_rows, to_cents


PARSER_KEY = ParserKey(Platform.ALIPAY, "csv", "personal")
CAPABILITIES = Capabilities(
    has_summary=True,
    has_payment_method=True,
    has_running_balance=False,
    has_external_id=True,
    has_status=True,
)

DIRECTIONS = {
    "收入": Direction.INFLOW,
    "支出": Direction.OUTFLOW,
    "不计收支": Direction.NEUTRAL,
}


def _tail(raw: str) -> str:
    match = re.search(r"[\(（](\d{4})[\)）]", raw)
    return match.group(1) if match else ""


def _funding_account(raw: str) -> AccountRef | None:
    raw = (raw or "").strip()
    if not raw:
        return None
    tail = _tail(raw)
    if "信用卡" in raw:
        institution = "招商银行" if "招商" in raw else raw.split("信用卡")[0]
        return AccountRef(AccountKind.CREDIT_CARD, institution, tail, raw)
    if "储蓄卡" in raw:
        institution = "招商银行" if "招商" in raw else raw.split("储蓄卡")[0]
        return AccountRef(AccountKind.BANK_CARD, institution, tail, raw)
    if raw == "账户余额":
        return AccountRef(AccountKind.ALIPAY_BALANCE, "支付宝", "", "支付宝余额")
    if "余额宝" in raw:
        return AccountRef(AccountKind.INVESTMENT, "支付宝", "", "余额宝")
    if "小荷包" in raw:
        return AccountRef(AccountKind.INVESTMENT, "支付宝", "", raw)
    if "零钱通" in raw:
        return AccountRef(AccountKind.INVESTMENT, "微信", "", "零钱通")
    if "骑行卡" in raw:
        return AccountRef(AccountKind.INVESTMENT, "", "", raw)
    return None


def _parse_meta(rows: list[list[str]], header_index: int) -> BillMeta:
    meta = BillMeta()
    for row in rows[:header_index]:
        line = " ".join(cell.strip() for cell in row if cell.strip())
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
        match = re.search(r"不计收支[：:]\s*(\d+)\s*笔\s*([\d,.]+)\s*元", line)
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


def parse(path: Path) -> ParseResult:
    rows = read_text_rows(path)
    header_index = find_header(rows, ["交易时间", "交易对方", "收/支", "金额"])
    header = [cell.strip() for cell in rows[header_index]]
    index = {name: position for position, name in enumerate(header)}
    meta = _parse_meta(rows, header_index)
    parsed: list[ParsedRow] = []
    warnings: list[str] = []

    for raw_row in rows[header_index + 1 :]:
        if len(raw_row) < len(header):
            raw_row = raw_row + [""] * (len(header) - len(raw_row))
        time_value = raw_row[index["交易时间"]].strip()
        if not time_value:
            continue
        direction_raw = raw_row[index["收/支"]].strip()
        direction = DIRECTIONS.get(direction_raw)
        if direction is None:
            warnings.append(f"unknown direction: {direction_raw!r}")
            direction = Direction.NEUTRAL
        status = raw_row[index["交易状态"]].strip()
        category = raw_row[index["交易分类"]].strip() if "交易分类" in index else ""
        pay_method = raw_row[index["收/付款方式"]].strip() if "收/付款方式" in index else ""
        funding = _funding_account(pay_method)
        if funding is None and pay_method:
            warnings.append(f"unknown payment method: {pay_method!r}")
        channel = (
            funding
            if pay_method == "账户余额"
            else None
        )
        is_refund = category == "退款" or "退款" in status
        parsed.append(
            ParsedRow(
                platform=Platform.ALIPAY,
                occurred_at=time_value,
                amount_cents=to_cents(raw_row[index["金额"]]),
                direction=direction,
                counterparty=raw_row[index["交易对方"]].strip(),
                description=raw_row[index["商品说明"]].strip() if "商品说明" in index else "",
                source_status=status,
                is_successful=status != "交易关闭",
                channel_account=channel,
                funding_account=funding,
                external_id=raw_row[index["交易订单号"]].strip() if "交易订单号" in index else "",
                merchant_order_id=raw_row[index["商家订单号"]].strip() if "商家订单号" in index else "",
                pay_method_raw=pay_method,
                is_refund=is_refund,
                raw=dict(zip(header, raw_row)),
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
        probe.suffix == ".csv"
        and "支付宝" in probe.head_text
        and "交易时间" in probe.head_text
        and "收/支" in probe.head_text
    )


SPEC = ParserSpec(PARSER_KEY, CAPABILITIES, detect, parse)


def register() -> None:
    register_parser(SPEC)


__all__ = ["PARSER_KEY", "SPEC", "detect", "parse", "register"]
