from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from itertools import combinations

from ..models import Direction, Platform, StatsBucket, TransactionRecord
from ..store import Store


CHANNEL_MARKERS = ("财付通", "微信", "支付宝")
NON_DUPLICATE_BANK = (
    "蚂蚁（杭州）基金销售",
    "蚂蚁(杭州)基金销售",
    "理财通",
    "腾安基金",
    "银证转账",
    "信用卡还款",
    "花呗",
    "借呗",
)


@dataclass
class MatchCandidate:
    kind: str
    transactions: list[TransactionRecord]
    score: int = 0
    evidence: dict = field(default_factory=dict)
    auto: bool = False


def _dt(value: str) -> datetime:
    return datetime.fromisoformat(value)


def _days_apart(first: str, second: str) -> float:
    return abs((_dt(first) - _dt(second)).total_seconds()) / 86400


def _has_channel_marker(txn: TransactionRecord) -> bool:
    text = f"{txn.counterparty} {txn.description}"
    return any(marker in text for marker in CHANNEL_MARKERS)


def _is_non_duplicate_bank(txn: TransactionRecord) -> bool:
    text = f"{txn.counterparty} {txn.description}"
    return any(keyword in text for keyword in NON_DUPLICATE_BANK)


def score_duplicate(
    bank: TransactionRecord,
    channel: TransactionRecord,
    *,
    unique: bool = True,
) -> int:
    if bank.direction != Direction.OUTFLOW or channel.direction != Direction.OUTFLOW:
        return 0
    score = 0
    if (
        bank.funding_account_tail
        and bank.funding_account_tail == channel.funding_account_tail
    ):
        score += 4
    if _has_channel_marker(bank):
        score += 4
    if bank.amount_cents == channel.amount_cents:
        score += 2
    if _days_apart(bank.occurred_at, channel.occurred_at) <= 1:
        score += 1
    if unique:
        score += 1
    return score


def _group_score(
    bank: TransactionRecord,
    channels: list[TransactionRecord],
    *,
    unique: bool,
) -> int:
    score = 0
    if all(
        bank.funding_account_tail
        and bank.funding_account_tail == channel.funding_account_tail
        for channel in channels
    ):
        score += 4
    if _has_channel_marker(bank) or any(_has_channel_marker(c) for c in channels):
        score += 4
    if sum(c.amount_cents for c in channels) == bank.amount_cents:
        score += 2
    if max(_days_apart(bank.occurred_at, c.occurred_at) for c in channels) <= 1:
        score += 1
    if unique:
        score += 1
    return score


def _candidates(
    bank: TransactionRecord,
    channels: list[TransactionRecord],
    used: set[int],
) -> list[TransactionRecord]:
    result = []
    for channel in channels:
        if channel.id in used:
            continue
        if _days_apart(bank.occurred_at, channel.occurred_at) > 3:
            continue
        if (
            bank.funding_account_tail
            and channel.funding_account_tail
            and bank.funding_account_tail != channel.funding_account_tail
        ):
            continue
        bank_text = f"{bank.counterparty} {bank.description}"
        if ("财付通" in bank_text or "微信" in bank_text) and channel.platform == Platform.ALIPAY:
            continue
        if "支付宝" in bank_text and channel.platform == Platform.WECHAT:
            continue
        tail_match = (
            bank.funding_account_tail
            and bank.funding_account_tail == channel.funding_account_tail
        )
        if tail_match or _has_channel_marker(bank):
            result.append(channel)
    return result


def find_duplicate_groups(transactions: list[TransactionRecord]) -> list[MatchCandidate]:
    bank_rows = sorted(
        (
            txn
            for txn in transactions
            if txn.platform == Platform.CMB
            and txn.direction == Direction.OUTFLOW
            and txn.stats_bucket == StatsBucket.EXPENSE.value
            and txn.is_successful
            and txn.match_status == "normal"
            and not _is_non_duplicate_bank(txn)
        ),
        key=lambda txn: txn.occurred_at,
    )
    channel_rows = [
        txn
        for txn in transactions
        if txn.platform in {Platform.ALIPAY, Platform.WECHAT}
        and txn.direction == Direction.OUTFLOW
        and txn.stats_bucket == StatsBucket.EXPENSE.value
        and txn.is_successful
        and txn.match_status == "normal"
    ]
    used: set[int] = set()
    groups: list[MatchCandidate] = []

    for bank in bank_rows:
        candidates = _candidates(bank, channel_rows, used)
        if not candidates:
            continue
        exact = [candidate for candidate in candidates if candidate.amount_cents == bank.amount_cents]
        if len(exact) == 1:
            channel = exact[0]
            score = score_duplicate(bank, channel, unique=True)
            competing = sum(
                1
                for other in bank_rows
                if other.id != bank.id
                and other.amount_cents == channel.amount_cents
                and _days_apart(other.occurred_at, channel.occurred_at) <= 3
                and other.funding_account_tail
                and other.funding_account_tail == channel.funding_account_tail
            )
            if competing:
                score -= 1
            groups.append(
                MatchCandidate(
                    "duplicate",
                    [bank, channel],
                    score,
                    {"amount": "exact", "unique": True},
                    score >= 8 and not competing,
                )
            )
            if score >= 8 and not competing:
                used.add(channel.id)
            continue
        if len(exact) > 1:
            channel = min(
                exact,
                key=lambda item: _days_apart(bank.occurred_at, item.occurred_at),
            )
            groups.append(
                MatchCandidate(
                    "duplicate",
                    [bank, channel],
                    score_duplicate(bank, channel, unique=False),
                    {"amount": "exact", "unique": False},
                    False,
                )
            )
            continue

        ambiguous = len(candidates) > 12
        combo_candidates = candidates[:12]
        combos = []
        for size in (2, 3):
            for combo in combinations(combo_candidates, size):
                if sum(item.amount_cents for item in combo) == bank.amount_cents:
                    combos.append(combo)
        if combos:
            combo = combos[0]
            score = _group_score(
                bank,
                list(combo),
                unique=len(combos) == 1 and not ambiguous,
            )
            groups.append(
                MatchCandidate(
                    "duplicate",
                    [bank, *combo],
                    score,
                    {"amount": "sum", "unique": len(combos) == 1},
                    score >= 8 and len(combos) == 1 and not ambiguous,
                )
            )
            if score >= 8 and len(combos) == 1 and not ambiguous:
                used.update(item.id for item in combo)
            continue

        channel = min(
            candidates,
            key=lambda item: (
                abs(item.amount_cents - bank.amount_cents),
                _days_apart(bank.occurred_at, item.occurred_at),
            ),
        )
        groups.append(
            MatchCandidate(
                "duplicate",
                [bank, channel],
                score_duplicate(bank, channel, unique=True),
                {"amount": "mismatch", "unique": True},
                False,
            )
        )
    return groups


