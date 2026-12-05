from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

from .models import (
    AccountKind,
    AccountRef,
    Direction,
    Platform,
    ReviewItem,
    StatsBucket,
    TransactionRecord,
)


DEFAULT_CATEGORIES = [
    ("餐饮", "expense"),
    ("交通", "expense"),
    ("购物", "expense"),
    ("日用", "expense"),
    ("住房", "expense"),
    ("水电燃气", "expense"),
    ("通讯", "expense"),
    ("医疗", "expense"),
    ("娱乐", "expense"),
    ("教育", "expense"),
    ("人情", "expense"),
    ("旅行", "expense"),
    ("保险", "expense"),
    ("生活服务", "expense"),
    ("手续费", "expense"),
    ("其他", "expense"),
    ("工资", "income"),
    ("公积金", "income"),
    ("退款", "income"),
    ("其他收入", "income"),
]


SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    institution TEXT NOT NULL DEFAULT '',
    tail TEXT NOT NULL DEFAULT '',
    name TEXT NOT NULL DEFAULT '',
    UNIQUE (kind, institution, tail, name)
);

CREATE TABLE IF NOT EXISTS imports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    file_name TEXT NOT NULL,
    file_sha256 TEXT NOT NULL UNIQUE,
    parser_key TEXT NOT NULL,
    parser_version TEXT NOT NULL DEFAULT '',
    imported_at TEXT NOT NULL,
    period_start TEXT,
    period_end TEXT,
    declared_count INTEGER,
    parsed_count INTEGER NOT NULL,
    status TEXT NOT NULL,
    warnings_json TEXT NOT NULL DEFAULT '[]'
);

CREATE TABLE IF NOT EXISTS raw_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    import_id INTEGER NOT NULL REFERENCES imports(id) ON DELETE CASCADE,
    row_index INTEGER NOT NULL,
    payload_json TEXT NOT NULL,
    fingerprint TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS transactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    raw_record_id INTEGER NOT NULL REFERENCES raw_records(id) ON DELETE CASCADE,
    import_id INTEGER REFERENCES imports(id),
    platform TEXT NOT NULL,
    occurred_at TEXT NOT NULL,
    time_precision TEXT NOT NULL DEFAULT 'second',
    amount_cents INTEGER NOT NULL,
    direction TEXT NOT NULL,
    source_status TEXT NOT NULL DEFAULT '',
    is_successful INTEGER NOT NULL DEFAULT 1,
    channel_account_id INTEGER REFERENCES accounts(id),
    funding_account_id INTEGER REFERENCES accounts(id),
    counterparty TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    external_id TEXT NOT NULL DEFAULT '',
    merchant_order_id TEXT NOT NULL DEFAULT '',
    pay_method_raw TEXT NOT NULL DEFAULT '',
    balance_after_cents INTEGER,
    is_refund INTEGER NOT NULL DEFAULT 0,
    is_self_transfer INTEGER NOT NULL DEFAULT 0,
    stats_bucket TEXT NOT NULL DEFAULT 'exclude',
    effective_amount_cents INTEGER NOT NULL DEFAULT 0,
    match_status TEXT NOT NULL DEFAULT 'normal',
    match_group_id INTEGER,
    category_id TEXT,
    category_source TEXT NOT NULL DEFAULT 'uncategorized',
    source_file TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS match_groups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    score INTEGER NOT NULL DEFAULT 0,
    confidence REAL NOT NULL DEFAULT 0,
    evidence_json TEXT NOT NULL DEFAULT '{}',
    created_by TEXT NOT NULL DEFAULT 'auto',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS match_group_members (
    group_id INTEGER NOT NULL REFERENCES match_groups(id) ON DELETE CASCADE,
    transaction_id INTEGER NOT NULL REFERENCES transactions(id) ON DELETE CASCADE,
    role TEXT NOT NULL DEFAULT 'member',
    PRIMARY KEY (group_id, transaction_id)
);

