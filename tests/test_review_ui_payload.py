from ledger.matching.review import create_review_item, decide
from ledger.models import AccountKind, AccountRef, Platform
from ledger.web.presenter import build_review_payload
from tests.factories import insert_txn, make_txn


def _bank_account(store, tail="1234"):
    return store.get_or_create_account(
        AccountRef(
            AccountKind.BANK_CARD,
            institution="招商银行",
            tail=tail,
            name=f"招商银行储蓄卡({tail})",
        )
    )


def test_payload_presents_duplicate_item_and_month_counts(store):
    bank_id = insert_txn(
        store,
        make_txn(
            id=1,
            platform=Platform.CMB,
            amount_cents=12800,
            occurred_at="2026-11-03T18:42:00",
            counterparty="财付通-全家便利店",
            description="快捷支付",
        ),
    )
    channel_id = insert_txn(
        store,
        make_txn(
            id=2,
            platform=Platform.WECHAT,
            amount_cents=12800,
            occurred_at="2026-11-03T18:41:00",
            counterparty="全家便利店（静安店）",
            description="微信支付",
        ),
    )
    account_id = _bank_account(store)
    store.update_transaction(bank_id, funding_account_id=account_id)
    store.update_transaction(channel_id, funding_account_id=account_id)
    store.commit()
    create_review_item(
        store,
        "duplicate",
        [bank_id, channel_id],
        "confirm or reject candidate",
        confidence=0.83,
        evidence={"amount": "exact", "unique": True},
    )

    payload = build_review_payload(store, "2026-11")

    assert payload["month"] == "2026-11"
    assert payload["months"] == ["2026-11"]
    assert payload["has_transactions"] is True
    assert payload["counts"]["all"] == 1
    assert payload["counts"]["duplicate"] == 1
    assert payload["processed"] == 0
    assert payload["total"] == 1
    item = payload["items"][0]
    assert item["type"] == "duplicate"
    assert item["title"] == "招行与微信可能是同一笔"
    assert item["subjects"][0]["platform"] == "cmb"
    assert item["subjects"][0]["account"] == "储蓄卡"
    assert item["subjects"][0]["tail"] == "1234"
    assert item["summary_amount_cents"] == 12800
    assert any("金额一致" in chip["text"] for chip in item["evidence"])
    assert any("同卡尾号 1234" in chip["text"] for chip in item["evidence"])
    assert item["connector"] == "同一笔？"


def test_payload_filters_by_month(store):
    month_txn = insert_txn(
        store,
        make_txn(
            id=1,
            platform=Platform.ALIPAY,
            amount_cents=4680,
            effective_amount_cents=4680,
            occurred_at="2026-11-10T12:18:00",
            counterparty="美团外卖",
        ),
    )
    old_txn = insert_txn(
        store,
        make_txn(
            id=2,
            platform=Platform.ALIPAY,
            amount_cents=1000,
            occurred_at="2026-10-10T12:18:00",
            counterparty="旧账单商户",
        ),
    )
    create_review_item(store, "category", [month_txn], "餐饮")
    create_review_item(store, "category", [old_txn], "餐饮")

    november = build_review_payload(store, "2026-11")
    october = build_review_payload(store, "2026-10")

    assert november["months"] == ["2026-11", "2026-10"]
    assert november["counts"]["all"] == 1
    assert october["counts"]["all"] == 1
    assert october["items"][0]["subjects"][0]["merchant"] == "旧账单商户"


