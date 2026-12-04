from __future__ import annotations

import csv
import json
from datetime import date
from pathlib import Path

from .models import ReviewItem, TransactionRecord


TRANSACTION_FIELDS = [
    "id",
    "raw_record_id",
    "occurred_at",
    "platform",
    "direction",
    "amount_cents",
    "effective_amount_cents",
    "included_in_stats",
    "stats_bucket",
    "match_status",
    "match_group_id",
    "category_id",
    "category_source",
    "counterparty",
    "description",
    "funding_account_kind",
    "funding_account_tail",
    "source_file",
    "in_period",
]


def export_transactions(
    transactions: list[TransactionRecord],
    path: Path,
    start: date | None = None,
    end: date | None = None,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=TRANSACTION_FIELDS)
        writer.writeheader()
        for txn in transactions:
            in_period = True
            if start is not None and end is not None:
                try:
                    in_period = start <= date.fromisoformat(txn.occurred_at[:10]) <= end
                except ValueError:
                    in_period = False
            writer.writerow(
                {
                    "id": txn.id,
                    "raw_record_id": txn.raw_record_id,
                    "occurred_at": txn.occurred_at,
                    "platform": txn.platform.value,
                    "direction": txn.direction.value,
                    "amount_cents": txn.amount_cents,
                    "effective_amount_cents": txn.effective_amount_cents,
                    "included_in_stats": "true" if txn.included_in_stats else "false",
                    "stats_bucket": txn.stats_bucket,
                    "match_status": txn.match_status,
                    "match_group_id": txn.match_group_id,
                    "category_id": txn.category_id or "未分类",
                    "category_source": txn.category_source,
                    "counterparty": txn.counterparty,
                    "description": txn.description,
                    "funding_account_kind": txn.funding_account_kind,
                    "funding_account_tail": txn.funding_account_tail,
                    "source_file": txn.source_file,
                    "in_period": "true" if in_period else "false",
                }
            )


def export_review(items: list[ReviewItem], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = ["id", "type", "status", "suggestion", "confidence", "subject_ids", "evidence"]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for item in items:
            writer.writerow(
                {
                    "id": item.id,
                    "type": item.type,
                    "status": item.status,
                    "suggestion": item.suggestion,
                    "confidence": item.confidence,
                    "subject_ids": json.dumps(item.subject_ids),
                    "evidence": json.dumps(item.evidence, ensure_ascii=False),
                }
            )


__all__ = ["export_review", "export_transactions"]
