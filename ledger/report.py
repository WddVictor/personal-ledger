from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from .models import StatsBucket, TransactionRecord


@dataclass
class ReportSummary:
    period_start: date
    period_end: date
    total_income_cents: int = 0
    total_expense_cents: int = 0
    categories: dict[str, int] = field(default_factory=dict)
    income_categories: dict[str, int] = field(default_factory=dict)
    transfer_total_cents: int = 0
    review_count: int = 0
    warnings: list[str] = field(default_factory=list)
    top_merchants: list[tuple[str, int]] = field(default_factory=list)
    refund_total_cents: int = 0
    transaction_count: int = 0


def _in_range(txn: TransactionRecord, start: date, end: date) -> bool:
    try:
        day = date.fromisoformat(txn.occurred_at[:10])
    except ValueError:
        return False
    return start <= day <= end


def build_summary(
    transactions: list[TransactionRecord],
    start: date,
    end: date,
    *,
    review_count: int = 0,
    warnings: list[str] | None = None,
) -> ReportSummary:
    scoped = [
        txn
        for txn in transactions
        if txn.is_successful and _in_range(txn, start, end)
    ]
    included = [
        txn
        for txn in scoped
        if txn.included_in_stats and txn.amount_cents > 0
    ]
    expense = [txn for txn in included if txn.stats_bucket == StatsBucket.EXPENSE.value]
    income = [txn for txn in included if txn.stats_bucket == StatsBucket.INCOME.value]

    categories: Counter[str] = Counter()
    for txn in expense:
        categories[txn.category_id or "未分类"] += txn.effective_amount_cents
    income_categories: Counter[str] = Counter()
    for txn in income:
        income_categories[txn.category_id or "未分类"] += txn.effective_amount_cents
    merchants: Counter[str] = Counter()
    for txn in expense:
        merchants[txn.counterparty or "未知"] += max(0, txn.effective_amount_cents)

    return ReportSummary(
        period_start=start,
        period_end=end,
        total_income_cents=sum(txn.effective_amount_cents for txn in income),
        total_expense_cents=sum(txn.effective_amount_cents for txn in expense),
        categories=dict(categories),
        income_categories=dict(income_categories),
        transfer_total_cents=sum(
            txn.amount_cents
            for txn in scoped
            if txn.stats_bucket == StatsBucket.TRANSFER.value
        ),
        review_count=review_count,
        warnings=list(warnings or []),
        top_merchants=merchants.most_common(10),
        refund_total_cents=sum(
            -txn.effective_amount_cents
            for txn in expense
            if txn.effective_amount_cents < 0
        ),
        transaction_count=len(included),
    )


def _yuan(cents: int) -> str:
    return f"{cents / 100:,.2f}"


def _table(title: str, values: dict[str, int]) -> list[str]:
    lines = [f"### {title}", "", "| 分类 | 金额（元） | 占比 |", "|---|---:|---:|"]
    total = sum(abs(value) for value in values.values()) or 1
    for name, value in sorted(values.items(), key=lambda item: abs(item[1]), reverse=True):
        lines.append(f"| {name} | {_yuan(value)} | {abs(value) / total:.1%} |")
    if not values:
        lines.append("| 无 | 0.00 | 0.0% |")
    lines.append("")
    return lines


def write_report(summary: ReportSummary, path: Path) -> None:
    lines = [
        "# 个人流水月报",
        "",
        f"账期：{summary.period_start.isoformat()} 至 {summary.period_end.isoformat()}",
        "",
        "## 总览",
        "",
        f"- 总收入：¥{_yuan(summary.total_income_cents)}",
        f"- 总支出：¥{_yuan(summary.total_expense_cents)}",
        f"- 净结余：¥{_yuan(summary.total_income_cents - summary.total_expense_cents)}",
        f"- 计入统计交易：{summary.transaction_count} 笔",
        f"- 内部搬运总额：¥{_yuan(summary.transfer_total_cents)}（不计收支）",
        f"- 退款冲正：¥{_yuan(summary.refund_total_cents)}",
        f"- 待确认：{summary.review_count} 项",
        "",
        *_table("支出分类", summary.categories),
        *_table("收入分类", summary.income_categories),
        "### 支出最高商户",
        "",
        "| 商户 | 支出（元） |",
        "|---|---:|",
    ]
    if summary.top_merchants:
        for name, value in summary.top_merchants:
            lines.append(f"| {name} | {_yuan(value)} |")
    else:
        lines.append("| 无 | 0.00 |")
    lines.extend(["", "## 数据质量", ""])
    if summary.warnings:
        lines.extend(f"- {warning}" for warning in summary.warnings)
    else:
        lines.append("- 无告警")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


__all__ = ["ReportSummary", "build_summary", "write_report"]
