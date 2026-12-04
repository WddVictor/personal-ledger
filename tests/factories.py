from __future__ import annotations

from pathlib import Path
import json
import uuid
from datetime import datetime

from openpyxl import Workbook

from ledger.models import Direction, ParsedRow, Platform, TransactionRecord


ALIPAY_HEADER = [
    "交易时间",
    "交易分类",
    "交易对方",
    "对方账号",
    "商品说明",
    "收/支",
    "金额",
    "收/付款方式",
    "交易状态",
    "交易订单号",
    "商家订单号",
    "备注",
]


def write_alipay_csv(
    path: Path,
    rows: list[dict],
    declared: dict | None = None,
) -> Path:
    declared = declared or {}
    count = declared.get("count", len(rows))
    income = declared.get("income", 0)
    expense = declared.get("expense", 0)
    neutral = declared.get("neutral", 0)
    income_count = declared.get(
        "income_count",
        sum(1 for row in rows if row.get("direction") == "收入"),
    )
    expense_count = declared.get(
        "expense_count",
        sum(1 for row in rows if row.get("direction") == "支出"),
    )
    neutral_count = declared.get(
        "neutral_count",
        sum(1 for row in rows if row.get("direction") == "不计收支"),
    )
    lines = [
        "支付宝交易明细",
        f"共{count}笔记录",
        f"收入：{income_count}笔 {income / 100:.2f}元",
        f"支出：{expense_count}笔 {expense / 100:.2f}元",
        f"不计收支：{neutral_count}笔 {neutral / 100:.2f}元",
        "",
        ",".join(ALIPAY_HEADER),
    ]
    for row in rows:
        values = [
            row.get("time", ""),
            row.get("category", ""),
            row.get("counterparty", ""),
            row.get("counterparty_account", ""),
            row.get("description", ""),
            row.get("direction", ""),
            row.get("amount", ""),
            row.get("pay_method", ""),
            row.get("status", "交易成功"),
            row.get("order_id", ""),
            row.get("merchant_order_id", ""),
            row.get("remark", ""),
        ]
        lines.append(",".join(str(value) for value in values))
    path.write_bytes("\n".join(lines).encode("gb18030"))
    return path


def make_parsed_row(**overrides) -> ParsedRow:
    values = {
        "platform": Platform.CMB,
        "occurred_at": "2026-11-01T10:00:00",
        "amount_cents": 1000,
        "direction": Direction.OUTFLOW,
        "counterparty": "测试商户",
        "description": "测试",
        "source_status": "交易成功",
        "is_successful": True,
        "time_precision": "second",
    }
    values.update(overrides)
    return ParsedRow(**values)


def make_txn(**overrides) -> TransactionRecord:
    values = {
        "id": 1,
        "platform": Platform.ALIPAY,
        "occurred_at": "2026-11-15T12:00:00",
        "amount_cents": 1000,
        "direction": Direction.OUTFLOW,
        "stats_bucket": "expense",
        "effective_amount_cents": 1000,
        "match_status": "normal",
        "source_status": "",
        "counterparty": "测试商户",
        "description": "测试",
        "funding_account_kind": "",
        "funding_account_tail": "",
        "category_source": "uncategorized",
    }
    values.update(overrides)
    values.setdefault(
        "included_in_stats",
        values["stats_bucket"] in {"expense", "income"},
    )
    return TransactionRecord(**values)


def insert_txn(store, txn: TransactionRecord) -> int:
    import_id = store.insert_import(
        file_name=f"test-{txn.id}.csv",
        file_sha256=uuid.uuid4().hex,
        parser_key="test",
        parser_version="1",
        imported_at=datetime.now().isoformat(timespec="seconds"),
        period_start=None,
        period_end=None,
        declared_count=None,
        parsed_count=1,
        status="imported",
        warnings=[],
    )
    raw_id = store.insert_raw_record(
        import_id,
        0,
        json.dumps({}, ensure_ascii=False),
        uuid.uuid4().hex,
    )
    new_id = store.insert_transaction(
        raw_record_id=raw_id,
        import_id=import_id,
        platform=txn.platform.value,
        occurred_at=txn.occurred_at,
        time_precision="second",
        amount_cents=txn.amount_cents,
        direction=txn.direction.value,
        source_status=txn.source_status,
        is_successful=txn.is_successful,
        channel_account_id=None,
        funding_account_id=None,
        counterparty=txn.counterparty,
        description=txn.description,
        external_id=txn.external_id,
        merchant_order_id="",
        pay_method_raw="",
        balance_after_cents=txn.balance_after_cents,
        is_refund=txn.is_refund,
        is_self_transfer=txn.is_self_transfer,
        stats_bucket=txn.stats_bucket,
        effective_amount_cents=txn.effective_amount_cents,
        match_status=txn.match_status,
        source_file="test",
    )
    store.commit()
    return new_id


WECHAT_HEADER = [
    "交易时间",
    "交易类型",
    "交易对方",
    "商品",
    "收/支",
    "金额(元)",
    "支付方式",
    "当前状态",
    "交易单号",
    "商户单号",
    "备注",
]


def write_wechat_xlsx(
    path: Path,
    rows: list[dict],
    declared: dict | None = None,
) -> Path:
    declared = declared or {}
    wb = Workbook()
    ws = wb.active
    ws.append(["微信支付账单明细"])
    ws.append([f"共{declared.get('count', len(rows))}笔记录"])
    ws.append(
        [f"收入：{declared.get('income_count', 0)}笔 "
         f"{declared.get('income', 0) / 100:.2f}元"]
    )
    ws.append(
        [f"支出：{declared.get('expense_count', 0)}笔 "
         f"{declared.get('expense', 0) / 100:.2f}元"]
    )
    ws.append(
        [f"中性交易：{declared.get('neutral_count', 0)}笔 "
         f"{declared.get('neutral', 0) / 100:.2f}元"]
    )
    for _ in range(6):
        ws.append([])
    ws.append(WECHAT_HEADER)
    for row in rows:
        values = [
            row.get("time", ""),
            row.get("type", "商户消费"),
            row.get("counterparty", ""),
            row.get("description", ""),
            row.get("direction", ""),
            row.get("amount", ""),
            row.get("pay_method", "/"),
            row.get("status", "支付成功"),
            row.get("order_id", ""),
            row.get("merchant_order_id", ""),
            row.get("remark", "/"),
        ]
        ws.append(values)
    wb.save(path)
    return path
