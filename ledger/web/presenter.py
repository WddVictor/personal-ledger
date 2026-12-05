from __future__ import annotations

import calendar
import json
from datetime import date, datetime
from typing import Any

from ..matching.review import list_review_items
from ..funding_rules import list_funding_rules
from ..models import Direction, Platform, ReviewItem, TransactionRecord
from ..refund_ledger import RefundLedger
from ..report import ReportSummary, build_summary
from ..store import Store


KNOWN_TYPES = ("duplicate", "transfer", "refund", "category", "funding")

PLATFORM_LABELS = {
    Platform.WECHAT: "微信支付",
    Platform.ALIPAY: "支付宝",
    Platform.CMB: "招商银行",
}

PLATFORM_SHORT = {
    Platform.WECHAT: "微信",
    Platform.ALIPAY: "支付宝",
    Platform.CMB: "招行",
}

KIND_LABELS = {
    "wechat_wallet": "零钱",
    "alipay_balance": "余额",
    "bank_card": "储蓄卡",
    "credit_card": "信用卡",
    "investment": "理财",
}

DIRECTION_LABELS = {
    Direction.OUTFLOW: "out",
    Direction.INFLOW: "in",
    Direction.NEUTRAL: "neutral",
}


def format_cents(cents: int) -> str:
    return f"{'-' if cents < 0 else ''}¥{abs(cents) / 100:,.2f}"


def list_months(store: Store) -> list[str]:
    rows = store.conn.execute(
        """
        SELECT DISTINCT substr(occurred_at, 1, 7) AS month
        FROM transactions
        WHERE occurred_at IS NOT NULL AND occurred_at != ''
        ORDER BY month DESC
        """
    ).fetchall()
    return [row["month"] for row in rows if row["month"] and len(row["month"]) == 7]


def _resolve_month(store: Store, month: str | None, months: list[str]) -> str:
    if month:
        _validate_month(month)
        return month
    if months:
        return months[0]
    return date.today().strftime("%Y-%m")


def _validate_month(month: str) -> None:
    if len(month) != 7 or month[4] != "-":
        raise ValueError("month must be YYYY-MM")
    try:
        date.fromisoformat(f"{month}-01")
    except ValueError as exc:
        raise ValueError("month must be YYYY-MM") from exc


def _month_range(month: str) -> tuple[date, date]:
    start = date.fromisoformat(f"{month}-01")
    last = calendar.monthrange(start.year, start.month)[1]
    return start, date(start.year, start.month, last)


def _transaction_months(store: Store) -> dict[int, str]:
    rows = store.conn.execute("SELECT id, occurred_at FROM transactions").fetchall()
    return {int(row["id"]): row["occurred_at"] for row in rows}


def _count_review_items(store: Store, month: str, statuses: tuple[str, ...]) -> int:
    placeholders = ",".join("?" for _ in statuses)
    rows = store.conn.execute(
        f"SELECT subject_ids_json FROM review_items WHERE status IN ({placeholders})",
        statuses,
    ).fetchall()
    months = _transaction_months(store)
    count = 0
    for row in rows:
        subject_ids = json.loads(row["subject_ids_json"])
        if any(months.get(subject_id, "").startswith(month) for subject_id in subject_ids):
            count += 1
    return count


def _account_label(store: Store, txn: TransactionRecord) -> str:
    kind = txn.funding_account_kind
    if kind:
        return KIND_LABELS.get(kind, kind)
    if txn.channel_account_id:
        row = store.conn.execute(
            "SELECT kind FROM accounts WHERE id = ?", (txn.channel_account_id,)
        ).fetchone()
        if row is not None:
            return KIND_LABELS.get(row["kind"], row["kind"])
    if txn.platform == Platform.WECHAT:
        return "零钱"
    if txn.platform == Platform.ALIPAY:
        return "余额"
    if txn.platform == Platform.CMB:
        return "储蓄卡"
    return "未识别"


def _format_time(occurred_at: str) -> str:
    text = (occurred_at or "").strip()
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return text[:16]
    if len(text) <= 10:
        return parsed.strftime("%m-%d")
    return parsed.strftime("%m-%d %H:%M")


def _merchant(txn: TransactionRecord) -> str:
    return (txn.counterparty or txn.description or "未知商户").strip()


