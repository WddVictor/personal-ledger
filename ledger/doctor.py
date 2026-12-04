from __future__ import annotations

import os
from pathlib import Path

from .store import Store


def run_doctor(store: Store) -> list[str]:
    problems: list[str] = []

    version = store.conn.execute(
        "SELECT MAX(version) AS version FROM schema_migrations"
    ).fetchone()["version"]
    if version is None:
        problems.append("schema version is missing")
    elif int(version) < 1:
        problems.append(f"schema version is too old: {version}")

    imports = store.conn.execute("SELECT COUNT(*) AS n FROM imports").fetchone()["n"]
    if int(imports) == 0:
        problems.append("no imports found")

    orphans = store.conn.execute(
        """
        SELECT COUNT(*) AS n
        FROM transactions t
        LEFT JOIN raw_records r ON r.id = t.raw_record_id
        WHERE r.id IS NULL
        """
    ).fetchone()["n"]
    if int(orphans):
        problems.append(f"{orphans} transactions have no raw record")

    duplicates = store.conn.execute(
        """
        SELECT file_sha256, COUNT(*) AS n
        FROM imports
        GROUP BY file_sha256
        HAVING n > 1
        """
    ).fetchall()
    if duplicates:
        problems.append(f"{len(duplicates)} duplicate import hashes")

    config_path = Path(store.db_path).parent / "config.toml"
    if config_path.exists():
        mode = os.stat(config_path).st_mode & 0o777
        if mode & 0o077:
            problems.append(f"config permissions are too open: {oct(mode)}")

    return problems


__all__ = ["run_doctor"]
