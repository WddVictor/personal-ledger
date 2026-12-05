import json
import threading
from contextlib import contextmanager
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

import pytest

from ledger.config import AppConfig
from ledger.matching.review import create_review_item
from ledger.models import AccountKind, AccountRef, Direction, Platform
import ledger.web.server as server_module
from ledger.web.build import build_id
from ledger.web.server import make_server
from tests.factories import insert_txn, make_txn, write_alipay_csv


def _config(tmp_path, store):
    return AppConfig(
        home=tmp_path,
        db_path=store.db_path,
        config_path=tmp_path / "config.toml",
        reports_dir=tmp_path / "reports",
    )


@contextmanager
def _running(config):
    server = make_server(config, port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def _post(url, payload, headers=None):
    request_headers = {
        "Content-Type": "application/json",
        "X-Ledger-UI": "1",
    }
    request_headers.update(headers or {})
    request = Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=request_headers,
        method="POST",
    )
    with urlopen(request) as response:
        return json.load(response)


def _upload(base, filename, content, *, allow_mismatch=False):
    headers = {
        "Content-Type": "application/octet-stream",
        "X-Ledger-UI": "1",
        "X-Ledger-Filename": quote(filename),
    }
    if allow_mismatch:
        headers["X-Ledger-Allow-Mismatch"] = "1"
    request = Request(
        base + "/api/import",
        data=content,
        headers=headers,
        method="POST",
    )
    with urlopen(request) as response:
        return json.load(response)


def _alipay_file(tmp_path, *, declared_count=1):
    return write_alipay_csv(
        tmp_path / "alipay.csv",
        rows=[
            {
                "time": "2026-11-01 12:00:00",
                "category": "餐饮美食",
                "counterparty": "便利店",
                "description": "午饭",
                "direction": "支出",
                "amount": "6.80",
                "pay_method": "招商银行信用卡(5678)",
                "status": "交易成功",
                "order_id": "T1",
                "merchant_order_id": "M1",
            }
        ],
        declared={
            "count": declared_count,
            "expense": 680,
            "expense_count": 1,
        },
    )


def test_get_review_and_confirm_over_http(tmp_path, store):
    txn_id = insert_txn(
        store,
        make_txn(
            id=1,
            platform=Platform.ALIPAY,
            amount_cents=4680,
            effective_amount_cents=4680,
            occurred_at="2026-11-10T12:18:00",
            counterparty="美团外卖",
        ),
    )
    item_id = create_review_item(store, "category", [txn_id], "餐饮")

    with _running(_config(tmp_path, store)) as base:
        with urlopen(base + "/api/review?month=2026-11") as response:
            payload = json.load(response)
        assert payload["items"][0]["type"] == "category"

        result = _post(
            base + f"/api/review/{item_id}/confirm",
            {"month": "2026-11", "category": "交通"},
        )
        assert result["ok"] is True
        assert result["payload"]["items"] == []
        assert store.get_transaction(txn_id).category_id == "交通"


def test_health_reports_build_id_and_pid(tmp_path, store):
    with _running(_config(tmp_path, store)) as base:
        with urlopen(base + "/api/health") as response:
            health = json.load(response)

    assert health["build_id"] == build_id()
    assert health["pid"] > 0
    assert "report" in health["features"]
    assert "import" in health["features"]
    assert "rules" in health["features"]


def test_open_config_endpoint_opens_the_active_config(monkeypatch, tmp_path, store):
    config = _config(tmp_path, store)
    config.config_path.write_text("[ai]\n", encoding="utf-8")
    calls = {}

    def fake_run(args, **kwargs):
        calls["args"] = args
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(server_module.subprocess, "run", fake_run)

    with _running(config) as base:
        result = _post(base + "/api/open-config", {})

    assert result["ok"] is True
    assert calls["args"][:2] == ["open", "-t"]
    assert calls["args"][2] == str(config.config_path)


def _credit_account(store, suffix: str = "") -> int:
    return store.get_or_create_account(
        AccountRef(
            AccountKind.CREDIT_CARD,
            institution="招商银行",
            tail="9995",
            name=f"招商银行信用卡(9995){suffix}",
        )
    )


def test_funding_rule_preview_create_and_delete_over_http(tmp_path, store):
    canonical = _credit_account(store)
    variant = _credit_account(store, "&红包")
    txn_id = insert_txn(
        store,
        make_txn(
            id=1,
            platform=Platform.ALIPAY,
            amount_cents=1000,
            effective_amount_cents=1000,
            occurred_at="2026-11-01T12:00:00",
        ),
    )
    store.update_transaction(txn_id, funding_account_id=variant)
    store.commit()

    with _running(_config(tmp_path, store)) as base:
        preview = _post(
            base + "/api/funding-rules/preview",
            {
                "source_account_ids": [canonical, variant],
                "canonical_account_id": canonical,
            },
        )
        assert preview["preview"]["moved_transaction_count"] == 1

        created = _post(
            base + "/api/funding-rules",
            {
                "name": "招行信用卡归并",
                "source_account_ids": [canonical, variant],
                "canonical_account_id": canonical,
                "month": "2026-11",
            },
        )
        assert created["ok"] is True
        assert created["payload"]["funding_rules"][0]["name"] == "招行信用卡归并"
        assert store.get_transaction(txn_id).funding_account_id == canonical

        deleted = _post(
            base + f"/api/funding-rules/{created['rule_id']}/delete",
            {"month": "2026-11"},
        )
        assert deleted["deleted"] is True
        assert deleted["payload"]["funding_rules"] == []


