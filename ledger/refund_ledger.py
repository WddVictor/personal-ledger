from __future__ import annotations

from datetime import datetime

from .store import Store


class RefundLedger:
    """Persistent original -> refund links; one refund is linked at most once."""

    def __init__(self, store: Store):
        self.store = store

    def total_linked(self, original_id: int) -> int:
        row = self.store.conn.execute(
            "SELECT COALESCE(SUM(amount_cents), 0) AS n "
            "FROM refund_links WHERE original_transaction_id = ?",
            (original_id,),
        ).fetchone()
        return int(row["n"])

    def remaining(self, original_id: int) -> int:
        original = self.store.get_transaction(original_id)
        if original is None:
            return 0
        return max(0, original.amount_cents - self.total_linked(original_id))

    def linked_refund_ids(self) -> set[int]:
        return {
            int(row["refund_transaction_id"])
            for row in self.store.conn.execute(
                "SELECT refund_transaction_id FROM refund_links"
            )
        }

    def original_for_refund(self, refund_id: int) -> int | None:
        row = self.store.conn.execute(
            "SELECT original_transaction_id FROM refund_links "
            "WHERE refund_transaction_id = ?",
            (refund_id,),
        ).fetchone()
        return int(row["original_transaction_id"]) if row else None

    def link(
        self,
        original_id: int,
        refund_id: int,
        amount_cents: int,
        group_id: int | None = None,
    ) -> bool:
        cursor = self.store.conn.execute(
            """
            INSERT OR IGNORE INTO refund_links(
                original_transaction_id, refund_transaction_id, amount_cents,
                group_id, created_at
            ) VALUES (?, ?, ?, ?, ?)
            """,
            (
                original_id,
                refund_id,
                amount_cents,
                group_id,
                datetime.now().isoformat(timespec="seconds"),
            ),
        )
        return cursor.rowcount > 0


__all__ = ["RefundLedger"]
