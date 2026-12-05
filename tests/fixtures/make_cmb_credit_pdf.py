from __future__ import annotations

from pathlib import Path

import pymupdf


def make_cmb_credit_pdf(path: Path) -> Path:
    doc = pymupdf.open()

    page = doc.new_page()
    lines = [
        "账单日",
        "2026年11月25日",
        "本期应还金额",
        "本期账务明细 Transaction Details",
        "人民币账户 RMB A/C",
        "交易日 记账日 交易摘要 人民币金额 卡号末四位 交易地金额",
        "还款",
        "11/03",
        "手机银行还款",
        "-1,000.00",
        "9995",
        "-1,000.00",
        "费用",
        "11/01",
        "11/01",
        "消费6次免年费300元",
        "300.00",
        "9995",
        "300.00",
        "退款",
        "10/28",
        "10/29",
        "支付宝-Steam",
        "-68.00",
        "9995",
        "-68.00(US)",
        "消费",
        "10/25",
        "10/26",
        "支付宝-便利店",
        "20.00",
        "9995",
        "20.00(CN)",
    ]
    y = 40
    for line in lines:
        page.insert_text((40, y), line, fontname="china-s")
        y += 18

    page2 = doc.new_page()
    continuation = [
        "10/26",
        "10/27",
        "支付宝-咖啡店",
        "30.00",
        "9995",
        "30.00(CN)",
    ]
    y = 40
    for line in continuation:
        page2.insert_text((40, y), line, fontname="china-s")
        y += 18

    doc.save(path)
    doc.close()
    return path
