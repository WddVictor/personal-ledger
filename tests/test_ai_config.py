from pathlib import Path

import ledger.categorize.ai as ai_module
from ledger.categorize.ai import load_ai_config


def _config(tmp_path: Path, api_key: str = "config-key") -> Path:
    path = tmp_path / "config.toml"
    path.write_text(
        "\n".join(
            [
                "[ai]",
                "enabled = true",
                'base_url = "https://example.test/v1"',
                'model = "model-x"',
                f'api_key = "{api_key}"',
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    return path


def test_ai_env_key_has_highest_precedence(monkeypatch, tmp_path):
    monkeypatch.setattr(ai_module, "keychain_get", lambda: "keychain-key")
    config = load_ai_config(
        _config(tmp_path),
        env={"LEDGER_AI_API_KEY": "env-key"},
    )

    assert config.api_key == "env-key"
    assert config.enabled is True


def test_ai_keychain_key_beats_plain_config(monkeypatch, tmp_path):
    monkeypatch.setattr(ai_module, "keychain_get", lambda: "keychain-key")
    config = load_ai_config(_config(tmp_path), env={})

    assert config.api_key == "keychain-key"
    assert config.enabled is True


def test_ai_config_key_is_fallback(monkeypatch, tmp_path):
    monkeypatch.setattr(ai_module, "keychain_get", lambda: "")
    config = load_ai_config(_config(tmp_path), env={})

    assert config.api_key == "config-key"
    assert config.enabled is True


def test_ai_without_key_is_disabled(monkeypatch, tmp_path):
    monkeypatch.setattr(ai_module, "keychain_get", lambda: "")
    config = load_ai_config(_config(tmp_path, api_key=""), env={})

    assert config.api_key == ""
    assert config.enabled is False
