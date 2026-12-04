from ledger.models import AccountKind, ParserKey, Platform
from ledger.parsers.cmb_pdf import parse, parse_text_lines
from tests.fixtures.make_cmb_pdf import make_cmb_pdf


def test_cmb_parser_reads_metadata_and_rows(tmp_path):
    result = parse(make_cmb_pdf(tmp_path / "cmb.pdf"))
    assert result.parser_key == ParserKey(Platform.CMB, "pdf", "savings")
    assert result.meta.account_number.endswith("1234")
    assert len(result.rows) == 2
    assert result.rows[0].funding_account.kind == AccountKind.BANK_CARD
    assert result.rows[0].amount_cents == 1000
    assert result.rows[0].balance_after_cents == 100000


def test_text_only_page_fallback():
    text = "\n".join(
        [
            "记账日期",
            "货币",
            "交易金额",
            "联机余额",
            "交易摘要",
            "对手信息",
            "2026-10-03",
            "CNY",
            "-20.00",
            "980.00",
            "快捷支付",
            "咖啡店",
        ]
    )
    rows = parse_text_lines(text)
    assert rows == [["2026-10-03", "CNY", "-20.00", "980.00", "快捷支付", "咖啡店"]]


def test_text_row_without_counterparty_is_not_dropped():
    text = "\n".join(
        [
            "记账日期",
            "货币",
            "交易金额",
            "联机余额",
            "交易摘要",
            "对手信息",
            "2026-10-04",
            "CNY",
            "-10.00",
            "970.00",
            "快捷支付",
        ]
    )
    assert parse_text_lines(text) == [
        ["2026-10-04", "CNY", "-10.00", "970.00", "快捷支付", ""]
    ]