def _subject_payload(store: Store, txn: TransactionRecord, item: ReviewItem) -> dict[str, Any]:
    direction = DIRECTION_LABELS[txn.direction]
    unknown = (
        item.evidence.get("reason") == "partial_status_without_amount"
        and txn.id == item.evidence.get("refund_id")
    )
    dir_text = None
    if txn.is_refund:
        dir_text = "退款"
    if unknown:
        dir_text = "待核金额"
    return {
        "id": txn.id,
        "platform": "adjustment" if unknown else txn.platform.value,
        "time": _format_time(txn.occurred_at),
        "merchant": _merchant(txn),
        "desc": (
            "系统生成的部分退款调整"
            if unknown
            else txn.description or txn.source_status or "—"
        ),
        "amount": txn.amount_cents,
        "direction": direction,
        "tail": txn.funding_account_tail,
        "account": "系统生成" if unknown else _account_label(store, txn),
        "unknown": unknown,
        "dir_text": dir_text,
        "is_refund": txn.is_refund,
    }


def _time_evidence(first: TransactionRecord, second: TransactionRecord) -> str | None:
    try:
        left = datetime.fromisoformat(first.occurred_at)
        right = datetime.fromisoformat(second.occurred_at)
    except ValueError:
        return None
    seconds = abs((left - right).total_seconds())
    if seconds < 3600:
        return f"相隔 {max(1, round(seconds / 60))} 分钟"
    if seconds < 86400:
        return f"相隔 {round(seconds / 3600)} 小时"
    return f"相隔 {round(seconds / 86400)} 天"


def _same_tail(txns: list[TransactionRecord]) -> str:
    tails = [txn.funding_account_tail for txn in txns if txn.funding_account_tail]
    if len(tails) >= 2 and len(set(tails)) == 1:
        return tails[0]
    return ""


def _amount_evidence(item: ReviewItem, txns: list[TransactionRecord]) -> dict[str, str]:
    kind = item.evidence.get("amount")
    if kind == "exact" and txns:
        return {"text": f"金额一致 {format_cents(txns[0].amount_cents)}"}
    if kind == "sum" and len(txns) >= 2:
        total = txns[0].amount_cents
        others = sum(txn.amount_cents for txn in txns[1:])
        if total == others:
            return {"text": f"合计 {format_cents(total)}"}
        return {
            "text": f"金额合计不一致（差 {format_cents(abs(total - others))}）",
            "tone": "warn",
        }
    if kind == "mismatch" and len(txns) >= 2:
        diff = abs(txns[0].amount_cents - txns[1].amount_cents)
        return {
            "text": f"金额不一致（差 {format_cents(diff)}）",
            "tone": "warn",
        }
    if len(txns) >= 2:
        if all(txn.amount_cents == txns[0].amount_cents for txn in txns[1:]):
            return {"text": f"金额一致 {format_cents(txns[0].amount_cents)}"}
        others = sum(txn.amount_cents for txn in txns[1:])
        if others == txns[0].amount_cents:
            return {"text": f"合计 {format_cents(txns[0].amount_cents)}"}
    return {"text": "金额待核对", "tone": "warn"}


def _evidence(
    store: Store,
    item: ReviewItem,
    txns: list[TransactionRecord],
) -> list[dict[str, str]]:
    chips: list[dict[str, str]] = []
    first = txns[0]
    if item.type == "duplicate":
        chips.append(_amount_evidence(item, txns))
        tail = _same_tail(txns)
        if tail:
            chips.append({"text": f"同卡尾号 {tail}"})
        if len(txns) >= 2:
            time_text = _time_evidence(txns[0], txns[1])
            if time_text:
                chips.append({"text": time_text})
        unique = item.evidence.get("unique")
        if unique is True:
            chips.append({"text": "同额候选唯一"})
        elif unique is False:
            chips.append({"text": "同额候选不唯一", "tone": "warn"})
        return chips

    if item.type == "transfer":
        reason = item.evidence.get("reason")
        reason_text = {
            "investment_or_credit": "理财或还款关键词",
            "paired_transfer": "一出一进",
        }.get(reason, "内部搬运")
        chips.append({"text": reason_text})
        if len(txns) >= 2:
            if all(txn.amount_cents == first.amount_cents for txn in txns[1:]):
                chips.append({"text": f"金额一致 {format_cents(first.amount_cents)}"})
            else:
                chips.append(
                    {
                        "text": f"金额不一致（差 {format_cents(abs(first.amount_cents - txns[1].amount_cents))}）",
                        "tone": "warn",
                    }
                )
            time_text = _time_evidence(txns[0], txns[1])
            if time_text:
                chips.append({"text": time_text})
        tail = _same_tail(txns)
        if tail:
            chips.append({"text": f"同卡尾号 {tail}"})
        chips.append({"text": "不计收支"})
        return chips

    if item.type == "refund":
        original = _refund_original(item, txns)
        refund = _refund_leg(item, txns)
        unknown = item.evidence.get("reason") == "partial_status_without_amount"
        if original is not None:
            chips.append({"text": f"原消费 {format_cents(original.amount_cents)}"})
            remaining = RefundLedger(store).remaining(original.id)
            if unknown:
                chips.append({"text": "退款金额未知", "tone": "warn"})
            elif refund is not None:
                chips.append({"text": f"退款 {format_cents(refund.amount_cents)}"})
                if refund.amount_cents > remaining:
                    chips.append(
                        {
                            "text": f"超出剩余可冲正 {format_cents(remaining)}",
                            "tone": "warn",
                        }
                    )
            chips.append({"text": f"剩余可冲正 {format_cents(remaining)}"})
        if original is not None and refund is not None:
            time_text = _time_evidence(original, refund)
            if time_text:
                chips.append({"text": time_text})
        return chips

    if item.type == "category":
        chips.append({"text": f"商户：{_merchant(first)}"})
        if item.suggestion:
            chips.append({"text": f"建议：{item.suggestion}"})
        if item.confidence > 0:
            chips.append({"text": f"置信度 {round(item.confidence * 100)}%"})
        else:
            chips.append({"text": "需人工判断"})
        return chips

    if item.type == "funding":
        chips.append({"text": f"来源：{PLATFORM_LABELS[first.platform]}"})
        if not first.funding_account_tail:
            chips.append({"text": "账单未提供卡尾号"})
        chips.append({"text": "未识别出资账户", "tone": "warn"})
        return chips

    return chips


