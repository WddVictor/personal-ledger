from ledger.models import Capabilities, ParserKey, Platform
from ledger.parsers.base import FileProbe
from ledger.parsers.registry import (
    ParserSpec,
    register_parser,
    reset_registry,
    select_parser,
)


def test_select_parser_by_content_not_filename():
    reset_registry()
    spec = ParserSpec(
        key=ParserKey(Platform.ALIPAY, "csv", "personal"),
        capabilities=Capabilities(has_summary=True),
        detect=lambda p: "支付宝" in p.head_text and "交易时间" in p.head_text,
        parse=lambda path: None,
    )
    register_parser(spec)
    probe = FileProbe(
        suffix=".txt",
        head_text="支付宝交易明细 交易时间",
        sheet_names=[],
        first_page_text="",
    )
    assert select_parser(probe) is spec


def test_unknown_format_raises():
    reset_registry()
    probe = FileProbe(suffix=".csv", head_text="not a bill", sheet_names=[], first_page_text="")
    try:
        select_parser(probe)
    except Exception as exc:
        assert exc.__class__.__name__ == "UnsupportedFormat"
    else:
        raise AssertionError("expected UnsupportedFormat")


def test_registry_accepts_a_new_parser_key_without_core_changes():
    reset_registry()
    spec = ParserSpec(
        key=ParserKey(Platform.CMB, "pdf", "credit"),
        capabilities=Capabilities(has_summary=False, has_payment_method=False),
        detect=lambda p: "信用卡" in p.first_page_text,
        parse=lambda path: None,
    )
    register_parser(spec)
    probe = FileProbe(
        suffix=".pdf",
        head_text="",
        sheet_names=[],
        first_page_text="招商银行信用卡",
    )
    assert select_parser(probe).key.layout == "credit"
