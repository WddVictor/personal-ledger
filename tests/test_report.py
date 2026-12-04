import csv
from datetime import date

from ledger.export import export_transactions
from ledger.models import Direction
from ledger.report import build_summary
from tests.factories import make_txn


def test_report_totals_match_csv_effective_amounts(tmp_path):
    transactions = [
        make_txn(
            id=1,
            direction=Direction.INFLOW,
            amount_cents=100000,
            stats_bucket="income",
            effective_amount_cents=100000,
        ),
        make_txn(
            id=2,
            direction=Direction.OUTFLOW,
            amount_cents=10000,
            stats_bucket="expense",
            effective_amount_cents=10000,
        ),
        make_txn(
            id=3,
            direction=Direction.OUTFLOW,
            amount_cents=10000,
            stats_bucket="exclude",
            effective_amount_cents=0,
        ),
        make_txn(
            id=4,
            direction=Direction.OUTFLOW,
            amount_cents=50000,
            stats_bucket="transfer",
            effective_amount_cents=0,
        ),
        make_txn(
            id=5,
            direction=Direction.OUTFLOW,
            amount_cents=3000,
            stats_bucket="expense",
            effective_amount_cents=-3000,
        ),
    ]
    summary = build_summary(transactions, date(2026, 11, 1), date(2026, 11, 30))
    assert summary.total_income_cents == 100000
    assert summary.total_expense_cents == 7000

    export_transactions(transactions, tmp_path / "transactions.csv")
    rows = list(csv.DictReader((tmp_path / "transactions.csv").open(encoding="utf-8")))
    assert len(rows) == 5
    assert {r["included_in_stats"] for r in rows if r["id"] in {"3", "4"}} == {"false"}
    assert (
        sum(
            int(r["effective_amount_cents"])
            for r in rows
            if r["included_in_stats"] == "true"
        )
        == 107000
    )


def test_csv_marks_out_of_period_rows(tmp_path):
    transactions = [
        make_txn(id=1, amount_cents=1000, occurred_at="2026-11-15T12:00:00"),
        make_txn(id=2, amount_cents=2000, occurred_at="2026-12-01T12:00:00"),
    ]
    export_transactions(
        transactions,
        tmp_path / "transactions.csv",
        date(2026, 11, 1),
        date(2026, 11, 30),
    )
    rows = list(csv.DictReader((tmp_path / "transactions.csv").open(encoding="utf-8")))
    assert {r["id"]: r["in_period"] for r in rows} == {"1": "true", "2": "false"}