def _refund_original(item: ReviewItem, txns: list[TransactionRecord]) -> TransactionRecord | None:
    original_id = item.evidence.get("original_id")
    if original_id is not None:
        return next((txn for txn in txns if txn.id == original_id), None)
    return txns[0] if txns else None


def _refund_leg(item: ReviewItem, txns: list[TransactionRecord]) -> TransactionRecord | None:
    refund_id = item.evidence.get("refund_id")
    if refund_id is not None:
        return next((txn for txn in txns if txn.id == refund_id), None)
    return txns[1] if len(txns) > 1 else None


def _title(item: ReviewItem, txns: list[TransactionRecord]) -> str:
    first = txns[0]
    merchant = _merchant(first)
    if item.type == "duplicate":
        bank = next((txn for txn in txns if txn.platform == Platform.CMB), None)
        channel = next((txn for txn in txns if txn is not bank), None)
        if bank is not None and channel is not None:
            return f"{PLATFORM_SHORT[bank.platform]}与{PLATFORM_SHORT[channel.platform]}可能是同一笔"
        return "两笔渠道记录可能是同一笔"
    if item.type == "transfer":
        if len(txns) > 1:
            return "两笔转账，可能是同一笔搬运"
        return f"{merchant}可能是内部搬运"
    if item.type == "refund":
        return "退款对上一笔消费"
    if item.type == "category":
        return f"{merchant}该归到哪类"
    if item.type == "funding":
        return "这笔支付的出资账户待确认"
    return "待确认事项"


def _verdict(item: ReviewItem) -> str:
    return {
        "duplicate": "确认后银行卡这笔排除，渠道这笔保留；本月支出只计一次。",
        "transfer": "确认后标记为内部搬运，不计入收支。",
        "refund": "确认后退款冲减原消费，这笔支出按净额计算。",
        "category": "选择分类后写回账本；之后仍可在明细里改。",
        "funding": "指定出资账户后，这笔才能参与跨来源对账。",
    }.get(item.type, "")


def _connector(item: ReviewItem, txns: list[TransactionRecord]) -> tuple[str, str]:
    if item.type == "duplicate":
        if item.evidence.get("amount") == "sum":
            return "合计", "plus"
        return "同一笔？", "link-2"
    if item.type == "transfer":
        return ("资金搬运", "arrow-left-right") if len(txns) > 1 else ("", "")
    if item.type == "refund":
        return "冲正", "rotate-ccw"
    return "", ""


def _summary_amount(item: ReviewItem, txns: list[TransactionRecord]) -> int:
    if item.type == "refund":
        original = _refund_original(item, txns)
        return original.amount_cents if original is not None else txns[0].amount_cents
    return txns[0].amount_cents


def _summary_merchant(item: ReviewItem, txns: list[TransactionRecord]) -> str:
    if item.type == "refund":
        original = _refund_original(item, txns)
        return _merchant(original) if original is not None else _merchant(txns[0])
    return _merchant(txns[0])


