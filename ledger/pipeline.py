from __future__ import annotations

from .categorize.rules import apply_rules_to_store, load_rules
from .funding_rules import apply_funding_account_rules
from .matching.duplicates import apply_match_groups, find_duplicate_groups
from .matching.refunds import match_refunds, suppress_refund_copies
from .matching.transfers import find_transfer_groups
from .refund_adjustment import create_status_refund_adjustments, sync_refund_categories
from .refund_ledger import RefundLedger
from .store import Store


def run_matching(store: Store) -> None:
    apply_funding_account_rules(store)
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


__all__ = ["run_matching"]
