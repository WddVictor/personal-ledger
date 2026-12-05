import pytest

from ledger.funding_rules import (
    apply_funding_account_rules,
    create_merge_rule,
    delete_funding_rule,
    list_funding_accounts,
    list_funding_rules,
    preview_merge,
)
from ledger.models import AccountKind, AccountRef, Platform
from tests.factories import insert_txn, make_txn


def _credit_account(store, suffix: str = "") -> int:
    return store.get_or_create_account(
        AccountRef(
            AccountKind.CREDIT_CARD,
            institution="招商银行",
            tail="9995",
            name=f"招商银行信用卡(9995){suffix}",
        )
    )


def _txn(store, account_id: int, txn_id: int) -> int:
    inserted = insert_txn(
        store,
        make_txn(
            id=txn_id,
            platform=Platform.ALIPAY,
            amount_cents=1000,
            effective_amount_cents=1000,
            occurred_at="2026-11-01T12:00:00",
        ),
    )
    store.update_transaction(inserted, funding_account_id=account_id)
    store.commit()
    return inserted


def test_preview_matches_same_tail_and_different_name_suffixes(store):
    canonical = _credit_account(store)
    coupon = _credit_account(store, "&现金抵价券")
    red_packet = _credit_account(store, "&红包")
    _txn(store, canonical, 1)
    _txn(store, coupon, 2)
    _txn(store, red_packet, 3)

    accounts = list_funding_accounts(store)
    assert [item["transaction_count"] for item in accounts if item["id"] == canonical] == [1]

    preview = preview_merge(store, [canonical, coupon, red_packet], canonical)
    assert len(preview["matched_accounts"]) == 3
    assert len(preview["moved_accounts"]) == 2
    assert preview["moved_transaction_count"] == 2
    assert preview["canonical"]["id"] == canonical
    assert preview["source_keys"] == [
        {"kind": "credit_card", "institution": "招商银行", "tail": "9995"}
    ]


def test_merge_rule_moves_transactions_and_is_reapplied_to_new_variants(store):
    canonical = _credit_account(store)
    coupon = _credit_account(store, "&现金抵价券")
    red_packet = _credit_account(store, "&红包")
    first = _txn(store, canonical, 1)
    second = _txn(store, coupon, 2)
    third = _txn(store, red_packet, 3)

    rule_id, preview = create_merge_rule(
        store,
        "招行信用卡归并",
        [canonical, coupon, red_packet],
        canonical,
    )

    assert preview["moved_transaction_count"] == 2
    for txn_id in (first, second, third):
        txn = store.get_transaction(txn_id)
        assert txn.funding_account_id == canonical
        assert txn.funding_account_tail == "9995"

    rules = list_funding_rules(store)
    assert rules[0]["id"] == rule_id
    assert rules[0]["name"] == "招行信用卡归并"
    assert rules[0]["canonical_account_id"] == canonical
    assert rules[0]["canonical_label"] == "招商银行信用卡(9995)"
    assert rules[0]["source_key_count"] == 1
    assert store.conn.execute("SELECT COUNT(*) FROM funding_account_moves").fetchone()[0] == 2

    new_variant = _credit_account(store, "&优惠")
    fourth = _txn(store, new_variant, 4)
    assert apply_funding_account_rules(store) == 1
    assert store.get_transaction(fourth).funding_account_id == canonical

    assert apply_funding_account_rules(store) == 0
    assert store.conn.execute("SELECT COUNT(*) FROM funding_account_moves").fetchone()[0] == 3


def test_deleting_rule_stops_future_moves_but_keeps_existing_merge(store):
    canonical = _credit_account(store)
    variant = _credit_account(store, "&优惠")
    _txn(store, variant, 1)
    rule_id, _ = create_merge_rule(store, "归并", [canonical, variant], canonical)
    assert delete_funding_rule(store, rule_id) is True

    another = _credit_account(store, "&红包")
    txn_id = _txn(store, another, 2)
    assert apply_funding_account_rules(store) == 0
    assert store.get_transaction(txn_id).funding_account_id == another


def test_preview_rejects_accounts_without_tail(store):
    first = store.get_or_create_account(
        AccountRef(AccountKind.INVESTMENT, institution="支付宝", name="余额宝")
    )
    second = store.get_or_create_account(
        AccountRef(
            AccountKind.INVESTMENT,
            institution="支付宝",
            name="支付宝小荷包",
        )
    )

    with pytest.raises(ValueError, match="尾号"):
        preview_merge(store, [first, second], first)


def test_preview_requires_canonical_to_be_one_of_the_sources(store):
    canonical = _credit_account(store)
    variant = _credit_account(store, "&红包")
    unrelated = store.get_or_create_account(
        AccountRef(
            AccountKind.CREDIT_CARD,
            institution="招商银行",
            tail="1234",
            name="招商银行信用卡(1234)",
        )
    )

    with pytest.raises(ValueError, match="主账户"):
        preview_merge(store, [canonical, variant], unrelated)