def _side_note(item: ReviewItem, txns: list[TransactionRecord]) -> dict[str, str] | None:
    if item.type != "transfer" or len(txns) != 1:
        return None
    return {
        "kicker": "资金去向",
        "title": _merchant(txns[0]),
        "body": "系统按理财、还款或账户互转关键词识别，不计收支。",
        "route": "内部搬运",
    }


def _present_item(
    store: Store,
    item: ReviewItem,
    all_transactions: list[TransactionRecord],
) -> dict[str, Any] | None:
    if item.type not in KNOWN_TYPES:
        return None
    by_id = {txn.id: txn for txn in all_transactions}
    txns = [by_id[subject_id] for subject_id in item.subject_ids if subject_id in by_id]
    if not txns:
        return None

    if item.type == "duplicate":
        txns.sort(key=lambda txn: 0 if txn.platform == Platform.CMB else 1)
    elif item.type == "refund":
        original_id = item.evidence.get("original_id")
        refund_id = item.evidence.get("refund_id")
        order = {original_id: 0, refund_id: 1}
        txns.sort(key=lambda txn: order.get(txn.id, 2))

    connector, connector_icon = _connector(item, txns)
    payload = {
        "id": item.id,
        "type": item.type,
        "title": _title(item, txns),
        "confidence": item.confidence,
        "suggestion": item.suggestion,
        "summary_amount_cents": _summary_amount(item, txns),
        "summary_merchant": _summary_merchant(item, txns),
        "subjects": [_subject_payload(store, txn, item) for txn in txns],
        "evidence": _evidence(store, item, txns),
        "connector": connector,
        "connector_icon": connector_icon,
        "verdict": _verdict(item),
        "zero": all(txn.amount_cents == 0 for txn in txns),
    }
    side_note = _side_note(item, txns)
    if side_note is not None:
        payload["side_note"] = side_note
    return payload


def _categories(store: Store) -> list[str]:
    rows = store.conn.execute(
        "SELECT name FROM categories WHERE kind = 'expense' ORDER BY rowid"
    ).fetchall()
    return [row["name"] for row in rows]


def _accounts(store: Store) -> list[dict[str, Any]]:
    rows = store.conn.execute(
        """
        SELECT a.id, a.kind, a.institution, a.tail, a.name,
               COUNT(t.id) AS transaction_count,
               COALESCE(SUM(t.effective_amount_cents), 0) AS total_cents
        FROM accounts a
        LEFT JOIN transactions t ON t.funding_account_id = a.id
        GROUP BY a.id
        ORDER BY
          CASE a.kind
            WHEN 'credit_card' THEN 0
            WHEN 'bank_card' THEN 1
            ELSE 2
          END,
          transaction_count DESC,
          a.id
        """
    ).fetchall()
    accounts: list[dict[str, Any]] = []
    for row in rows:
        if row["name"]:
            label = row["name"]
        else:
            kind = KIND_LABELS.get(row["kind"], row["kind"])
            tail = f"尾号 {row['tail']}" if row["tail"] else ""
            parts = [part for part in (row["institution"], kind + tail) if part]
            label = " · ".join(parts) or kind
        accounts.append(
            {
                "id": int(row["id"]),
                "label": label,
                "kind": row["kind"],
                "kind_label": KIND_LABELS.get(row["kind"], row["kind"]),
                "institution": row["institution"],
                "tail": row["tail"],
                "name": row["name"],
                "transaction_count": int(row["transaction_count"]),
                "total_cents": int(row["total_cents"]),
                "key": {
                    "kind": row["kind"],
                    "institution": row["institution"],
                    "tail": row["tail"],
                },
            }
        )
    return accounts


def _funding_label(row) -> str:
    if row["funding_name"]:
        return row["funding_name"]
    kind = KIND_LABELS.get(row["funding_kind"], row["funding_kind"] or "未识别")
    tail = f"尾号 {row['funding_tail']}" if row["funding_tail"] else ""
    parts = [part for part in (row["funding_institution"], kind + tail) if part]
    return " · ".join(parts) or kind


