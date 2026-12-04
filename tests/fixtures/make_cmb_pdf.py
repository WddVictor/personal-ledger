from __future__ import annotations

from pathlib import Path

import pymupdf


def make_cmb_pdf(path: Path) -> Path:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "招商银行交易流水", fontname="china-s")
    page.insert_text((72, 96), "账号：6214000000001234", fontname="china-s")
    page.insert_text((72, 120), "2026-10-01 -- 2026-10-31", fontname="china-s")
    page2 = doc.new_page()
    page2.insert_text(
        (40, 40),
        "记账日期 货币 交易金额 联机余额 交易摘要 对手信息",
        fontname="china-s",
    )
    page2.insert_text(
        (40, 70),
        "2026-10-01 CNY -10.00 1,000.00 快捷支付 便利店",
        fontname="china-s",
    )
    page2.insert_text(
        (40, 100),
        "2026-10-02 CNY 500.00 1,500.00 汇入汇款 自己",
        fontname="china-s",
    )
    doc.save(path)
    doc.close()
    return path
