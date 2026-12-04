from ledger.importer import import_file, validate
from ledger.models import BillMeta, Capabilities, Direction, ParserKey, Platform
from ledger.parsers.base import ParseResult
from tests.factories import make_parsed_row, write_alipay_csv, write_wechat_xlsx


def test_wechat_summary_mismatch_is_hard_failure(tmp_path, store):
    path = write_wechat_xlsx(
        tmp_path / "wechat.xlsx",
        rows=[
            {
                "time": "2026-11-01 10:00:00",
                "counterparty": "店",
                "description": "咖啡",
                "direction": "支出",
                "amount": "10.00",
                "pay_method": "零钱",
                "status": "支付成功",
            }
        ],
        declared={"count": 1, "income": 0, "expense": 999, "neutral": 0},
    )
    outcome = import_file(store, path)
    assert outcome.status == "failed"
    assert store.count_transactions() == 0


def test_alipay_amount_mismatch_is_warning_not_failure(tmp_path, store):
    path = write_alipay_csv(
        tmp_path / "alipay.csv",
        rows=[
            {
                "time": "2026-11-01 10:00:00",
                "category": "餐饮美食",
                "counterparty": "店",
                "description": "午饭",
                "direction": "支出",
                "amount": "10.00",
                "pay_method": "账户余额",
                "status": "交易成功",
            }
        ],
        declared={"count": 1, "income": 0, "expense": 999, "neutral": 0},
    )
    outcome = import_file(store, path)
    assert outcome.status == "imported"
    assert outcome.warnings


def test_import_same_file_twice_is_idempotent(tmp_path, store):
    path = write_alipay_csv(
        tmp_path / "alipay.csv",
        rows=[
            {
                "time": "2026-11-01 10:00:00",
                "category": "餐饮美食",
                "counterparty": "店",
                "description": "午饭",
                "direction": "支出",
                "amount": "10.00",
                "pay_method": "账户余额",
                "status": "交易成功",
            }
        ],
        declared={"count": 1, "income": 0, "expense": 1000, "neutral": 0},
    )
    first = import_file(store, path)
    second = import_file(store, path)
    assert first.new_transactions > 0
    assert second.skipped is True
    assert store.count_transactions() == first.new_transactions


def test_cmb_balance_break_is_warning_not_hard_failure():
    result = ParseResult(
        parser_key=ParserKey(Platform.CMB, "pdf", "savings"),
        capabilities=Capabilities(has_running_balance=True),
        rows=[
            make_parsed_row(
                amount_cents=1000,
                direction=Direction.OUTFLOW,
                balance_after_cents=100000,
            ),
            make_parsed_row(
                amount_cents=1000,
                direction=Direction.OUTFLOW,
                balance_after_cents=50000,
            ),
        ],
        meta=BillMeta(),
    )
    report = validate(result)
    assert report.hard_failures == []
    assert any("balance" in warning.lower() for warning in report.warnings)


def test_malformed_file_returns_failed_instead_of_raising(tmp_path, store):
    path = write_alipay_csv(
        tmp_path / "bad.csv",
        rows=[
            {
                "time": "2026-11-01 10:00:00",
                "category": "餐饮美食",
                "counterparty": "店",
                "direction": "支出",
                "amount": "not-a-number",
                "pay_method": "账户余额",
                "status": "交易成功",
            }
        ],
        declared={"count": 1, "income": 0, "expense": 0, "neutral": 0},
    )
    outcome = import_file(store, path)
    assert outcome.status == "failed"
    assert outcome.warnings


def test_unknown_funding_account_creates_review_item(tmp_path, store):
    path = write_alipay_csv(
        tmp_path / "funding.csv",
        rows=[
            {
                "time": "2026-11-01 10:00:00",
                "category": "餐饮美食",
                "counterparty": "店",
                "direction": "支出",
                "amount": "10.00",
                "pay_method": "",
                "status": "交易成功",
            }
        ],
        declared={"count": 1, "income": 0, "expense": 1000, "neutral": 0},
    )
    import_file(store, path)
    count = store.conn.execute(
        "SELECT COUNT(*) FROM review_items WHERE type = 'funding'"
    ).fetchone()[0]
    assert count == 1


def test_overlapping_exports_do_not_double_count_shared_rows(tmp_path, store):
    shared = {
        "time": "2026-11-02 10:00:00",
        "category": "餐饮美食",
        "counterparty": "共享店",
        "direction": "支出",
        "amount": "10.00",
        "pay_method": "账户余额",
        "status": "交易成功",
        "order_id": "SHARED",
    }
    first = write_alipay_csv(
        tmp_path / "first.csv",
        rows=[
            {
                "time": "2026-11-01 10:00:00",
                "category": "餐饮美食",
                "counterparty": "甲",
                "direction": "支出",
                "amount": "1.00",
                "pay_method": "账户余额",
                "status": "交易成功",
                "order_id": "A",
            },
            shared,
        ],
        declared={"count": 2, "expense": 1100},
    )
    second = write_alipay_csv(
        tmp_path / "second.csv",
        rows=[
            shared,
            {
                "time": "2026-11-03 10:00:00",
                "category": "餐饮美食",
                "counterparty": "乙",
                "direction": "支出",
                "amount": "2.00",
                "pay_method": "账户余额",
                "status": "交易成功",
                "order_id": "C",
            },
        ],
        declared={"count": 2, "expense": 1200},
    )
    assert import_file(store, first).new_transactions == 2
    outcome = import_file(store, second)
    assert outcome.new_transactions == 1
    distinct = store.conn.execute(
        "SELECT COUNT(*) FROM transactions WHERE match_status != 'reimport_duplicate'"
    ).fetchone()[0]
    assert distinct == 3
