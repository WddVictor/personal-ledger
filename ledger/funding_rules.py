from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from .store import Store


KIND_LABELS = {
    "wechat_wallet": "零钱",
    "alipay_balance": "余额",
    "bank_card": "储蓄卡",
    "credit_card": "信用卡",
    "investment": "理财",
}


def _label(row) -> str:
    if row["name"]:
        return row["name"]
    kind = KIND_LABELS.get(row["kind"], row["kind"])
    tail = f"尾号 {row['tail']}" if row["tail"] else ""
    parts = [part for part in (row["institution"], kind + tail) if part]
    return " · ".join(parts) or kind


def _account(row) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "kind": row["kind"],
        "kind_label": KIND_LABELS.get(row["kind"], row["kind"]),
        "institution": row["institution"],
        "tail": row["tail"],
        "name": row["name"],
        "label": _label(row),
    }


def _key(row) -> tuple[str, str, str]:
    return (row["kind"], row["institution"], row["tail"])


def _key_dict(key: tuple[str, str, str]) -> dict[str, str]:
    return {"kind": key[0], "institution": key[1], "tail": key[2]}


def list_funding_accounts(store: Store) -> list[dict[str, Any]]:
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
    accounts = []
    for row in rows:
        item = _account(row)
        item["transaction_count"] = int(row["transaction_count"])
        item["total_cents"] = int(row["total_cents"])
        item["key"] = _key_dict(_key(row))
        accounts.append(item)
    return accounts


def _accounts_for_key(store: Store, key: tuple[str, str, str]) -> list:
    return store.conn.execute(
        """
        SELECT id, kind, institution, tail, name
        FROM accounts
        WHERE kind = ? AND institution = ? AND tail = ?
        ORDER BY id
        """,
        key,
    ).fetchall()


def preview_merge(
    store: Store,
    source_account_ids: list[int],
    canonical_account_id: int,
) -> dict[str, Any]:
    source_ids = sorted({int(value) for value in source_account_ids})
    if not source_ids:
        raise ValueError("至少选择一个要归并的账户")
    placeholders = ",".join("?" for _ in source_ids)
    rows = store.conn.execute(
        f"SELECT id, kind, institution, tail, name FROM accounts WHERE id IN ({placeholders})",
        tuple(source_ids),
    ).fetchall()
    if len(rows) != len(source_ids):
        raise ValueError("有账户不存在，请刷新后重试")
    canonical = store.conn.execute(
        "SELECT id, kind, institution, tail, name FROM accounts WHERE id = ?",
        (int(canonical_account_id),),
    ).fetchone()
    if canonical is None:
        raise ValueError("主账户不存在")

    keys = []
    seen = set()
    for row in rows:
        key = _key(row)
        if not key[2]:
            raise ValueError("只有带卡尾号的账户才能归并")
        if key not in seen:
            seen.add(key)
            keys.append(key)

    if _key(canonical) not in seen:
        raise ValueError("主账户必须是要归并的账户之一")

    matched_rows = []
    matched_ids = set()
    for key in keys:
        for row in _accounts_for_key(store, key):
            if int(row["id"]) not in matched_ids:
                matched_ids.add(int(row["id"]))
                matched_rows.append(row)

    moved_rows = [row for row in matched_rows if int(row["id"]) != int(canonical["id"])]
    moved_ids = [int(row["id"]) for row in moved_rows]
    transaction_count = 0
    moved_cents = 0
    if moved_ids:
        ph = ",".join("?" for _ in moved_ids)
        stats = store.conn.execute(
            f"""
            SELECT COUNT(*) AS n, COALESCE(SUM(effective_amount_cents), 0) AS total
            FROM transactions
            WHERE funding_account_id IN ({ph})
            """,
            tuple(moved_ids),
        ).fetchone()
        transaction_count = int(stats["n"])
        moved_cents = int(stats["total"])

    return {
        "source_keys": [_key_dict(key) for key in keys],
        "canonical": _account(canonical),
        "matched_accounts": [
            {
                **_account(row),
                "transaction_count": int(
                    store.conn.execute(
                        "SELECT COUNT(*) AS n FROM transactions WHERE funding_account_id = ?",
                        (row["id"],),
                    ).fetchone()["n"]
                ),
            }
            for row in matched_rows
        ],
        "moved_accounts": [_account(row) for row in moved_rows],
        "moved_transaction_count": transaction_count,
        "moved_total_cents": moved_cents,
    }


