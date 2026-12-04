from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class AppConfig:
    home: Path
    db_path: Path
    config_path: Path
    reports_dir: Path


def resolve_config(data_dir: Path | None = None) -> AppConfig:
    home = (
        Path(data_dir)
        if data_dir is not None
        else Path(os.environ.get("LEDGER_HOME", "~/.personal-ledger")).expanduser()
    )
    home = home.expanduser().resolve()
    return AppConfig(
        home=home,
        db_path=home / "ledger.db",
        config_path=home / "config.toml",
        reports_dir=home / "reports",
    )


def ensure_config(config: AppConfig) -> None:
    config.home.mkdir(parents=True, exist_ok=True)
    config.reports_dir.mkdir(parents=True, exist_ok=True)
    if not config.config_path.exists():
        config.config_path.write_text(
            "[ai]\n"
            "enabled = false\n"
            'base_url = "https://api.openai.com/v1"\n'
            'model = ""\n',
            encoding="utf-8",
        )
    config.config_path.chmod(0o600)
