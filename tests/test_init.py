import sqlite3

from ledger.cli import main
from ledger.config import resolve_config


def test_init_creates_schema_and_config(tmp_path):
    cfg = resolve_config(tmp_path)
    assert main(["init", "--data-dir", str(tmp_path)]) == 0
    assert cfg.db_path.exists()
    assert cfg.config_path.exists()
    with sqlite3.connect(cfg.db_path) as conn:
        tables = {
            row[0]
            for row in conn.execute("select name from sqlite_master where type='table'")
        }
    assert {
        "accounts",
        "imports",
        "raw_records",
        "transactions",
        "match_groups",
        "match_group_members",
        "review_items",
        "decisions",
        "categories",
        "rules",
        "ai_suggestions",
        "settings",
    } <= tables
