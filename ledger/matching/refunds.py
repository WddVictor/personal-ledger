from __future__ import annotations

from datetime import datetime
from difflib import SequenceMatcher

from ..models import Direction, Platform, StatsBucket, TransactionRecord
from ..refund_ledger import RefundLedger
from ..store import Store
from .duplicates import MatchCandidate


def _dt(value: str) -> datetime:
    return datetime.fromisoformat(value)


def _normalize(text: str) -> str:
    return "".join(
        char for char in (text or "").lower() if char.isalnum() or "\u4e00" <= char <= "\u9fff"
    )


def _similar(first: str, second: str) -> bool:
    left = _normalize(first)
    right = _normalize(second)
    if not left or not right:
        return False
    if left in right or right in left:
        return True
    return SequenceMatcher(None, left, right).ratio() >= 0.5


def match_refunds(
    transactions: list[TransactionRecord],
    ledger: RefundLedger | None = None,
) -> list[MatchCandidate]:
    linked_ids = ledger.linked_refund_ids() if ledger is not None else set()
    refunds = sorted(
        (
            txn
            for txn in transactions
            if txn.is_refund
            and txn.direction in {Direction.INFLOW, Direction.NEUTRAL}
            and txn.is_successful
            and txn.match_status == "normal"
            and txn.id not in linked_ids
        ),
        key=lambda txn: txn.occurred_at,
    )
    originals = [
        txn
        for txn in transactions
        if txn.direction == Direction.OUTFLOW
        and txn.is_successful
        and txn.stats_bucket == StatsBucket.EXPENSE.value
        and txn.match_status in {"normal", "canonical", "refund_original"}
    ]
    remaining = {
        txn.id: ledger.remaining(txn.id) if ledger is not None else txn.amount_cents
        for txn in originals
    }
    used_refunds: set[int] = set()
    groups: list[MatchCandidate] = []
    for refund in refunds:
        if refund.id in used_refunds:
            continue
        candidates = []
        for original in originals:
            if remaining.get(original.id, 0) < refund.amount_cents:
                continue
            days = (_dt(refund.occurred_at) - _dt(original.occurred_at)).total_seconds() / 86400
            if days < 0 or days > 90:
                continue
            same_platform = original.platform == refund.platform
            same_tail = (
                original.funding_account_tail
                and original.funding_account_tail == refund.funding_account_tail
            )
            if not (same_platform or same_tail):
                continue
            if not _similar(original.counterparty, refund.counterparty):
                continue
            candidates.append(original)
        if not candidates:
            continue
        original = min(
            candidates,
            key=lambda item: (
                abs(item.amount_cents - refund.amount_cents),
                abs((_dt(refund.occurred_at) - _dt(item.occurred_at)).total_seconds()),
            ),
        )
        auto = len(candidates) == 1
        if auto:
            remaining[original.id] -= refund.amount_cents
        used_refunds.add(refund.id)
        groups.append(
            MatchCandidate(
                "refund",
                [original, refund],
                10 if len(candidates) == 1 else 7,
                {"refund_id": refund.id, "original_id": original.id},
                auto,
            )
        )
    return groups


def unmatched_refund_bucket(refund: TransactionRecord) -> str:
    return StatsBucket.INCOME.value


def apply_refund_groups(store: Store, groups: list[MatchCandidate]) -> None:
    ledger = RefundLedger(store)
    for group in groups:
        if not group.auto or group.kind != "refund":
            continue
        group_id = store.insert_match_group(group.kind, group.score, group.evidence)
        refund_id = int(group.evidence["refund_id"])
        original_id = int(group.evidence["original_id"])
        if ledger.original_for_refund(refund_id) is not None:
            continue
        refund_txn = store.get_transaction(refund_id)
        if refund_txn is None or ledger.remaining(original_id) < refund_txn.amount_cents:
            continue
        ledger.link(original_id, refund_id, refund_txn.amount_cents, group_id)
        for txn in group.transactions:
            if txn.id == refund_id:
                store.insert_match_member(group_id, txn.id, "refund")
                store.update_transaction(
                    txn.id,
                    stats_bucket=StatsBucket.EXPENSE.value,
                    effective_amount_cents=-txn.amount_cents,
                    match_status="refund_linked",
                    match_group_id=group_id,
                )
            else:
                store.insert_match_member(group_id, txn.id, "original")
                original = store.get_transaction(txn.id)
                store.update_transaction(
                    txn.id,
                    match_status="refund_original",
                    match_group_id=(
                        group_id
                        if original is None or original.match_group_id is None
                        else original.match_group_id
                    ),
                )


def suppress_refund_copies(store: Store) -> int:
    ledger = RefundLedger(store)
    normal = [
        txn
        for txn in store.list_transactions()
        if txn.is_refund
        and txn.match_status == "normal"
        and txn.stats_bucket in {StatsBucket.INCOME.value, StatsBucket.TRANSFER.value}
    ]
    linked = [
        txn
        for txn in store.list_transactions()
        if txn.id in ledger.linked_refund_ids()
    ]
    used: set[int] = set()
    suppressed = 0

    def compatible_tails(first: TransactionRecord, second: TransactionRecord) -> bool:
        if first.funding_account_tail and second.funding_account_tail:
            return first.funding_account_tail == second.funding_account_tail
        return True

    def suppress(duplicate: TransactionRecord, canonical: TransactionRecord) -> None:
        nonlocal suppressed
        group_id = store.insert_match_group(
            "refund_duplicate",
            10,
            {"canonical_id": canonical.id, "duplicate_id": duplicate.id},
        )
        store.insert_match_member(group_id, canonical.id, "canonical")
        store.insert_match_member(group_id, duplicate.id, "duplicate")
        store.update_transaction(
            duplicate.id,
            stats_bucket=StatsBucket.EXCLUDE.value,
            effective_amount_cents=0,
            match_status="refund_duplicate",
            match_group_id=group_id,
        )
        used.add(duplicate.id)
        suppressed += 1

    for index, first in enumerate(normal):
        if first.id in used:
            continue
        for second in normal[index + 1 :]:
            if second.id in used or first.platform == second.platform:
                continue
            if first.amount_cents != second.amount_cents:
                continue
            days = abs(
                (_dt(first.occurred_at) - _dt(second.occurred_at)).total_seconds()
            ) / 86400
            if (
                days > 1
                or not _similar(first.counterparty, second.counterparty)
                or not compatible_tails(first, second)
            ):
                continue
            canonical = first if first.platform != Platform.CMB else second
            duplicate = second if canonical is first else first
            suppress(duplicate, canonical)

    # A bank copy arriving after the channel refund was already linked.
    for bank_refund in normal:
        if bank_refund.id in used or bank_refund.platform != Platform.CMB:
            continue
        for channel_refund in linked:
            if channel_refund.platform == Platform.CMB:
                continue
            if bank_refund.amount_cents != channel_refund.amount_cents:
                continue
            days = abs(
                (
                    _dt(bank_refund.occurred_at)
                    - _dt(channel_refund.occurred_at)
                ).total_seconds()
            ) / 86400
            if (
                days <= 1
                and _similar(bank_refund.counterparty, channel_refund.counterparty)
                and compatible_tails(bank_refund, channel_refund)
            ):
                suppress(bank_refund, channel_refund)
                break
    store.commit()
    return suppressed


__all__ = [
    "apply_refund_groups",
    "match_refunds",
    "suppress_refund_copies",
    "unmatched_refund_bucket",
]
