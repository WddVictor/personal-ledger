from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tomllib
from dataclasses import dataclass, field
from datetime import datetime
from getpass import getuser
from pathlib import Path
from typing import Mapping

import httpx

from ..models import TransactionRecord
from ..report import ReportSummary
from ..store import Store
from ..matching.review import create_review_item


KEYCHAIN_SERVICE = "personal-ledger.ai"


@dataclass(frozen=True)
class AiConfig:
    enabled: bool
    base_url: str
    api_key: str
    model: str
    headers: dict[str, str] = field(default_factory=dict)


@dataclass
class AiSuggestion:
    transaction_id: int
    category: str
    confidence: float


def keychain_account() -> str:
    return getuser()


def keychain_get() -> str:
    if sys.platform != "darwin":
        return ""
    try:
        completed = subprocess.run(
            [
                "security",
                "find-generic-password",
                "-a",
                keychain_account(),
                "-s",
                KEYCHAIN_SERVICE,
                "-w",
            ],
            capture_output=True,
            text=True,
            timeout=3,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return completed.stdout.strip() if completed.returncode == 0 else ""


def keychain_set() -> int:
    """Prompt in the terminal and store the key; never pass it in argv."""
    if sys.platform != "darwin":
        return 1
    try:
        return subprocess.run(
            [
                "security",
                "add-generic-password",
                "-U",
                "-a",
                keychain_account(),
                "-s",
                KEYCHAIN_SERVICE,
                "-w",
            ],
            check=False,
        ).returncode
    except OSError:
        return 1


def keychain_clear() -> int:
    if sys.platform != "darwin":
        return 1
    try:
        completed = subprocess.run(
            [
                "security",
                "delete-generic-password",
                "-a",
                keychain_account(),
                "-s",
                KEYCHAIN_SERVICE,
            ],
            capture_output=True,
            check=False,
        )
    except OSError:
        return 1
    return completed.returncode


def load_ai_config(
    config_path: Path,
    env: Mapping[str, str] | None = None,
) -> AiConfig:
    env = os.environ if env is None else env
    data: dict = {}
    if Path(config_path).exists():
        with Path(config_path).open("rb") as handle:
            data = tomllib.load(handle)
    section = data.get("ai", {})
    api_key = (
        env.get("LEDGER_AI_API_KEY", "")
        or keychain_get()
        or str(section.get("api_key", ""))
    )
    base_url = str(section.get("base_url", "https://api.openai.com/v1"))
    model = str(section.get("model", ""))
    headers = section.get("headers", {})
    if not isinstance(headers, dict):
        headers = {}
    headers = {str(key): str(value) for key, value in headers.items()}
    enabled = bool(section.get("enabled", False)) and bool(api_key) and bool(model)
    return AiConfig(enabled, base_url, api_key, model, headers)


def _normalize(text: str) -> str:
    return " ".join((text or "").split()).lower()


def _merchant_key(txn: TransactionRecord) -> str:
    payload = f"{_normalize(txn.counterparty)}|{_normalize(txn.description)}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


_ACCOUNT_RE = re.compile(r"\d{4}\*+\d{2,4}")
_DATE_RE = re.compile(r"\b\d{4}[-/]\d{1,2}[-/]\d{1,2}(?:[ T]\d{1,2}:\d{2}:\d{2})?\b")
_LONG_ID_RE = re.compile(r"\d{6,}")
_SHORT_NUMBER_RE = re.compile(r"(?<!\d)\d{4}(?!\d)")
_EMAIL_RE = re.compile(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}")
_LABELED_ID_RE = re.compile(
    r"(?:交易订单号|订单号|交易号|订单|单号|账号|卡号|id|ID)"
    r"\s*[:：#]?\s*[^\s,，。;；]{1,}"
)
_ALPHANUM_ID_RE = re.compile(
    r"(?<![A-Za-z0-9_-])(?=[A-Za-z0-9_-]*[A-Za-z])(?=[A-Za-z0-9_-]*\d)"
    r"[A-Za-z0-9_-]{6,}(?![A-Za-z0-9_-])"
)


def _sanitize(text: str) -> str:
    text = _ACCOUNT_RE.sub("[account]", text or "")
    text = _DATE_RE.sub("[date]", text)
    text = _EMAIL_RE.sub("[email]", text)
    text = _LABELED_ID_RE.sub("[id]", text)
    text = _LONG_ID_RE.sub("[id]", text)
    text = _SHORT_NUMBER_RE.sub("[number]", text)
    text = _ALPHANUM_ID_RE.sub("[id]", text)
    return " ".join(text.split())[:160]


def build_ai_payload(rows: list[TransactionRecord]) -> dict:
    return {
        "items": [
            {
                "merchant": _sanitize(_normalize(row.counterparty))[:120],
                "description": _sanitize(_normalize(row.description)),
                "direction": row.direction.value,
                "amount_yuan": int(round(row.amount_cents / 100)),
            }
            for row in rows
        ]
    }


def _post(config: AiConfig, payload: dict, transport=None) -> dict:
    url = f"{config.base_url.rstrip('/')}/chat/completions"
    body = {
        "model": config.model,
        "temperature": 0,
        "messages": [
            {
                "role": "system",
                "content": (
                    "You categorize personal ledger transactions. "
                    "Return only JSON: {\"categories\":[{\"index\":0,"
                    "\"category\":\"餐饮\",\"confidence\":0.9}]}."
                ),
            },
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
        ],
    }
    with httpx.Client(transport=transport, timeout=30.0) as client:
        response = client.post(
            url,
            headers={
                "Authorization": f"Bearer {config.api_key}",
                **config.headers,
            },
            json=body,
        )
        response.raise_for_status()
        return response.json()


def list_models(
    config: AiConfig,
    transport=None,
) -> list[dict[str, str]]:
    if not config.base_url or not config.api_key:
        return []
    with httpx.Client(transport=transport, timeout=15.0) as client:
        response = client.get(
            f"{config.base_url.rstrip('/')}/models",
            headers={
                "Authorization": f"Bearer {config.api_key}",
                **config.headers,
            },
        )
        response.raise_for_status()
        data = response.json()
    items = data.get("data", []) if isinstance(data, dict) else []
    models: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        model_id = str(item.get("id") or item.get("slug") or "").strip()
        if not model_id or model_id in seen:
            continue
        seen.add(model_id)
        name = str(item.get("display_name") or item.get("name") or model_id)
        models.append({"id": model_id, "name": name})
    return models


def set_ai_model(config_path: Path, model: str) -> None:
    path = Path(config_path)
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    lines = text.splitlines()
    section_index = None
    section_end = len(lines)
    for index, line in enumerate(lines):
        stripped = line.strip()
        if not (stripped.startswith("[") and stripped.endswith("]")):
            continue
        if stripped == "[ai]":
            section_index = index
        elif section_index is not None:
            section_end = index
            break

    model_line = f"model = {json.dumps(model, ensure_ascii=False)}"
    if section_index is None:
        if lines and lines[-1].strip():
            lines.append("")
        lines.extend(["[ai]", model_line])
    else:
        replaced = False
        for index in range(section_index + 1, section_end):
            if re.match(r"\s*model\s*=", lines[index]):
                lines[index] = model_line
                replaced = True
                break
        if not replaced:
            lines.insert(section_index + 1, model_line)

    path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    path.chmod(0o600)


def categorize_unknown(
    store: Store,
    config: AiConfig,
    transport: httpx.BaseTransport | None = None,
    month: str | None = None,
) -> list[AiSuggestion]:
    if not config.enabled or not config.api_key or not config.model:
        return []
    unknown = [
        txn
        for txn in store.list_transactions()
        if txn.category_source == "uncategorized"
        and txn.included_in_stats
        and txn.stats_bucket == "expense"
        and (month is None or txn.occurred_at.startswith(month))
    ]
    if not unknown:
        return []
    allowed = {
        row["id"]
        for row in store.conn.execute("SELECT id FROM categories")
    }
    cached: list[AiSuggestion] = []
    to_send: list[TransactionRecord] = []
    for transaction in unknown:
        key = _merchant_key(transaction)
        row = store.conn.execute(
            "SELECT * FROM ai_suggestions WHERE merchant_key = ? ORDER BY id DESC LIMIT 1",
            (key,),
        ).fetchone()
        if row is None:
            to_send.append(transaction)
            continue
        category = row["category_id"]
        confidence = float(row["confidence"])
        if category in allowed and confidence >= 0.8:
            store.update_transaction(
                transaction.id,
                category_id=category,
                category_source="ai",
            )
            cached.append(AiSuggestion(transaction.id, category, confidence))
        else:
            create_review_item(
                store,
                type="category",
                subject_ids=[transaction.id],
                suggestion=category,
                confidence=confidence,
                evidence={"merchant": transaction.counterparty, "cached": True},
            )
    if not to_send:
        store.commit()
        return cached
    unknown = to_send[:30]
    payload = build_ai_payload(unknown)
    response = _post(config, payload, transport)
    content = response["choices"][0]["message"]["content"]
    parsed = json.loads(content)
    suggestions: list[AiSuggestion] = []
    for item in parsed.get("categories", []):
        try:
            index = int(item["index"])
            if index < 0 or index >= len(unknown):
                continue
            transaction = unknown[index]
            category = str(item["category"])
            confidence = float(item.get("confidence", 0))
            if category not in allowed or not 0 <= confidence <= 1:
                continue
        except (KeyError, IndexError, TypeError, ValueError):
            continue
        store.conn.execute(
            """
            INSERT INTO ai_suggestions(
                transaction_id, merchant_key, category_id, confidence, model, created_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                transaction.id,
                _merchant_key(transaction),
                category,
                confidence,
                config.model,
                datetime.now().isoformat(timespec="seconds"),
            ),
        )
        if confidence >= 0.8:
            store.update_transaction(
                transaction.id,
                category_id=category,
                category_source="ai",
            )
        else:
            create_review_item(
                store,
                type="category",
                subject_ids=[transaction.id],
                suggestion=category,
                confidence=confidence,
                evidence={"merchant": transaction.counterparty},
            )
        suggestions.append(AiSuggestion(transaction.id, category, confidence))
    store.commit()
    return cached + suggestions


def generate_narrative(
    summary: ReportSummary,
    config: AiConfig,
    transport: httpx.BaseTransport | None = None,
) -> str | None:
    if not config.enabled or not config.api_key or not config.model:
        return None
    payload = {
        "period": f"{summary.period_start}..{summary.period_end}",
        "income_yuan": round(summary.total_income_cents / 100, 2),
        "expense_yuan": round(summary.total_expense_cents / 100, 2),
        "expense_categories": summary.categories,
        "transaction_count": summary.transaction_count,
    }
    try:
        response = _post(
            config,
            {
                "task": "写一段简洁的中文月报解读，只根据聚合数据，不猜测单笔交易。",
                "summary": payload,
            },
            transport,
        )
        return str(response["choices"][0]["message"]["content"])
    except Exception:
        return None


__all__ = [
    "AiConfig",
    "AiSuggestion",
    "build_ai_payload",
    "categorize_unknown",
    "generate_narrative",
    "keychain_clear",
    "keychain_get",
    "keychain_set",
    "list_models",
    "load_ai_config",
    "set_ai_model",
]