CREATE TABLE IF NOT EXISTS refund_links (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    original_transaction_id INTEGER NOT NULL REFERENCES transactions(id) ON DELETE CASCADE,
    refund_transaction_id INTEGER NOT NULL UNIQUE REFERENCES transactions(id) ON DELETE CASCADE,
    amount_cents INTEGER NOT NULL,
    group_id INTEGER REFERENCES match_groups(id),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS review_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    type TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',
    subject_ids_json TEXT NOT NULL DEFAULT '[]',
    suggestion TEXT NOT NULL DEFAULT '',
    confidence REAL NOT NULL DEFAULT 0,
    evidence_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    subject_type TEXT NOT NULL,
    subject_id INTEGER NOT NULL,
    action TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS funding_account_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    source_keys_json TEXT NOT NULL,
    canonical_account_id INTEGER NOT NULL REFERENCES accounts(id),
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS funding_account_moves (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    transaction_id INTEGER NOT NULL REFERENCES transactions(id) ON DELETE CASCADE,
    from_account_id INTEGER NOT NULL,
    to_account_id INTEGER NOT NULL,
    rule_id INTEGER REFERENCES funding_account_rules(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS categories (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'expense'
);

CREATE TABLE IF NOT EXISTS rules (
    id TEXT PRIMARY KEY,
    priority INTEGER NOT NULL,
    field TEXT NOT NULL,
    pattern TEXT NOT NULL,
    category_id TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS ai_suggestions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    transaction_id INTEGER NOT NULL REFERENCES transactions(id) ON DELETE CASCADE,
    merchant_key TEXT NOT NULL,
    category_id TEXT NOT NULL,
    confidence REAL NOT NULL,
    model TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_transactions_occurred
    ON transactions (funding_account_id, occurred_at);
CREATE INDEX IF NOT EXISTS idx_transactions_amount
    ON transactions (amount_cents, direction, occurred_at);
CREATE INDEX IF NOT EXISTS idx_raw_records_import
    ON raw_records (import_id, row_index);
CREATE INDEX IF NOT EXISTS idx_refund_links_original
    ON refund_links (original_transaction_id);
CREATE INDEX IF NOT EXISTS idx_funding_account_moves_txn
    ON funding_account_moves (transaction_id);
"""


class Store:
    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.db_path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")

    def migrate(self) -> None:
        self.conn.executescript(SCHEMA)
        self.conn.execute(
            "INSERT OR IGNORE INTO schema_migrations(version, applied_at) "
            "VALUES (1, datetime('now'))"
        )
        columns = {
            row[1]
            for row in self.conn.execute("PRAGMA table_info(transactions)")
        }
        if "is_self_transfer" not in columns:
            self.conn.execute(
                "ALTER TABLE transactions ADD COLUMN is_self_transfer INTEGER NOT NULL DEFAULT 0"
            )
        self.conn.execute(
            "INSERT OR IGNORE INTO schema_migrations(version, applied_at) "
            "VALUES (2, datetime('now'))"
        )
        self.conn.execute(
            "INSERT OR IGNORE INTO schema_migrations(version, applied_at) "
            "VALUES (3, datetime('now'))"
        )
        self.conn.execute(
            "INSERT OR IGNORE INTO schema_migrations(version, applied_at) "
            "VALUES (4, datetime('now'))"
        )
        self.conn.executemany(
            "INSERT OR IGNORE INTO categories(id, name, kind) VALUES (?, ?, ?)",
            [(name, name, kind) for name, kind in DEFAULT_CATEGORIES],
        )
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def commit(self) -> None:
        self.conn.commit()

    def rollback(self) -> None:
        self.conn.rollback()

    def count_transactions(self) -> int:
        row = self.conn.execute("SELECT COUNT(*) AS n FROM transactions").fetchone()
        return int(row["n"])

    def get_transaction(self, transaction_id: int) -> TransactionRecord | None:
        row = self.conn.execute(
            """
            SELECT t.*, a.kind AS funding_kind, a.tail AS funding_tail
            FROM transactions t
            LEFT JOIN accounts a ON a.id = t.funding_account_id
            WHERE t.id = ?
            """,
            (transaction_id,),
        ).fetchone()
        if row is None:
            return None
        return self._row_to_transaction(row)

    def list_transactions(self) -> list[TransactionRecord]:
        rows = self.conn.execute(
            """
            SELECT t.*, a.kind AS funding_kind, a.tail AS funding_tail
            FROM transactions t
            LEFT JOIN accounts a ON a.id = t.funding_account_id
            ORDER BY t.occurred_at, t.id
            """
        ).fetchall()
        return [self._row_to_transaction(row) for row in rows]

    def get_or_create_account(self, ref: AccountRef | None) -> int | None:
        if ref is None:
            return None
        self.conn.execute(
            "INSERT OR IGNORE INTO accounts(kind, institution, tail, name) VALUES (?, ?, ?, ?)",
            (ref.kind.value, ref.institution, ref.tail, ref.name),
        )
        row = self.conn.execute(
            "SELECT id FROM accounts WHERE kind = ? AND institution = ? AND tail = ? AND name = ?",
            (ref.kind.value, ref.institution, ref.tail, ref.name),
        ).fetchone()
        return int(row["id"])

    def get_review_item(self, review_id: int) -> ReviewItem | None:
        row = self.conn.execute("SELECT * FROM review_items WHERE id = ?", (review_id,)).fetchone()
        if row is None:
            return None
        return ReviewItem(
            id=int(row["id"]),
            type=row["type"],
            status=row["status"],
            subject_ids=json.loads(row["subject_ids_json"]),
            suggestion=row["suggestion"],
            confidence=float(row["confidence"]),
            evidence=json.loads(row["evidence_json"]),
        )

    def _row_to_transaction(self, row: sqlite3.Row) -> TransactionRecord:
        included = bool(row["is_successful"]) and row["stats_bucket"] in {
            StatsBucket.EXPENSE.value,
            StatsBucket.INCOME.value,
        }
        return TransactionRecord(
            id=int(row["id"]),
            raw_record_id=row["raw_record_id"],
            platform=Platform(row["platform"]),
            occurred_at=row["occurred_at"],
            amount_cents=int(row["amount_cents"]),
            direction=Direction(row["direction"]),
            stats_bucket=row["stats_bucket"],
            effective_amount_cents=int(row["effective_amount_cents"]),
            included_in_stats=included,
            match_status=row["match_status"],
            source_status=row["source_status"],
            counterparty=row["counterparty"],
            description=row["description"],
            funding_account_kind=row["funding_kind"] or "",
            funding_account_tail=row["funding_tail"] or "",
            funding_account_id=row["funding_account_id"],
            channel_account_id=row["channel_account_id"],
            category_id=row["category_id"],
            category_source=row["category_source"],
            is_successful=bool(row["is_successful"]),
            is_refund=bool(row["is_refund"]),
            is_self_transfer=bool(row["is_self_transfer"]),
            external_id=row["external_id"],
            balance_after_cents=row["balance_after_cents"],
            match_group_id=row["match_group_id"],
            source_file=row["source_file"],
        )

    def insert_import(
        self,
        *,
        file_name: str,
        file_sha256: str,
        parser_key: str,
        parser_version: str,
        imported_at: str,
        period_start: str | None,
        period_end: str | None,
        declared_count: int | None,
        parsed_count: int,
        status: str,
        warnings: list[str],
    ) -> int:
        cursor = self.conn.execute(
            """
            INSERT INTO imports(
                file_name, file_sha256, parser_key, parser_version, imported_at,
                period_start, period_end, declared_count, parsed_count, status, warnings_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                file_name,
                file_sha256,
                parser_key,
                parser_version,
                imported_at,
                period_start,
                period_end,
                declared_count,
                parsed_count,
                status,
                json.dumps(warnings, ensure_ascii=False),
            ),
        )
        return int(cursor.lastrowid)

    def find_import_by_hash(self, file_sha256: str) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM imports WHERE file_sha256 = ? AND status = 'imported'",
            (file_sha256,),
        ).fetchone()

    def find_raw_by_fingerprint(self, fingerprint: str) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM raw_records WHERE fingerprint = ? LIMIT 1",
            (fingerprint,),
        ).fetchone()

    def count_raw_by_fingerprint(
        self,
        fingerprint: str,
        exclude_import_id: int | None = None,
    ) -> int:
        if exclude_import_id is None:
            row = self.conn.execute(
                "SELECT COUNT(*) AS n FROM raw_records WHERE fingerprint = ?",
                (fingerprint,),
            ).fetchone()
        else:
            row = self.conn.execute(
                "SELECT COUNT(*) AS n FROM raw_records "
                "WHERE fingerprint = ? AND import_id != ?",
                (fingerprint, exclude_import_id),
            ).fetchone()
        return int(row["n"])

    def insert_raw_record(
        self,
        import_id: int,
        row_index: int,
        payload_json: str,
        fingerprint: str,
    ) -> int:
        cursor = self.conn.execute(
            "INSERT INTO raw_records(import_id, row_index, payload_json, fingerprint) "
            "VALUES (?, ?, ?, ?)",
            (import_id, row_index, payload_json, fingerprint),
        )
        return int(cursor.lastrowid)

    def insert_transaction(
        self,
        *,
        raw_record_id: int,
        import_id: int,
        platform: str,
        occurred_at: str,
        time_precision: str,
        amount_cents: int,
        direction: str,
        source_status: str,
        is_successful: bool,
        channel_account_id: int | None,
        funding_account_id: int | None,
        counterparty: str,
        description: str,
        external_id: str,
        merchant_order_id: str,
        pay_method_raw: str,
        balance_after_cents: int | None,
        is_refund: bool,
        is_self_transfer: bool,
        stats_bucket: str,
        effective_amount_cents: int,
        match_status: str,
        source_file: str,
    ) -> int:
        cursor = self.conn.execute(
            """
            INSERT INTO transactions(
                raw_record_id, import_id, platform, occurred_at, time_precision,
                amount_cents, direction, source_status, is_successful,
                channel_account_id, funding_account_id, counterparty, description,
                external_id, merchant_order_id, pay_method_raw, balance_after_cents,
                is_refund, is_self_transfer, stats_bucket, effective_amount_cents,
                match_status, source_file
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                raw_record_id,
                import_id,
                platform,
                occurred_at,
                time_precision,
                amount_cents,
                direction,
                source_status,
                int(is_successful),
                channel_account_id,
                funding_account_id,
                counterparty,
                description,
                external_id,
                merchant_order_id,
                pay_method_raw,
                balance_after_cents,
                int(is_refund),
                int(is_self_transfer),
                stats_bucket,
                effective_amount_cents,
                match_status,
                source_file,
            ),
        )
        return int(cursor.lastrowid)

    def update_transaction(self, transaction_id: int, **fields: Any) -> None:
        allowed = {
            "stats_bucket",
            "effective_amount_cents",
            "match_status",
            "match_group_id",
            "category_id",
            "category_source",
            "funding_account_id",
            "channel_account_id",
        }
        updates = {key: value for key, value in fields.items() if key in allowed}
        if not updates:
            return
        assignments = ", ".join(f"{key} = ?" for key in updates)
        self.conn.execute(
            f"UPDATE transactions SET {assignments} WHERE id = ?",
            (*updates.values(), transaction_id),
        )

    def insert_match_group(
        self,
        kind: str,
        score: int,
        evidence: dict[str, Any],
        created_by: str = "auto",
    ) -> int:
        cursor = self.conn.execute(
            """
            INSERT INTO match_groups(kind, score, confidence, evidence_json, created_by, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                kind,
                score,
                min(1.0, max(0.0, score / 12)),
                json.dumps(evidence, ensure_ascii=False, default=str),
                created_by,
                datetime.now().isoformat(timespec="seconds"),
            ),
        )
        return int(cursor.lastrowid)

    def insert_match_member(self, group_id: int, transaction_id: int, role: str) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO match_group_members(group_id, transaction_id, role) "
            "VALUES (?, ?, ?)",
            (group_id, transaction_id, role),
        )
