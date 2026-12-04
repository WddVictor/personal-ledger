from pathlib import Path

from ledger.models import AccountKind, Direction, ParserKey, Platform
from ledger.parsers.alipay_csv import parse
from tests.factories import write_alipay_csv


def write_alipay(tmp_path: Path) -> Path:
    return write_alipay_csv(
        tmp_path / "alipay.csv",
        rows=[
            {
                "time": "2026-11-01 12:00:00",
                "category": "餐饮美食",
                "counterparty": "便利店",
                "description": "午饭",
                "direction": "支出",
                "amount": "6.80",
                "pay_method": "招商银行信用卡(5678)",
                "status": "交易成功",
                "order_id": "T1",
                "merchant_order_id": "M1",
            },
            {
                "time": "2026-11-02 12:00:00",
                "category": "日用百货",
                "counterparty": "小荷包",
                "description": "转出",
                "direction": "不计收支",
                "amount": "506.00",
                "pay_method": "支付宝小荷包(xx)",
                "status": "交易成功",
                "order_id": "T2",
                "merchant_order_id": "M2",
            },
            {
                "time": "2026-11-03 12:00:00",
                "category": "退款",
                "counterparty": "商家",
                "description": "退款",
                "direction": "不计收支",
                "amount": "21.71",
                "pay_method": "账户余额",
                "status": "退款成功",
                "order_id": "T3",
                "merchant_order_id": "M3",
            },
            {
                "time": "2026-11-04 12:00:00",
                "category": "餐饮美食",
                "counterparty": "商家",
                "description": "关闭订单",
                "direction": "支出",
                "amount": "100.00",
                "pay_method": "账户余额",
                "status": "交易关闭",
                "order_id": "T4",
                "merchant_order_id": "M4",
            },
        ],
        declared={
            "count": 4,
            "income": 0,
            "expense": 10680,
            "neutral": 52771,
            "expense_count": 2,
            "neutral_count": 2,
        },
    )


def test_alipay_parser_shapes_rows(tmp_path):
    result = parse(write_alipay(tmp_path))
    assert result.parser_key == ParserKey(Platform.ALIPAY, "csv", "personal")
    assert len(result.rows) == 4
    assert result.meta.declared_count == 4
    assert result.rows[0].funding_account.kind == AccountKind.CREDIT_CARD
    assert result.rows[0].funding_account.tail == "5678"
    assert result.rows[1].direction == Direction.NEUTRAL
    assert result.rows[2].is_refund is True
    assert result.rows[3].is_successful is False
