import httpx

from ledger.categorize.ai import AiConfig, build_ai_payload, categorize_unknown
from ledger.models import Direction
from tests.factories import insert_txn, make_txn


def test_ai_payload_redacts_sensitive_fields():
    payload = build_ai_payload(
        [
            make_txn(
                id=1,
                counterparty="便利店",
                description="午饭",
                direction=Direction.OUTFLOW,
                amount_cents=2680,
                funding_account_tail="5678",
                occurred_at="2026-11-03T12:00:00",
                external_id="W1",
            )
        ]
    )
    body = str(payload)
    assert "5678" not in body
    assert "2026-11" not in body
    assert "W1" not in body
    assert "便利店" in body


def test_ai_payload_sanitizes_identifiers_embedded_in_text():
    payload = build_ai_payload(
        [
            make_txn(
                id=1,
                counterparty="账号6214000000001234 便利店",
                description="卡5678 订单123456789 2026-11-03 12:00:00",
            )
        ]
    )
    body = str(payload)
    assert "6214000000001234" not in body
    assert "5678" not in body
    assert "123456789" not in body
    assert "2026-11-03" not in body
    assert "便利店" in body


def test_ai_disabled_makes_no_request(store):
    def handler(request):
        raise AssertionError("should not be called")

    categorize_unknown(
        store,
        AiConfig(False, "", "", ""),
        transport=httpx.MockTransport(handler),
    )


def test_ai_invalid_index_is_ignored(store):
    txn_id = insert_txn(store, make_txn(id=1, counterparty="便利店", description="午饭"))

    def handler(request):
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": '{"categories":[{"index":-1,"category":"餐饮","confidence":1.0}]}'
                        }
                    }
                ]
            },
        )

    suggestions = categorize_unknown(
        store,
        AiConfig(True, "https://example.test/v1", "sk-test", "model-x"),
        transport=httpx.MockTransport(handler),
    )
    assert suggestions == []
    assert store.get_transaction(txn_id).category_source == "uncategorized"


def test_ai_http_body_redacts_labeled_and_alphanumeric_ids(store):
    insert_txn(
        store,
        make_txn(
            id=1,
            counterparty="buyer@example.test 便利店",
            description=(
                "订单 zx-a7b2c9 2026-11-03 "
                "交易订单号：cn/72/845 订单号#ab123 交易号：w1"
            ),
        ),
    )
    captured = {}

    def handler(request):
        captured["body"] = request.read().decode("utf-8")
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": '{"categories":[{"index":0,"category":"餐饮","confidence":0.9}]}'
                        }
                    }
                ]
            },
        )

    categorize_unknown(
        store,
        AiConfig(True, "https://example.test/v1", "sk-test", "model-x"),
        transport=httpx.MockTransport(handler),
    )
    assert "buyer@example.test" not in captured["body"]
    assert "zx-a7b2c9" not in captured["body"]
    assert "cn/72/845" not in captured["body"]
    assert "ab123" not in captured["body"]
    assert "w1" not in captured["body"]