def test_payload_counts_confirmed_item_as_processed(store):
    txn_id = insert_txn(
        store,
        make_txn(
            id=1,
            platform=Platform.ALIPAY,
            amount_cents=4680,
            effective_amount_cents=4680,
            occurred_at="2026-11-10T12:18:00",
            counterparty="美团外卖",
        ),
    )
    item_id = create_review_item(store, "category", [txn_id], "餐饮")
    decide(store, item_id, "confirm")

    payload = build_review_payload(store, "2026-11")

    assert payload["processed"] == 1
    assert payload["total"] == 1
    assert payload["items"] == []
    assert payload["counts"]["all"] == 0
    assert payload["summary"]["expense_cents"] == 4680
    report = payload["report"]
    assert report["month"] == "2026-11"
    assert report["summary"]["expense_cents"] == 4680
    assert report["summary"]["review_count"] == 0
    assert report["expense_categories"][0]["name"] == "餐饮"
    assert report["expense_categories"][0]["cents"] == 4680


def test_payload_marks_partial_refund_amount_unknown(store):
    original_id = insert_txn(
        store,
        make_txn(
            id=1,
            platform=Platform.WECHAT,
            amount_cents=128000,
            occurred_at="2026-11-06T12:20:00",
            counterparty="苹果官方旗舰店",
        ),
    )
    adjustment_id = insert_txn(
        store,
        make_txn(
            id=2,
            platform=Platform.WECHAT,
            amount_cents=128000,
            occurred_at="2026-11-06T12:30:00",
            counterparty="苹果官方旗舰店",
            description="status-only refund adjustment",
            is_refund=True,
        ),
    )
    create_review_item(
        store,
        "refund",
        [original_id, adjustment_id],
        "confirm partial refund adjustment",
        evidence={
            "refund_id": adjustment_id,
            "original_id": original_id,
            "reason": "partial_status_without_amount",
        },
    )

    payload = build_review_payload(store, "2026-11")

    item = payload["items"][0]
    assert item["type"] == "refund"
    assert item["subjects"][1]["unknown"] is True
    assert any("退款金额未知" in chip["text"] for chip in item["evidence"])


def test_report_includes_import_warnings_for_month(store):
    txn_id = insert_txn(
        store,
        make_txn(
            id=1,
            platform=Platform.ALIPAY,
            amount_cents=1000,
            effective_amount_cents=1000,
            occurred_at="2026-11-02T12:00:00",
            counterparty="测试商户",
        ),
    )
    import_id = store.conn.execute(
        "SELECT import_id FROM transactions WHERE id = ?", (txn_id,)
    ).fetchone()["import_id"]
    store.conn.execute(
        "UPDATE imports SET warnings_json = ? WHERE id = ?",
        ('["alipay declared amount mismatch"]', import_id),
    )
    store.commit()

    payload = build_review_payload(store, "2026-11")

    assert payload["report"]["warnings"] == [
        "test-1.csv: alipay declared amount mismatch"
    ]


def test_payload_marks_zero_items_and_lists_zero_transactions(store):
    zero_id = insert_txn(
        store,
        make_txn(
            id=1,
            platform=Platform.ALIPAY,
            amount_cents=0,
            effective_amount_cents=0,
            occurred_at="2026-11-02T10:00:00",
            counterparty="零元商户",
        ),
    )
    normal_id = insert_txn(
        store,
        make_txn(
            id=2,
            platform=Platform.ALIPAY,
            amount_cents=1000,
            effective_amount_cents=1000,
            occurred_at="2026-11-03T10:00:00",
            counterparty="正常商户",
        ),
    )
    create_review_item(store, "funding", [zero_id], "assign")
    create_review_item(store, "funding", [normal_id], "assign")

    payload = build_review_payload(store, "2026-11")

    items = {item["id"]: item for item in payload["items"]}
    zero_item = next(item for item in items.values() if item["subjects"][0]["id"] == zero_id)
    normal_item = next(item for item in items.values() if item["subjects"][0]["id"] == normal_id)
    assert zero_item["zero"] is True
    assert normal_item["zero"] is False
    assert payload["zero_count"] == 1
    assert payload["zero_transactions"][0]["id"] == zero_id
    assert payload["zero_transactions"][0]["in_review"] is True
    assert payload["report"]["summary"]["transaction_count"] == 1
