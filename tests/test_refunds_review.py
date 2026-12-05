import pytest

from ledger.matching.refunds import (
    match_refunds,
    suppress_refund_copies,
    unmatched_refund_bucket,
)
from ledger.refund_ledger import RefundLedger
from ledger.matching.review import create_review_item, decide, list_review_items
from ledger.matching.review import assign_funding, assign_funding_account
from ledger.matching.duplicates import MatchCandidate, apply_match_groups
from ledger.models import AccountKind, AccountRef, Direction, Platform
from tests.factories import insert_txn, make_txn


def test_cross_month_refund_is_negative_expense():
    original = make_txn(
        id=1,
        direction=Direction.OUTFLOW,
        amount_cents=10000,
        occurred_at="2026-01-31T20:00:00",
    )
    refund = make_txn(
        id=2,
        direction=Direction.INFLOW,
        amount_cents=10000,
        occurred_at="2026-02-01T09:00:00",
        is_refund=True,
    )
    groups = match_refunds([original, refund])
    assert groups[0].kind == "refund"
    assert groups[0].evidence["refund_id"] == 2


def test_unmatched_refund_becomes_income():
    refund = make_txn(
        id=2,
        direction=Direction.INFLOW,
        amount_cents=10000,
        is_refund=True,
    )
    assert unmatched_refund_bucket(refund) == "income"


def test_alipay_neutral_refund_can_be_matched():
    original = make_txn(
        id=1,
        direction=Direction.OUTFLOW,
        amount_cents=10000,
        occurred_at="2026-11-01T10:00:00",
    )
    refund = make_txn(
        id=2,
        direction=Direction.NEUTRAL,
        amount_cents=10000,
        occurred_at="2026-11-02T10:00:00",
        is_refund=True,
    )
    groups = match_refunds([original, refund])
    assert groups[0].kind == "refund"


def test_two_partial_refunds_can_share_one_original():
    original = make_txn(
        id=1,
        direction=Direction.OUTFLOW,
        amount_cents=10000,
        occurred_at="2026-11-01T10:00:00",
    )
    first = make_txn(
        id=2,
        direction=Direction.INFLOW,
        amount_cents=3000,
        occurred_at="2026-11-02T10:00:00",
        is_refund=True,
    )
    second = make_txn(
        id=3,
        direction=Direction.INFLOW,
        amount_cents=4000,
        occurred_at="2026-11-03T10:00:00",
        is_refund=True,
    )
    assert len(match_refunds([original, first, second])) == 2


def test_review_item_has_type_and_can_be_confirmed(store):
    txn_id = insert_txn(store, make_txn(id=1, counterparty="便利店"))
    item_id = create_review_item(
        store,
        type="category",
        subject_ids=[txn_id],
        suggestion="餐饮",
    )
    decide(store, item_id, "confirm")
    item = store.get_review_item(item_id)
    assert item.type == "category"
    assert item.status == "confirmed"
    assert store.get_transaction(txn_id).category_id == "餐饮"
    assert list_review_items(store) == []


def test_confirm_duplicate_review_applies_buckets(store):
    bank_id = insert_txn(
        store,
        make_txn(
            id=1,
            platform=Platform.CMB,
            direction=Direction.OUTFLOW,
            amount_cents=10000,
        ),
    )
    channel_id = insert_txn(
        store,
        make_txn(
            id=2,
            platform=Platform.ALIPAY,
            direction=Direction.OUTFLOW,
            amount_cents=10000,
        ),
    )
    item_id = create_review_item(
        store,
        type="duplicate",
        subject_ids=[bank_id, channel_id],
        suggestion="duplicate",
        evidence={"amount": "exact"},
    )
    decide(store, item_id, "confirm")
    assert store.get_transaction(bank_id).stats_bucket == "exclude"
    assert store.get_transaction(channel_id).match_status == "canonical"


def test_reject_duplicate_review_marks_subjects_and_clears_queue(store):
    bank_id = insert_txn(store, make_txn(id=1, platform=Platform.CMB))
    channel_id = insert_txn(store, make_txn(id=2, platform=Platform.ALIPAY))
    item_id = create_review_item(
        store,
        type="duplicate",
        subject_ids=[bank_id, channel_id],
        suggestion="duplicate",
    )
    decide(store, item_id, "reject")
    assert store.get_transaction(bank_id).match_status == "rejected"
    assert store.get_transaction(channel_id).match_status == "rejected"
    assert list_review_items(store) == []


def test_refund_copy_across_sources_is_suppressed(store):
    bank_id = insert_txn(
        store,
        make_txn(
            id=1,
            platform=Platform.CMB,
            direction=Direction.INFLOW,
            amount_cents=1000,
            occurred_at="2026-11-02T10:00:00",
            is_refund=True,
            stats_bucket="income",
        ),
    )
    channel_id = insert_txn(
        store,
        make_txn(
            id=2,
            platform=Platform.ALIPAY,
            direction=Direction.INFLOW,
            amount_cents=1000,
            occurred_at="2026-11-02T11:00:00",
            is_refund=True,
            stats_bucket="income",
        ),
    )
    assert suppress_refund_copies(store) == 1
    statuses = {
        store.get_transaction(bank_id).match_status,
        store.get_transaction(channel_id).match_status,
    }
    assert "refund_duplicate" in statuses


