from ledger.models import AccountKind, Direction, ParserKey, Platform
from ledger.parsers.wechat_xlsx import parse
from tests.factories import write_wechat_xlsx


def test_wechat_parser_reads_summary_and_payment_methods(tmp_path):
    path = write_wechat_xlsx(
        tmp_path / "wechat.xlsx",
        rows=[
            {
                "time": "2026-11-01 10:00:00",
                "counterparty": "咖啡店",
                "description": "咖啡",
                "direction": "支出",
                "amount": 14.9,
                "pay_method": "零钱",
                "order_id": "W1",
                "merchant_order_id": "M1",
            },
            {
                "time": "2026-11-02 10:00:00",
                "counterparty": "京东",
                "description": "商品",
                "direction": "支出",
                "amount": 301.8,
                "pay_method": "招商银行信用卡(5678)",
                "order_id": "W2",
                "merchant_order_id": "M2",
            },
            {
                "time": "2026-11-03 10:00:00",
                "type": "转账",
                "counterparty": "朋友",
                "description": "转账",
                "direction": "收入",
                "amount": 168,
                "pay_method": "/",
                "status": "已存入零钱",
                "order_id": "W3",
                "merchant_order_id": "M3",
            },
        ],
        declared={
            "count": 3,
            "income": 16800,
            "expense": 31670,
            "neutral": 0,
            "income_count": 1,
            "expense_count": 2,
        },
    )

    result = parse(path)
    assert result.parser_key == ParserKey(Platform.WECHAT, "xlsx", "personal")
    assert len(result.rows) == 3
    assert result.meta.declared_count == 3
    assert result.meta.declared_income_cents == 16800
    assert result.rows[0].funding_account.kind == AccountKind.WECHAT_WALLET
    assert result.rows[1].funding_account.kind == AccountKind.CREDIT_CARD
    assert result.rows[2].direction == Direction.INFLOW
