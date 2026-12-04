from __future__ import annotations

import re
from datetime import datetime

from ..models import Direction, Platform, StatsBucket, TransactionRecord
from .duplicates import MatchCandidate


INVESTMENT_KEYWORDS = (
    "蚂蚁（杭州）基金销售",
    "蚂蚁(杭州)基金销售",
    "理财通",
    "腾安基金",
    "银证转账",
    "小荷包",
    "余额宝",
    "零钱通",
)

CREDIT_KEYWORDS = (
    "信用卡还款",
    "信用卡预约还款",
    "掌上生活还款",
    "花呗还款",
    "借呗还款",
    "花呗账单",
)
CREDIT_REPAYMENT_RE = re.compile(r"(花呗|借呗).{0,8}还款")
SETTLEMENT_PROCESSORS = ("财付通", "支付宝支付科技")
SETTLEMENT_DESCRIPTIONS = ("银联代付", "网联收款", "汇入汇款", "结算", "代付")


def _dt(value: str) -> datetime:
    return datetime.fromisoformat(value)


def _days_apart(first: str, second: str) -> float:
    return abs((_dt(first) - _dt(second)).total_seconds()) / 86400


def _text(txn: TransactionRecord) -> str:
    return f"{txn.counterparty} {txn.description}"


def _is_single_side_transfer(txn: TransactionRecord) -> bool:
    if txn.is_self_transfer:
        return True
    text = _text(txn)
    if any(keyword in text for keyword in INVESTMENT_KEYWORDS):
        return True
    if any(keyword in text for keyword in CREDIT_KEYWORDS) or CREDIT_REPAYMENT_RE.search(text):
        return True
    if any(processor in text for processor in SETTLEMENT_PROCESSORS) and any(
        keyword in text for keyword in SETTLEMENT_DESCRIPTIONS
    ):
        return True
    return False


def _is_wallet_side(txn: TransactionRecord) -> bool:
    if txn.platform not in {Platform.ALIPAY, Platform.WECHAT}:
        return False
    return txn.funding_account_kind in {
        "",
        "alipay_balance",
        "wechat_wallet",
        "investment",
    }


def find_transfer_groups(transactions: list[TransactionRecord]) -> list[MatchCandidate]:
    used: set[int] = set()
    groups: list[MatchCandidate] = []

    for txn in transactions:
        if txn.id in used or not txn.is_successful:
            continue
        if txn.match_status != "normal":
            continue
        if txn.stats_bucket not in {StatsBucket.EXPENSE.value, StatsBucket.INCOME.value}:
            continue
        if _is_single_side_transfer(txn):
            groups.append(
                MatchCandidate(
                    "transfer",
                    [txn],
                    10,
                    {"reason": "investment_or_credit"},
                    True,
                )
            )
            used.add(txn.id)
            continue
        if txn.is_refund:
            continue

    ordered = sorted(transactions, key=lambda txn: txn.occurred_at)
    for outflow in ordered:
        if outflow.id in used or not outflow.is_successful or outflow.is_refund:
            continue
        if outflow.match_status != "normal":
            continue
        if outflow.direction != Direction.OUTFLOW:
            continue
        for inflow in ordered:
            if inflow.id in used or inflow.id == outflow.id:
                continue
            if inflow.direction != Direction.INFLOW or not inflow.is_successful:
                continue
            if inflow.match_status != "normal":
                continue
            if inflow.is_refund or inflow.amount_cents != outflow.amount_cents:
                continue
            if _days_apart(outflow.occurred_at, inflow.occurred_at) > 2:
                continue
            bank = outflow.platform == Platform.CMB
            wallet = _is_wallet_side(inflow)
            if not bank or not wallet:
                continue
            bank_text = _text(outflow)
            wallet_text = _text(inflow)
            bank_operation = any(
                keyword in bank_text
                for keyword in (
                    "还款",
                    "代付",
                    "网联收款",
                    "汇入汇款",
                    "结算",
                    "充值",
                    "提现",
                )
            )
            wallet_operation = any(
                keyword in wallet_text for keyword in ("充值", "提现")
            )
            evidence = (
                outflow.is_self_transfer
                or (
                    any(processor in bank_text for processor in SETTLEMENT_PROCESSORS)
                    and (bank_operation or wallet_operation)
                )
            )
            if not evidence:
                continue
            groups.append(
                MatchCandidate(
                    "transfer",
                    [outflow, inflow],
                    10,
                    {"reason": "paired_transfer"},
                    True,
                )
            )
            used.update({outflow.id, inflow.id})
            break
    return groups


__all__ = ["find_transfer_groups"]