def test_refund_ledger_tracks_remaining_and_prevents_double_link(store):
    original_id = insert_txn(
        store,
        make_txn(
            id=1,
            direction=Direction.OUTFLOW,
            amount_cents=10000,
            occurred_at="2026-11-01T10:00:00",
        ),
    )
    first_refund_id = insert_txn(
        store,
        make_txn(
            id=2,
            direction=Direction.INFLOW,
            amount_cents=3000,
            is_refund=True,
            occurred_at="2026-11-02T10:00:00",
        ),
    )
    second_refund_id = insert_txn(
        store,
        make_txn(
            id=3,
            direction=Direction.INFLOW,
            amount_cents=4000,
            is_refund=True,
            occurred_at="2026-11-03T10:00:00",
        ),
    )
    ledger = RefundLedger(store)
    assert ledger.link(original_id, first_refund_id, 3000, None) is True
    assert ledger.remaining(original_id) == 7000
    assert ledger.link(original_id, first_refund_id, 3000, None) is False
    assert ledger.link(original_id, second_refund_id, 4000, None) is True
    assert ledger.remaining(original_id) == 3000


def test_assign_funding_resolves_review_and_sets_transaction(store):
    txn_id = insert_txn(store, make_txn(id=1, counterparty="未知支付方式"))
    item_id = create_review_item(
        store,
        type="funding",
        subject_ids=[txn_id],
        suggestion="confirm funding account",
    )
    assign_funding(
        store,
        item_id,
        kind="bank_card",
        institution="招商银行",
        tail="1234",
        name="招商银行储蓄卡(1234)",
    )
    assert store.get_transaction(txn_id).funding_account_tail == "1234"
    assert store.get_review_item(item_id).status == "confirmed"


def test_category_confirm_uses_explicit_category(store):
    txn_id = insert_txn(store, make_txn(id=1, counterparty="美团外卖"))
    item_id = create_review_item(
        store,
        type="category",
        subject_ids=[txn_id],
        suggestion="餐饮",
    )
    decide(store, item_id, "confirm", category="交通")
    assert store.get_transaction(txn_id).category_id == "交通"
    assert store.get_review_item(item_id).status == "confirmed"


def test_assign_funding_account_uses_existing_account(store):
    account_id = store.get_or_create_account(
        AccountRef(AccountKind.BANK_CARD, institution="招商银行", tail="1234")
    )
    txn_id = insert_txn(store, make_txn(id=1, counterparty="未知支付方式"))
    item_id = create_review_item(
        store,
        type="funding",
        subject_ids=[txn_id],
        suggestion="assign funding account",
    )
    assign_funding_account(store, item_id, account_id)
    txn = store.get_transaction(txn_id)
    assert txn.funding_account_id == account_id
    assert txn.funding_account_kind == "bank_card"
    assert txn.funding_account_tail == "1234"
    assert store.get_review_item(item_id).status == "confirmed"


def test_review_cannot_be_confirmed_twice(store):
    txn_id = insert_txn(store, make_txn(id=1, counterparty="美团外卖"))
    item_id = create_review_item(store, "category", [txn_id], "餐饮")
    decide(store, item_id, "confirm")
    with pytest.raises(ValueError, match="not open"):
        decide(store, item_id, "confirm")


def test_funding_review_cannot_be_reassigned_after_confirm(store):
    account_id = store.get_or_create_account(
        AccountRef(AccountKind.BANK_CARD, institution="招商银行", tail="1234")
    )
    txn_id = insert_txn(store, make_txn(id=1, counterparty="未知支付方式"))
    item_id = create_review_item(store, "funding", [txn_id], "assign")
    assign_funding_account(store, item_id, account_id)
    with pytest.raises(ValueError, match="not open"):
        assign_funding_account(store, item_id, account_id)


def test_staged_refunds_never_exceed_original(store):
    original_id = insert_txn(
        store,
        make_txn(id=1, amount_cents=10000, occurred_at="2026-11-01T10:00:00"),
    )
    refund_ids = [
        insert_txn(
            store,
            make_txn(
                id=index,
                direction=Direction.INFLOW,
                amount_cents=amount,
                occurred_at=f"2026-11-0{index}T10:00:00",
                is_refund=True,
            ),
        )
        for index, amount in ((2, 3000), (3, 4000), (4, 6000))
    ]
    ledger = RefundLedger(store)
    groups = match_refunds(store.list_transactions(), ledger)
    apply_match_groups(store, groups)
    assert ledger.remaining(original_id) == 3000
    linked = [
        refund_id
        for refund_id in refund_ids
        if ledger.original_for_refund(refund_id) == original_id
    ]
    assert len(linked) == 2


def test_review_candidate_is_not_duplicated_on_rerun(store):
    group = MatchCandidate(
        "duplicate",
        [make_txn(id=1), make_txn(id=2)],
        score=5,
        evidence={"amount": "mismatch"},
        auto=False,
    )
    apply_match_groups(store, [group])
    apply_match_groups(store, [group])
    count = store.conn.execute("SELECT COUNT(*) FROM review_items").fetchone()[0]
    assert count == 1
