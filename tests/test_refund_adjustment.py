from ledger.models import Direction, Platform
from ledger.refund_adjustment import create_status_refund_adjustments
from ledger.refund_adjustment import sync_refund_categories
from ledger.refund_ledger import RefundLedger
from tests.factories import insert_txn, make_txn


def test_status_only_refund_creates_one_negative_adjustment(store):
    original_id = insert_txn(
        store,
        make_txn(
            id=1,
            platform=Platform.WECHAT,
            direction=Direction.OUTFLOW,
            amount_cents=10000,
            occurred_at="2026-11-01T10:00:00",
            is_refund=True,
            source_status="已全额退款",
        ),
    )
    assert create_status_refund_adjustments(store) == 1
    assert create_status_refund_adjustments(store) == 0
    adjustment = store.conn.execute(
        "SELECT * FROM transactions WHERE source_status = 'refund_adjustment'"
    ).fetchone()
    assert adjustment["effective_amount_cents"] == -10000
    assert adjustment["stats_bucket"] == "expense"
    assert store.conn.execute("SELECT COUNT(*) FROM refund_links").fetchone()[0] == 1
    assert store.get_transaction(original_id).match_status == "refund_original"


def test_status_only_refund_skips_when_explicit_refund_exists(store):
    insert_txn(
        store,
        make_txn(
            id=1,
            platform=Platform.WECHAT,
            direction=Direction.OUTFLOW,
            amount_cents=10000,
            occurred_at="2026-11-01T10:00:00",
            is_refund=True,
            source_status="已退款",
        ),
    )
    insert_txn(
        store,
        make_txn(
            id=2,
            platform=Platform.WECHAT,
            direction=Direction.INFLOW,
            amount_cents=10000,
            occurred_at="2026-11-02T10:00:00",
            is_refund=True,
            source_status="退款成功",
        ),
    )
    assert create_status_refund_adjustments(store) == 0


def test_status_only_partial_refund_creates_review(store):
    insert_txn(
        store,
        make_txn(
            id=1,
            platform=Platform.ALIPAY,
            direction=Direction.OUTFLOW,
            amount_cents=10000,
            occurred_at="2026-11-01T10:00:00",
            is_refund=True,
            source_status="部分退款",
        ),
    )
    assert create_status_refund_adjustments(store) == 1
    assert store.conn.execute(
        "SELECT COUNT(*) FROM review_items WHERE type = 'refund'"
    ).fetchone()[0] == 1


def test_linked_refund_inherits_final_purchase_category(store):
    original_id = insert_txn(
        store,
        make_txn(id=1, amount_cents=1000, category_id="购物", category_source="rule"),
    )
    refund_id = insert_txn(
        store,
        make_txn(
            id=2,
            direction=Direction.INFLOW,
            amount_cents=1000,
            is_refund=True,
            category_id="退款",
            category_source="rule",
        ),
    )
    store.update_transaction(original_id, category_id="购物", category_source="rule")
    store.update_transaction(refund_id, category_id="退款", category_source="rule")
    RefundLedger(store).link(original_id, refund_id, 1000, None)
    assert sync_refund_categories(store) == 1
    assert store.get_transaction(refund_id).category_id == "购物"
