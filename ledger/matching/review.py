from __future__ import annotations

import json
from datetime import date, datetime

from ..models import AccountKind, AccountRef, ReviewItem
from ..store import Store


def create_review_item(
    store: Store,
    type: str,
    subject_ids: list[int],
    suggestion: str,
    confidence: float = 0.0,
    evidence: dict | None = None,
) -> int:
    cursor = store.conn.execute(
        """
        INSERT INTO review_items(
            type, status, subject_ids_json, suggestion, confidence, evidence_json, created_at
        ) VALUES (?, 'open', ?, ?, ?, ?, ?)
        """,
        (
            type,
            json.dumps(subject_ids),
            suggestion,
            confidence,
            json.dumps(evidence or {}, ensure_ascii=False),
            datetime.now().isoformat(timespec="seconds"),
        ),
    )
    store.commit()
    return int(cursor.lastrowid)


def list_review_items(
    store: Store,
    month: str | None = None,
    start: date | None = None,
    end: date | None = None,
) -> list[ReviewItem]:
    rows = store.conn.execute(
        "SELECT * FROM review_items WHERE status = 'open' ORDER BY id"
    ).fetchall()
    items: list[ReviewItem] = []
    for row in rows:
        subject_ids = json.loads(row["subject_ids_json"])
        if month or (start is not None and end is not None):
            if not subject_ids:
                continue
            placeholders = ",".join("?" for _ in subject_ids)
            rows = store.conn.execute(
                f"SELECT occurred_at FROM transactions WHERE id IN ({placeholders})",
                tuple(subject_ids),
            ).fetchall()
            found = None
            for txn_row in rows:
                try:
                    day = date.fromisoformat(txn_row["occurred_at"][:10])
                except ValueError:
                    continue
                if month and txn_row["occurred_at"].startswith(month):
                    found = txn_row
                    break
                if start is not None and end is not None and start <= day <= end:
                    found = txn_row
                    break
            if found is None:
                continue
        items.append(
            ReviewItem(
                id=int(row["id"]),
                type=row["type"],
                status=row["status"],
                subject_ids=subject_ids,
                suggestion=row["suggestion"],
                confidence=float(row["confidence"]),
                evidence=json.loads(row["evidence_json"]),
            )
        )
    return items


def decide(
    store: Store,
    review_id: int,
    action: str,
    reason: str = "",
    category: str | None = None,
) -> None:
    item = store.get_review_item(review_id)
    if item is None:
        raise ValueError(f"review item not found: {review_id}")
    if item.status != "open":
        raise ValueError(f"review item is not open: {review_id}")
    transactions = [
        txn
        for txn in (store.get_transaction(subject_id) for subject_id in item.subject_ids)
        if txn is not None
    ]
    if len(transactions) != len(item.subject_ids):
        raise ValueError(f"review subjects not found: {item.subject_ids}")
    if action == "confirm":
        if item.type == "funding":
            raise ValueError("funding review requires explicit account assignment")
        chosen_category = category or item.suggestion
        if item.type == "category" and transactions and chosen_category:
            store.update_transaction(
                transactions[0].id,
                category_id=chosen_category,
                category_source="manual",
            )
        elif item.type in {"duplicate", "transfer", "refund"} and transactions:
            from .duplicates import MatchCandidate, apply_match_groups

            apply_match_groups(
                store,
                [
                    MatchCandidate(
                        item.type,
                        transactions,
                        score=10,
                        evidence=item.evidence,
                        auto=True,
                    )
                ],
            )
        # Funding review is intentionally a no-op on ledger amounts.
    elif action != "reject":
        raise ValueError(f"unknown review action: {action}")

    if action == "reject" and item.type in {"duplicate", "transfer", "refund"}:
        for txn in transactions:
            store.update_transaction(txn.id, match_status="rejected")

    status = "confirmed" if action == "confirm" else "rejected"
    store.conn.execute(
        "UPDATE review_items SET status = ? WHERE id = ?",
        (status, review_id),
    )
    store.conn.execute(
        "INSERT INTO decisions(subject_type, subject_id, action, reason, created_at) "
        "VALUES ('review', ?, ?, ?, ?)",
        (review_id, action, reason, datetime.now().isoformat(timespec="seconds")),
    )
    store.commit()


def assign_funding(
    store: Store,
    review_id: int,
    *,
    kind: str,
    institution: str = "",
    tail: str = "",
    name: str = "",
) -> None:
    item = store.get_review_item(review_id)
    if item is None:
        raise ValueError(f"review item not found: {review_id}")
    if item.status != "open":
        raise ValueError(f"review item is not open: {review_id}")
    if item.type != "funding" or len(item.subject_ids) != 1:
        raise ValueError("review item is not a funding review")
    transaction = store.get_transaction(item.subject_ids[0])
    if transaction is None:
        raise ValueError("funding review subject not found")
    ref = AccountRef(
        AccountKind(kind),
        institution=institution,
        tail=tail,
        name=name or f"{institution}尾号{tail}" if tail else name,
    )
    account_id = store.get_or_create_account(ref)
    _assign_funding_account(store, review_id, transaction.id, account_id)


def _assign_funding_account(
    store: Store,
    review_id: int,
    transaction_id: int,
    account_id: int,
) -> None:
    store.update_transaction(
        transaction_id,
        funding_account_id=account_id,
    )
    store.conn.execute(
        "UPDATE review_items SET status = 'confirmed' WHERE id = ?",
        (review_id,),
    )
    store.conn.execute(
        "INSERT INTO decisions(subject_type, subject_id, action, reason, created_at) "
        "VALUES ('review', ?, 'assign_funding', ?, ?)",
        (
            review_id,
            f"funding_account_id={account_id}",
            datetime.now().isoformat(timespec="seconds"),
        ),
    )
    store.commit()


def assign_funding_account(store: Store, review_id: int, account_id: int) -> None:
    item = store.get_review_item(review_id)
    if item is None:
        raise ValueError(f"review item not found: {review_id}")
    if item.status != "open":
        raise ValueError(f"review item is not open: {review_id}")
    if item.type != "funding" or len(item.subject_ids) != 1:
        raise ValueError("review item is not a funding review")
    account = store.conn.execute(
        "SELECT id FROM accounts WHERE id = ?",
        (account_id,),
    ).fetchone()
    if account is None:
        raise ValueError(f"account not found: {account_id}")
    transaction = store.get_transaction(item.subject_ids[0])
    if transaction is None:
        raise ValueError("funding review subject not found")
    _assign_funding_account(store, review_id, transaction.id, account_id)


__all__ = [
    "assign_funding",
    "assign_funding_account",
    "create_review_item",
    "decide",
    "list_review_items",
]