def _zero_transactions(store: Store, month: str) -> list[dict[str, Any]]:
    open_ids: set[int] = set()
    for row in store.conn.execute(
        "SELECT subject_ids_json FROM review_items WHERE status = 'open'"
    ).fetchall():
        open_ids.update(json.loads(row["subject_ids_json"]))
    rows = store.conn.execute(
        """
        SELECT t.id, t.occurred_at, t.platform, t.counterparty, t.description,
               t.source_file, t.stats_bucket, t.match_status,
               a.name AS funding_name, a.kind AS funding_kind,
               a.institution AS funding_institution, a.tail AS funding_tail
        FROM transactions t
        LEFT JOIN accounts a ON a.id = t.funding_account_id
        WHERE t.amount_cents = 0
          AND substr(t.occurred_at, 1, 7) = ?
        ORDER BY t.occurred_at DESC, t.id DESC
        """,
        (month,),
    ).fetchall()
    return [
        {
            "id": int(row["id"]),
            "date": row["occurred_at"][:10],
            "platform": PLATFORM_LABELS.get(Platform(row["platform"]), row["platform"]),
            "merchant": row["counterparty"] or row["description"] or "未知商户",
            "description": row["description"],
            "source_file": row["source_file"],
            "funding_account": _funding_label(row),
            "in_review": int(row["id"]) in open_ids,
            "stats_bucket": row["stats_bucket"],
            "match_status": row["match_status"],
        }
        for row in rows
    ]


def _import_warnings(store: Store, month: str) -> list[str]:
    rows = store.conn.execute(
        """
        SELECT DISTINCT i.id, i.file_name, i.warnings_json
        FROM imports i
        JOIN transactions t ON t.import_id = i.id
        WHERE i.status = 'imported'
          AND substr(t.occurred_at, 1, 7) = ?
        """,
        (month,),
    ).fetchall()
    warnings: list[str] = []
    for row in rows:
        for warning in json.loads(row["warnings_json"]):
            warnings.append(f"{row['file_name']}: {warning}")
    return warnings


def _category_rows(values: dict[str, int]) -> list[dict[str, Any]]:
    total = sum(abs(value) for value in values.values()) or 1
    return [
        {
            "name": name,
            "cents": value,
            "pct": abs(value) / total,
        }
        for name, value in sorted(
            values.items(),
            key=lambda item: abs(item[1]),
            reverse=True,
        )
    ]


def _report_payload(
    month: str,
    summary: ReportSummary,
    warnings: list[str],
) -> dict[str, Any]:
    return {
        "month": month,
        "summary": {
            "income_cents": summary.total_income_cents,
            "expense_cents": summary.total_expense_cents,
            "net_cents": summary.total_income_cents - summary.total_expense_cents,
            "transfer_cents": summary.transfer_total_cents,
            "refund_cents": summary.refund_total_cents,
            "transaction_count": summary.transaction_count,
            "review_count": summary.review_count,
        },
        "expense_categories": _category_rows(summary.categories),
        "income_categories": _category_rows(summary.income_categories),
        "top_merchants": [
            {"name": name, "cents": cents}
            for name, cents in summary.top_merchants
        ],
        "warnings": warnings,
    }


def build_review_payload(store: Store, month: str | None = None) -> dict[str, Any]:
    months = list_months(store)
    resolved = _resolve_month(store, month, months)
    if resolved not in months:
        months = [resolved, *months]

    transactions = store.list_transactions()
    open_items = list_review_items(store, resolved)
    presented = [
        payload
        for item in open_items
        if (payload := _present_item(store, item, transactions)) is not None
    ]
    processed = _count_review_items(store, resolved, ("confirmed", "rejected"))
    start, end = _month_range(resolved)
    warnings = _import_warnings(store, resolved)
    zero_transactions = _zero_transactions(store, resolved)
    summary = build_summary(
        transactions,
        start,
        end,
        review_count=len(open_items),
        warnings=warnings,
    )

    counts = {key: 0 for key in ("all", *KNOWN_TYPES)}
    for item in presented:
        counts["all"] += 1
        if item["type"] in counts:
            counts[item["type"]] += 1

    categories = _categories(store)
    for item in open_items:
        if item.type == "category" and item.suggestion and item.suggestion not in categories:
            categories.append(item.suggestion)

    return {
        "month": resolved,
        "months": months,
        "has_transactions": bool(transactions),
        "processed": processed,
        "total": processed + len(presented),
        "counts": counts,
        "summary": {
            "income_cents": summary.total_income_cents,
            "expense_cents": summary.total_expense_cents,
            "net_cents": summary.total_income_cents - summary.total_expense_cents,
        },
        "report": _report_payload(resolved, summary, warnings),
        "features": ["review", "import", "report", "rules"],
        "categories": categories,
        "accounts": _accounts(store),
        "funding_rules": list_funding_rules(store),
        "zero_transactions": zero_transactions,
        "zero_count": len(zero_transactions),
        "items": presented,
    }


__all__ = ["build_review_payload", "format_cents", "list_months"]
