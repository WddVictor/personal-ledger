from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

from ..models import TransactionRecord
from ..store import Store


@dataclass(frozen=True)
class CategoryRule:
    id: str
    priority: int
    field: str
    pattern: str
    category: str
    enabled: bool = True


def load_rules(path: Path | None = None) -> list[CategoryRule]:
    path = path or Path(__file__).resolve().parent.parent / "rules.toml"
    with Path(path).open("rb") as handle:
        data = tomllib.load(handle)
    rules = [
        CategoryRule(
            id=str(item["id"]),
            priority=int(item.get("priority", 0)),
            field=str(item.get("field", "any")),
            pattern=str(item["pattern"]),
            category=str(item["category"]),
            enabled=bool(item.get("enabled", True)),
        )
        for item in data.get("rules", [])
    ]
    return sorted(rules, key=lambda rule: rule.priority, reverse=True)


def _matches(txn: TransactionRecord, rule: CategoryRule) -> bool:
    if rule.field == "counterparty":
        text = txn.counterparty
    elif rule.field == "description":
        text = txn.description
    else:
        text = f"{txn.counterparty} {txn.description}"
    if rule.pattern.startswith("re:"):
        return re.search(rule.pattern[3:], text, flags=re.IGNORECASE) is not None
    return rule.pattern.lower() in text.lower()


def apply_rules(
    transactions: list[TransactionRecord],
    rules: list[CategoryRule],
) -> list[tuple[int, str, str]]:
    ordered = sorted(rules, key=lambda rule: rule.priority, reverse=True)
    result: list[tuple[int, str, str]] = []
    for txn in transactions:
        if txn.category_source in {"manual", "refund"}:
            continue
        for rule in ordered:
            if rule.enabled and _matches(txn, rule):
                result.append((txn.id, rule.category, rule.id))
                break
    return result


def set_manual_category(store: Store, transaction_id: int, category: str) -> None:
    store.update_transaction(
        transaction_id,
        category_id=category,
        category_source="manual",
    )
    store.commit()


def apply_rules_to_store(store: Store, rules: list[CategoryRule]) -> int:
    matches = apply_rules(store.list_transactions(), rules)
    for transaction_id, category, _rule_id in matches:
        store.update_transaction(
            transaction_id,
            category_id=category,
            category_source="rule",
        )
    store.commit()
    return len(matches)


__all__ = [
    "CategoryRule",
    "apply_rules",
    "apply_rules_to_store",
    "load_rules",
    "set_manual_category",
]
