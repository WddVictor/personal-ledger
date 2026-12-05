from datetime import date

from ledger.importer import import_file
from ledger.models import AccountKind, Direction, ParserKey, Platform
from ledger.parsers.base import FileProbe
from ledger.parsers.cmb_credit_pdf import _header_roles, detect, parse, parse_rows
from ledger.parsers.detect import probe_file
from tests.fixtures.make_cmb_credit_pdf import make_cmb_credit_pdf


def test_credit_parser_reads_repayment_fee_refund_and_purchases(tmp_path):
    result = parse(make_cmb_credit_pdf(tmp_path / "credit.pdf"))

    assert result.parser_key == ParserKey(Platform.CMB, "pdf", "credit")
    assert result.meta.period_start == "2026-10-25"
    assert result.meta.period_end == "2026-11-25"
    assert len(result.rows) == 5

    repayment = result.rows[0]
    assert repayment.direction == Direction.NEUTRAL
    assert repayment.amount_cents == 100000
    assert repayment.occurred_at == "2026-11-03T00:00:00"
    assert repayment.counterparty == "手机银行还款"
    assert repayment.funding_account.kind == AccountKind.CREDIT_CARD
    assert repayment.funding_account.tail == "9995"

    fee = result.rows[1]
    assert fee.direction == Direction.OUTFLOW
    assert fee.amount_cents == 30000
    assert fee.occurred_at == "2026-11-01T00:00:00"

    refund = result.rows[2]
    assert refund.direction == Direction.INFLOW
    assert refund.is_refund is True
    assert refund.amount_cents == 6800
    assert refund.occurred_at == "2026-10-28T00:00:00"

    assert result.rows[3].direction == Direction.OUTFLOW
    assert result.rows[3].amount_cents == 2000
    assert result.rows[4].direction == Direction.OUTFLOW
    assert result.rows[4].amount_cents == 3000
    assert result.rows[4].occurred_at == "2026-10-26T00:00:00"


def test_credit_detection_matches_statement_header(tmp_path):
    path = make_cmb_credit_pdf(tmp_path / "credit.pdf")
    assert detect(probe_file(path)) is True


def test_credit_header_aliases_follow_column_order():
    roles = _header_roles(
        ["卡号后四位", "交易描述", "交易日", "金额", "记账日", "原交易金额"]
    )
    assert roles == [
        "card_tail",
        "description",
        "trans_date",
        "amount",
        "post_date",
        "original",
    ]


def test_credit_summary_row_is_not_treated_as_transaction_header():
    assert (
        _header_roles(
            [
                "本期应还金额",
                "New Balance",
                "=",
                "上期账单金额",
                "Balance B/F",
                "-",
                "上期还款金额",
                "Payment",
            ]
        )
        is None
    )


def test_credit_detection_accepts_renamed_headers():
    probe = FileProbe(
        suffix=".pdf",
        head_text="",
        sheet_names=[],
        first_page_text=(
            "招商银行信用卡账单\n"
            "本期交易明细\n"
            "交易描述 金额 卡号后四位\n"
        ),
    )
    assert detect(probe) is True


def test_credit_import_registers_parser_and_creates_credit_account(store, tmp_path):
    path = make_cmb_credit_pdf(tmp_path / "credit.pdf")
    outcome = import_file(store, path)

    assert outcome.status == "imported"
    assert outcome.new_transactions == 5
    transactions = store.list_transactions()
    assert len(transactions) == 5
    assert {txn.funding_account_kind for txn in transactions} == {"credit_card"}


def test_credit_dates_before_bill_month_use_previous_year():
    rows, warnings = parse_rows(
        "\n".join(
            [
                "12/30",
                "12/31",
                "支付宝-测试",
                "10.00",
                "9995",
                "10.00(CN)",
            ]
        ),
        date(2026, 1, 25),
    )

    assert warnings == []
    assert rows[0].occurred_at == "2025-12-30T00:00:00"
