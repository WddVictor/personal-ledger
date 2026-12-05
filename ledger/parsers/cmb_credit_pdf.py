from __future__ import annotations

import re
from datetime import date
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


PARSER_KEY = ParserKey(Platform.CMB, "pdf", "credit")
CAPABILITIES = Capabilities(
    has_summary=False,
    has_payment_method=False,
    has_running_balance=False,
    has_external_id=False,
    has_status=False,
)

DATE_RE = re.compile(r"^(\d{2})/(\d{2})$")
AMOUNT_RE = re.compile(r"^-?\d[\d,]*(?:\.\d{1,2})?$")
CARD_RE = re.compile(r"^\d{4}$")
BILL_DATE_RE = re.compile(r"账单日\s*(\d{4})年(\d{1,2})月(\d{1,2})日")
CATEGORIES = {"还款", "费用", "退款", "消费"}
KNOWN_ROLES = [
    "trans_date",
    "post_date",
    "description",
    "amount",
    "card_tail",
    "original",
]

# Column order is discovered from the table header. These aliases make
# small wording changes (e.g. 交易摘要 -> 交易描述) survive.
ROLE_ALIASES = [
    ("trans_date", ("交易日", "交易日期")),
    ("post_date", ("记账日", "记账日期", "入账日", "入账日期")),
    ("description", ("交易摘要", "交易描述", "摘要", "商户名称")),
    ("original", ("交易地金额", "原交易金额", "原始金额")),
    ("amount", ("人民币金额", "交易金额", "金额")),
    ("card_tail", ("卡号末四位", "卡号后四位", "卡号末4位", "卡号")),
]

DETAIL_ANCHORS = ("本期账务明细", "本期交易明细", "交易明细", "Transaction Details")
DESCRIPTION_ALIASES = ("交易摘要", "交易描述", "摘要")
AMOUNT_ALIASES = ("人民币金额", "交易金额", "金额")
CARD_ALIASES = ("卡号末四位", "卡号后四位", "卡号")


def _clean(line: str) -> str:
    return line.replace("\u3000", " ").strip()


def _signed_cents(value: str) -> int:
    text = value.replace(",", "").replace("，", "").strip()
    return int((Decimal(text) * 100).to_integral_value())


def _bill_date(text: str) -> date:
    match = BILL_DATE_RE.search(text)
    if match:
        return date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    return date.today()


def _infer_date(month: int, day: int, bill_date: date) -> date | None:
    year = bill_date.year
    if month > bill_date.month:
        year -= 1
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _category_for(description: str, category: str) -> str:
    if category:
        return category
    if "还款" in description:
        return "还款"
    if "退款" in description or "退货" in description:
        return "退款"
    if "费用" in description:
        return "费用"
    return "消费"


def _header_roles(cells: list[str]) -> list[str | None] | None:
    roles: list[str | None] = []
    for cell in cells:
        normalized = re.sub(r"\s+", "", cell or "")
        role = None
        for key, aliases in ROLE_ALIASES:
            if any(alias in normalized for alias in aliases):
                role = key
                break
        roles.append(role)
    present = {role for role in roles if role is not None}
    if not {"description", "amount", "card_tail"}.issubset(present):
        return None
    if not ({"trans_date", "post_date"} & present):
        return None
    if len(present) < 4:
        return None
    return roles


def _row_from_values(
    trans_date: str,
    post_date: str,
    description: str,
    amount_text: str,
    card_tail: str,
    original_amount: str,
    category: str,
    bill_date: date,
) -> tuple[ParsedRow | None, str]:
    trans_date = _clean(trans_date)
    post_date = _clean(post_date)
    description = _clean(description)
    amount_text = _clean(amount_text)
    card_tail = _clean(card_tail)
    date_line = trans_date or post_date
    date_match = DATE_RE.match(date_line)
    if date_match is None:
        return None, ""
    if not description or not AMOUNT_RE.match(amount_text) or not CARD_RE.match(card_tail):
        return None, f"invalid transaction row near {date_line} {description}"

    occurred = _infer_date(
        int(date_match.group(1)),
        int(date_match.group(2)),
        bill_date,
    )
    if occurred is None:
        return None, f"invalid transaction date: {date_line} {description}"

    category = _category_for(description, category)
    signed = _signed_cents(amount_text)
    is_repayment = category == "还款" or "还款" in description
    is_refund = category == "退款" or "退款" in description or "退货" in description
    if signed == 0:
        direction = Direction.NEUTRAL
    elif is_repayment:
        direction = Direction.NEUTRAL
    elif is_refund:
        direction = Direction.INFLOW
    elif signed > 0:
        direction = Direction.OUTFLOW
    else:
        direction = Direction.INFLOW

    account = AccountRef(
        AccountKind.CREDIT_CARD,
        institution="招商银行",
        tail=card_tail,
        name=f"招商银行信用卡({card_tail})",
    )
    return (
        ParsedRow(
            platform=Platform.CMB,
            occurred_at=f"{occurred.isoformat()}T00:00:00",
            amount_cents=abs(signed),
            direction=direction,
            counterparty=description,
            description=description,
            source_status=category,
            is_successful=not any(word in description for word in ("失败", "撤销")),
            funding_account=account,
            time_precision="day",
            is_refund=is_refund,
            is_self_transfer=False,
            pay_method_raw=card_tail,
            raw={
                "category": category,
                "trans_date": trans_date,
                "post_date": post_date,
                "original_amount": original_amount,
            },
        ),
        "",
    )


