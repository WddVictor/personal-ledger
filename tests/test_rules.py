from ledger.categorize.rules import CategoryRule, apply_rules, load_rules
from tests.factories import make_txn


def test_higher_priority_rule_wins():
    rules = [
        CategoryRule("r1", 10, "counterparty", "美团", "餐饮", True),
        CategoryRule("r2", 20, "counterparty", "美团", "外卖", True),
    ]
    result = apply_rules([make_txn(id=1, counterparty="美团外卖")], rules)
    assert result == [(1, "外卖", "r2")]


def test_manual_category_is_skipped_by_rules():
    txn = make_txn(
        id=1,
        counterparty="美团",
        category_source="manual",
        category_id="医疗",
    )
    rules = [CategoryRule("r1", 10, "counterparty", "美团", "餐饮", True)]
    assert apply_rules([txn], rules) == []


def test_default_rules_load():
    rules = load_rules()
    assert rules
