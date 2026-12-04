from __future__ import annotations

import argparse
import calendar
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ledger.categorize.rules import apply_rules_to_store, load_rules
from ledger.config import ensure_config, resolve_config
from ledger.importer import import_file
from ledger.matching.duplicates import apply_match_groups, find_duplicate_groups
from ledger.matching.refunds import match_refunds, suppress_refund_copies
from ledger.matching.review import list_review_items
from ledger.matching.transfers import find_transfer_groups
from ledger.report import build_summary
from ledger.refund_ledger import RefundLedger
from ledger.refund_adjustment import (
    create_status_refund_adjustments,
    sync_refund_categories,
)
from ledger.store import Store


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--wechat", type=Path, required=True)
    parser.add_argument("--alipay", type=Path, required=True)
    parser.add_argument("--cmb", type=Path, required=True)
    parser.add_argument("--month", required=True)
    parser.add_argument("--data-dir", type=Path, required=True)
    args = parser.parse_args()

    config = resolve_config(args.data_dir)
    ensure_config(config)
    store = Store(config.db_path)
    store.migrate()
    try:
        failures = 0
        for path in (args.wechat, args.alipay, args.cmb):
            outcome = import_file(store, path)
            print(
                f"{path.name}: {outcome.status} parsed={outcome.parsed_count} "
                f"new={outcome.new_transactions}"
            )
            for warning in outcome.warnings:
                print(f"  warning: {warning}")
            failures += int(outcome.status == "failed")

        apply_match_groups(store, find_transfer_groups(store.list_transactions()))
        store.commit()
        apply_match_groups(store, find_duplicate_groups(store.list_transactions()))
        store.commit()
        suppress_refund_copies(store)
        apply_match_groups(
            store,
            match_refunds(store.list_transactions(), RefundLedger(store)),
        )
        store.commit()
        apply_rules_to_store(store, load_rules())
        sync_refund_categories(store)
        create_status_refund_adjustments(store)
        store.commit()

        start = date.fromisoformat(f"{args.month}-01")
        last = calendar.monthrange(start.year, start.month)[1]
        end = date(start.year, start.month, last)
        reviews = list_review_items(store, args.month)
        summary = build_summary(
            store.list_transactions(),
            start,
            end,
            review_count=len(reviews),
        )
        print(
            f"{args.month}: income={summary.total_income_cents / 100:.2f} "
            f"expense={summary.total_expense_cents / 100:.2f} "
            f"reviews={summary.review_count}"
        )
        return 1 if failures else 0
    finally:
        store.close()


if __name__ == "__main__":
    raise SystemExit(main())