def _parse_text_rows(
    text: str,
    bill_date: date,
    initial_category: str = "",
) -> tuple[list[ParsedRow], list[str], str]:
    lines = [_clean(line) for line in text.splitlines() if _clean(line)]
    rows: list[ParsedRow] = []
    warnings: list[str] = []
    current_category = initial_category
    index = 0

    while index < len(lines):
        line = lines[index]
        if line in CATEGORIES:
            current_category = line
            index += 1
            continue
        if not DATE_RE.match(line):
            index += 1
            continue

        if index + 1 < len(lines) and DATE_RE.match(lines[index + 1]):
            trans_date = line
            post_date = lines[index + 1]
            body = index + 2
        else:
            trans_date = ""
            post_date = line
            body = index + 1

        if body + 3 >= len(lines):
            break
        description = lines[body]
        amount_text = lines[body + 1]
        card_tail = lines[body + 2]
        original_amount = lines[body + 3]
        row, warning = _row_from_values(
            trans_date,
            post_date,
            description,
            amount_text,
            card_tail,
            original_amount,
            current_category,
            bill_date,
        )
        if row is not None:
            rows.append(row)
            index = body + 4
            continue
        if warning:
            warnings.append(warning)
        index += 1

    return rows, warnings, current_category


def parse_rows(
    text: str,
    bill_date: date,
) -> tuple[list[ParsedRow], list[str]]:
    rows, warnings, _ = _parse_text_rows(text, bill_date)
    return rows, warnings


def _parse_page_tables(
    page: pymupdf.Page,
    roles: list[str | None] | None,
    current_category: str,
    bill_date: date,
) -> tuple[list[ParsedRow], list[str | None] | None, str, list[str]]:
    try:
        tables = page.find_tables().tables
    except Exception:
        return [], roles, current_category, []

    page_rows: list[ParsedRow] = []
    warnings: list[str] = []
    for table in tables:
        data = table.extract()
        if not data:
            continue
        header_at = None
        new_roles = None
        for index, row in enumerate(data[:8]):
            candidate = _header_roles(
                [_clean("" if cell is None else str(cell)) for cell in row]
            )
            if candidate is not None:
                header_at = index
                new_roles = candidate
                break
        if new_roles is not None:
            roles = new_roles
            start = header_at + 1
            if new_roles != KNOWN_ROLES:
                warnings.append(
                    "credit card header layout changed; parsed by column aliases"
                )
        elif roles is None or len(data[0]) != len(roles):
            # Page 5 merges the summary into the table; let text fallback handle it.
            continue
        else:
            start = 0

        for raw in data[start:]:
            cells = [_clean("" if cell is None else str(cell)) for cell in raw]
            if len(cells) < len(roles):
                continue
            if cells[0] in CATEGORIES and not any(cells[1:]):
                current_category = cells[0]
                continue
            values = {
                role: cells[index]
                for index, role in enumerate(roles)
                if role is not None
            }
            if not DATE_RE.match(values.get("trans_date", "")) and not DATE_RE.match(
                values.get("post_date", "")
            ):
                continue
            row, warning = _row_from_values(
                values.get("trans_date", ""),
                values.get("post_date", ""),
                values.get("description", ""),
                values.get("amount", ""),
                values.get("card_tail", ""),
                values.get("original", ""),
                current_category,
                bill_date,
            )
            if row is not None:
                page_rows.append(row)
            elif warning:
                warnings.append(warning)
    return page_rows, roles, current_category, warnings


def parse(path: Path) -> ParseResult:
    doc = pymupdf.open(path)
    try:
        if doc.needs_pass:
            raise ValueError("CMB credit card PDF is password protected")
        page_texts = [page.get_text() for page in doc]
        bill_date = _bill_date(page_texts[0] if page_texts else "")
        rows: list[ParsedRow] = []
        warnings: list[str] = []
        current_category = ""
        roles: list[str | None] | None = None

        for page, text in zip(doc, page_texts):
            table_rows, roles, table_category, table_warnings = _parse_page_tables(
                page, roles, current_category, bill_date
            )
            raw_rows, raw_warnings, raw_category = _parse_text_rows(
                text, bill_date, current_category
            )
            warnings.extend(table_warnings)
            if len(raw_rows) > len(table_rows):
                rows.extend(raw_rows)
                warnings.extend(raw_warnings)
                current_category = raw_category
            else:
                rows.extend(table_rows)
                current_category = table_category
    finally:
        doc.close()

    if not rows:
        raise ValueError(
            "未识别的信用卡对账单版式：未找到可解析的交易明细"
            "（需要交易摘要/金额/卡号列）"
        )

    meta = BillMeta(period_end=bill_date.isoformat())
    days = sorted(row.occurred_at[:10] for row in rows)
    meta.period_start = days[0]
    meta.period_end = max(bill_date.isoformat(), days[-1])
    return ParseResult(
        parser_key=PARSER_KEY,
        capabilities=CAPABILITIES,
        rows=rows,
        meta=meta,
        warnings=warnings,
    )


def detect(probe: FileProbe) -> bool:
    if probe.suffix != ".pdf":
        return False
    text = probe.first_page_text
    statement_like = any(anchor in text for anchor in DETAIL_ANCHORS) or (
        "信用卡" in text and "账单" in text
    )
    header_like = (
        any(alias in text for alias in DESCRIPTION_ALIASES)
        and any(alias in text for alias in AMOUNT_ALIASES)
        and any(alias in text for alias in CARD_ALIASES)
    )
    return statement_like and header_like


SPEC = ParserSpec(PARSER_KEY, CAPABILITIES, detect, parse)


def register() -> None:
    register_parser(SPEC)


__all__ = [
    "PARSER_KEY",
    "SPEC",
    "detect",
    "parse",
    "parse_rows",
    "register",
]