def test_post_without_csrf_header_is_rejected(tmp_path, store):
    txn_id = insert_txn(store, make_txn(id=1))
    item_id = create_review_item(store, "category", [txn_id], "餐饮")

    with _running(_config(tmp_path, store)) as base:
        request = Request(
            base + f"/api/review/{item_id}/reject",
            data=json.dumps({"month": "2026-11"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(HTTPError) as error:
            urlopen(request)
        assert error.value.code == 403


def test_invalid_month_returns_400(tmp_path, store):
    with _running(_config(tmp_path, store)) as base:
        with pytest.raises(HTTPError) as error:
            urlopen(base + "/api/review?month=2026-13")
        assert error.value.code == 400


def test_reject_duplicate_over_http(tmp_path, store):
    bank_id = insert_txn(
        store,
        make_txn(
            id=1,
            platform=Platform.CMB,
            amount_cents=10000,
            occurred_at="2026-11-03T18:42:00",
        ),
    )
    channel_id = insert_txn(
        store,
        make_txn(
            id=2,
            platform=Platform.ALIPAY,
            amount_cents=10000,
            occurred_at="2026-11-03T18:41:00",
        ),
    )
    item_id = create_review_item(
        store,
        "duplicate",
        [bank_id, channel_id],
        "duplicate",
        evidence={"amount": "exact"},
    )

    with _running(_config(tmp_path, store)) as base:
        result = _post(
            base + f"/api/review/{item_id}/reject",
            {"month": "2026-11"},
        )
        assert result["ok"] is True
        assert store.get_review_item(item_id).status == "rejected"
        assert store.get_transaction(bank_id).match_status == "rejected"


def test_assign_funding_account_over_http(tmp_path, store):
    account_id = store.get_or_create_account(
        AccountRef(AccountKind.BANK_CARD, institution="招商银行", tail="1234")
    )
    txn_id = insert_txn(
        store,
        make_txn(
            id=1,
            platform=Platform.WECHAT,
            amount_cents=8900,
            occurred_at="2026-11-10T19:44:00",
            counterparty="罗森便利店",
            direction=Direction.OUTFLOW,
        ),
    )
    item_id = create_review_item(store, "funding", [txn_id], "assign funding account")

    with _running(_config(tmp_path, store)) as base:
        result = _post(
            base + f"/api/review/{item_id}/funding",
            {"month": "2026-11", "account_id": account_id},
        )
        assert result["ok"] is True
        txn = store.get_transaction(txn_id)
        assert txn.funding_account_id == account_id
        assert txn.funding_account_tail == "1234"


def test_import_endpoint_imports_file(tmp_path, store):
    path = _alipay_file(tmp_path)

    with _running(_config(tmp_path, store)) as base:
        result = _upload(base, "alipay.csv", path.read_bytes())

    assert result["ok"] is True
    assert result["import"]["file"] == "alipay.csv"
    assert result["import"]["status"] == "imported"
    assert result["import"]["parsed_count"] == 1
    assert result["import"]["new_transactions"] == 1
    assert store.count_transactions() == 1
    assert result["payload"]["month"] == "2026-11"
    assert result["payload"]["has_transactions"] is True


def test_import_endpoint_rejects_unknown_file_type(tmp_path, store):
    with _running(_config(tmp_path, store)) as base:
        with pytest.raises(HTTPError) as error:
            _upload(base, "note.txt", b"not a statement")
        assert error.value.code == 400


def test_import_endpoint_requires_ui_header(tmp_path, store):
    path = _alipay_file(tmp_path)
    with _running(_config(tmp_path, store)) as base:
        request = Request(
            base + "/api/import",
            data=path.read_bytes(),
            headers={
                "Content-Type": "application/octet-stream",
                "X-Ledger-Filename": quote("alipay.csv"),
            },
            method="POST",
        )
        with pytest.raises(HTTPError) as error:
            urlopen(request)
        assert error.value.code == 403


def test_import_allow_mismatch_is_opt_in(tmp_path, store):
    path = _alipay_file(tmp_path, declared_count=2)

    with _running(_config(tmp_path, store)) as base:
        rejected = _upload(base, "alipay.csv", path.read_bytes())
        assert rejected["ok"] is False
        assert rejected["import"]["status"] == "failed"
        assert store.count_transactions() == 0

        accepted = _upload(
            base,
            "alipay.csv",
            path.read_bytes(),
            allow_mismatch=True,
        )

    assert accepted["ok"] is True
    assert accepted["import"]["status"] == "imported"
    assert store.count_transactions() == 1