def create_merge_rule(
    store: Store,
    name: str,
    source_account_ids: list[int],
    canonical_account_id: int,
) -> tuple[int, dict[str, Any]]:
    preview = preview_merge(store, source_account_ids, canonical_account_id)
    label = name.strip() or f"归并到 {preview['canonical']['label']}"
    cursor = store.conn.execute(
        """
        INSERT INTO funding_account_rules(
            name, source_keys_json, canonical_account_id, enabled, created_at
        ) VALUES (?, ?, ?, 1, ?)
        """,
        (
            label,
            json.dumps(preview["source_keys"], ensure_ascii=False),
            int(canonical_account_id),
            datetime.now().isoformat(timespec="seconds"),
        ),
    )
    rule_id = int(cursor.lastrowid)
    apply_funding_account_rules(store)
    return rule_id, preview


def apply_funding_account_rules(store: Store) -> int:
    rules = store.conn.execute(
        "SELECT * FROM funding_account_rules WHERE enabled = 1 ORDER BY id"
    ).fetchall()
    now = datetime.now().isoformat(timespec="seconds")
    moved = 0
    for rule in rules:
        canonical_id = int(rule["canonical_account_id"])
        canonical = store.conn.execute(
            "SELECT id FROM accounts WHERE id = ?", (canonical_id,)
        ).fetchone()
        if canonical is None:
            continue
        for key_dict in json.loads(rule["source_keys_json"]):
            key = (key_dict["kind"], key_dict["institution"], key_dict["tail"])
            if not key[2]:
                continue
            for source in _accounts_for_key(store, key):
                source_id = int(source["id"])
                if source_id == canonical_id:
                    continue
                store.conn.execute(
                    """
                    INSERT INTO funding_account_moves(
                        transaction_id, from_account_id, to_account_id, rule_id, created_at
                    )
                    SELECT id, funding_account_id, ?, ?, ?
                    FROM transactions
                    WHERE funding_account_id = ?
                    """,
                    (canonical_id, int(rule["id"]), now, source_id),
                )
                cursor = store.conn.execute(
                    """
                    UPDATE transactions
                    SET funding_account_id = ?
                    WHERE funding_account_id = ?
                    """,
                    (canonical_id, source_id),
                )
                moved += cursor.rowcount
    store.commit()
    return moved


def list_funding_rules(store: Store) -> list[dict[str, Any]]:
    rows = store.conn.execute(
        """
        SELECT r.*, a.kind, a.institution, a.tail, a.name AS canonical_name
        FROM funding_account_rules r
        JOIN accounts a ON a.id = r.canonical_account_id
        ORDER BY r.id DESC
        """
    ).fetchall()
    result = []
    for row in rows:
        keys = json.loads(row["source_keys_json"])
        canonical = {
            "kind": row["kind"],
            "institution": row["institution"],
            "tail": row["tail"],
            "name": row["canonical_name"],
        }
        result.append(
            {
                "id": int(row["id"]),
                "name": row["name"],
                "enabled": bool(row["enabled"]),
                "canonical_account_id": int(row["canonical_account_id"]),
                "canonical_label": _label(canonical),
                "source_keys": keys,
                "source_key_count": len(keys),
                "created_at": row["created_at"],
            }
        )
    return result


def delete_funding_rule(store: Store, rule_id: int) -> bool:
    cursor = store.conn.execute(
        "DELETE FROM funding_account_rules WHERE id = ?",
        (int(rule_id),),
    )
    store.commit()
    return cursor.rowcount > 0


__all__ = [
    "apply_funding_account_rules",
    "create_merge_rule",
    "delete_funding_rule",
    "list_funding_accounts",
    "list_funding_rules",
    "preview_merge",
]
