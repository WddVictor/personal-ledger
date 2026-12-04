from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class Platform(str, Enum):
    WECHAT = "wechat"
    ALIPAY = "alipay"
    CMB = "cmb"


class Direction(str, Enum):
    INFLOW = "inflow"
    OUTFLOW = "outflow"
    NEUTRAL = "neutral"


class StatsBucket(str, Enum):
    EXPENSE = "expense"
    INCOME = "income"
    TRANSFER = "transfer"
    EXCLUDE = "exclude"


class AccountKind(str, Enum):
    WECHAT_WALLET = "wechat_wallet"
    ALIPAY_BALANCE = "alipay_balance"
    BANK_CARD = "bank_card"
    CREDIT_CARD = "credit_card"
    INVESTMENT = "investment"


@dataclass(frozen=True)
class AccountRef:
    kind: AccountKind
    institution: str = ""
    tail: str = ""
    name: str = ""


@dataclass(frozen=True)
class ParserKey:
    platform: Platform
    format: str
    layout: str
    version: str = "1"

    def as_string(self) -> str:
        return f"{self.platform.value}/{self.format}/{self.layout}/v{self.version}"


@dataclass(frozen=True)
class Capabilities:
    has_summary: bool = False
    has_payment_method: bool = False
    has_running_balance: bool = False
    has_external_id: bool = False
    has_status: bool = True


@dataclass
class ParsedRow:
    platform: Platform
    occurred_at: str
    amount_cents: int
    direction: Direction
    counterparty: str = ""
    description: str = ""
    source_status: str = ""
    is_successful: bool = True
    channel_account: AccountRef | None = None
    funding_account: AccountRef | None = None
    time_precision: str = "second"
    external_id: str = ""
    merchant_order_id: str = ""
    pay_method_raw: str = ""
    balance_after_cents: int | None = None
    is_refund: bool = False
    is_self_transfer: bool = False
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class BillMeta:
    period_start: str | None = None
    period_end: str | None = None
    declared_count: int | None = None
    declared_income_cents: int | None = None
    declared_expense_cents: int | None = None
    declared_neutral_cents: int | None = None
    account_number: str = ""
    owner_name: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class ParseResult:
    parser_key: ParserKey
    capabilities: Capabilities = field(default_factory=Capabilities)
    rows: list[ParsedRow] = field(default_factory=list)
    meta: BillMeta = field(default_factory=BillMeta)
    warnings: list[str] = field(default_factory=list)


@dataclass
class TransactionRecord:
    id: int
    platform: Platform
    occurred_at: str
    amount_cents: int
    direction: Direction
    raw_record_id: int | None = None
    stats_bucket: str = StatsBucket.EXCLUDE.value
    effective_amount_cents: int = 0
    included_in_stats: bool = False
    match_status: str = "normal"
    source_status: str = ""
    counterparty: str = ""
    description: str = ""
    funding_account_kind: str = ""
    funding_account_tail: str = ""
    funding_account_id: int | None = None
    channel_account_id: int | None = None
    category_id: str | None = None
    category_source: str = "uncategorized"
    is_successful: bool = True
    is_refund: bool = False
    is_self_transfer: bool = False
    external_id: str = ""
    balance_after_cents: int | None = None
    match_group_id: int | None = None
    source_file: str = ""


@dataclass
class ReviewItem:
    id: int
    type: str
    status: str
    subject_ids: list[int] = field(default_factory=list)
    suggestion: str = ""
    confidence: float = 0.0
    evidence: dict[str, Any] = field(default_factory=dict)