def apply_match_groups(store: Store, groups: list[MatchCandidate]) -> None:
    for group in groups:
        if not group.auto:
            subject_ids = [txn.id for txn in group.transactions]
            existing = store.conn.execute(
                """
                SELECT id FROM review_items
                WHERE type = ? AND subject_ids_json = ?
                LIMIT 1
                """,
                (group.kind, json.dumps(subject_ids)),
            ).fetchone()
            if existing is not None:
                continue
            store.conn.execute(
                """
                INSERT INTO review_items(
                    type, status, subject_ids_json, suggestion, confidence, evidence_json, created_at
                ) VALUES (?, 'open', ?, ?, ?, ?, ?)
                """,
                (
                    group.kind,
                    json.dumps(subject_ids),
                    "confirm or reject candidate",
                    min(1.0, group.score / 12),
                    json.dumps(group.evidence, ensure_ascii=False, default=str),
                    datetime.now().isoformat(timespec="seconds"),
                ),
            )
            continue
        group_id = store.insert_match_group(group.kind, group.score, group.evidence)
        if group.kind == "duplicate":
            for txn in group.transactions:
                role = "duplicate" if txn.platform == Platform.CMB else "canonical"
                store.insert_match_member(group_id, txn.id, role)
                if role == "duplicate":
                    store.update_transaction(
                        txn.id,
                        stats_bucket=StatsBucket.EXCLUDE.value,
                        effective_amount_cents=0,
                        match_status="duplicate",
                        match_group_id=group_id,
                    )
                else:
                    store.update_transaction(
                        txn.id,
                        match_status="canonical",
                        match_group_id=group_id,
                    )
        elif group.kind == "transfer":
            for txn in group.transactions:
                store.insert_match_member(group_id, txn.id, "transfer")
                store.update_transaction(
                    txn.id,
                    stats_bucket=StatsBucket.TRANSFER.value,
                    effective_amount_cents=0,
                    match_status="transfer",
                    match_group_id=group_id,
                )
        elif group.kind == "refund":
            from ..refund_ledger import RefundLedger

            refund_id = int(group.evidence["refund_id"])
            original_id = int(group.evidence["original_id"])
            ledger = RefundLedger(store)
            refund_txn = store.get_transaction(refund_id)
            if (
                refund_txn is None
                or ledger.original_for_refund(refund_id) is not None
                or ledger.remaining(original_id) < refund_txn.amount_cents
            ):
                continue
            ledger.link(original_id, refund_id, refund_txn.amount_cents, group_id)
            original = next(
                (txn for txn in group.transactions if txn.id != refund_id),
                None,
            )
            for txn in group.transactions:
                if txn.id == refund_id:
                    store.insert_match_member(group_id, txn.id, "refund")
                    store.update_transaction(
                        txn.id,
                        stats_bucket=StatsBucket.EXPENSE.value,
                        effective_amount_cents=-txn.amount_cents,
                        match_status="refund_linked",
                        match_group_id=group_id,
                        category_id=original.category_id if original and original.category_id else txn.category_id,
                        category_source="refund" if original and original.category_id else txn.category_source,
                    )
                else:
                    store.insert_match_member(group_id, txn.id, "original")
                    store.update_transaction(
                        txn.id,
                        match_status="refund_original",
                        match_group_id=(
                            group_id
                            if txn.match_group_id is None
                            else txn.match_group_id
                        ),
                    )


__all__ = [
    "MatchCandidate",
    "apply_match_groups",
    "find_duplicate_groups",
    "score_duplicate",
]
