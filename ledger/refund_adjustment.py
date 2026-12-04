from __future__ import annotations

from datetime import datetime, timedelta

from .matching.review import create_review_item
from .models import Direction, StatsBucket
from .refund_ledger import RefundLedger
from .store import Store


def _has_explicit_refund(store: Store, row) -> bool:
    try:
        start = datetime.fromisoformat(row["occurred_at"])
    except ValueError:
        return False
    end = start + timedelta(days=90)
    explicit = store.conn.execute(
        """
        SELECT 1 FROM transactions
        WHERE id != ?
          AND platform = ?
          AND amount_cents = ?
          AND is_refund = 1
          AND direction IN ('inflow', 'neutral')
          AND occurred_at BETWEEN ? AND ?
        LIMIT 1
        """,
        (
            row["id"],
            row["platform"],
            row["amount_cents"],
            start.isoformat(),
            end.isoformat(),
        ),
    ).fetchone()
    return explicit is not None


def sync_refund_categories(store: Store) -> int:
    rows = store.conn.execute(
        """
        SELECT l.refund_transaction_id, o.category_id
        FROM refund_links l
        JOIN transactions o ON o.id = l.original_transaction_id
        JOIN transactions r ON r.id = l.refund_transaction_id
        WHERE o.category_id IS NOT NULL
          AND (r.category_id IS NULL OR r.category_source != 'manual')
        """
    ).fetchall()
    for row in rows:
        store.update_transaction(
            int(row["refund_transaction_id"]),
            category_id=row["category_id"],
            category_source="refund",
        )
    return len(rows)


def create_status_refund_adjustments(store: Store) -> int:
    """Create one negative adjustment for a refunded outflow with no refund leg."""
    ledger = RefundLedger(store)
    rows = store.conn.execute(
        """
        SELECT t.*, r.id AS raw_id
        FROM transactions t
        JOIN raw_records r ON r.id = t.raw_record_id
        WHERE t.direction = 'outflow'
          AND t.is_refund = 1
          AND t.is_successful = 1
          AND t.match_status IN ('normal', 'canonical', 'refund_original')
        ORDER BY t.occurred_at, t.id
        """
    ).fetchall()
    created = 0
    for row in rows:
        original_id = int(row["id"])
        if ledger.total_linked(original_id) > 0:
            continue
        if _has_explicit_refund(store, row):
            continue
        group_id = store.insert_match_group(
            "refund_adjustment",
            10,
            {"original_id": original_id, "reason": "status_only_refund"},
        )
        adjustment_id = store.insert_transaction(
            raw_record_id=int(row["raw_record_id"]),
            import_id=int(row["import_id"]),
            platform=row["platform"],
            occurred_at=row["occurred_at"],
            time_precision=row["time_precision"],
            amount_cents=int(row["amount_cents"]),
            direction=Direction.INFLOW.value,
            source_status="refund_adjustment",
            is_successful=True,
            channel_account_id=row["channel_account_id"],
            funding_account_id=row["funding_account_id"],
            counterparty=row["counterparty"],
            description="status-only refund adjustment",
            external_id=f"{row['external_id']}:refund_adjustment",
            merchant_order_id=row["merchant_order_id"],
            pay_method_raw=row["pay_method_raw"],
            balance_after_cents=None,
            is_refund=True,
            is_self_transfer=False,
            stats_bucket=StatsBucket.EXPENSE.value,
            effective_amount_cents=-int(row["amount_cents"]),
            match_status="refund_adjustment",
            source_file=row["source_file"],
        )
        ledger.link(original_id, adjustment_id, int(row["amount_cents"]), group_id)
        store.insert_match_member(group_id, original_id, "original")
        store.insert_match_member(group_id, adjustment_id, "adjustment")
        store.update_transaction(
            original_id,
            match_status="refund_original",
            match_group_id=group_id if row["match_group_id"] is None else row["match_group_id"],
        )
        if row["category_id"]:
            store.update_transaction(
                adjustment_id,
                category_id=row["category_id"],
                category_source="refund",
            )
        if "部分" in (row["source_status"] or ""):
            create_review_item(
                store,
                type="refund",
                subject_ids=[original_id, adjustment_id],
                suggestion="confirm partial refund adjustment",
                confidence=0.0,
                evidence={
                    "refund_id": adjustment_id,
                    "original_id": original_id,
                    "reason": "partial_status_without_amount",
                },
            )
        created += 1
    return created


__all__ = ["create_status_refund_adjustments", "sync_refund_categories"]
