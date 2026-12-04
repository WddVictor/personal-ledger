from __future__ import annotations

from pathlib import Path

from .base import FileProbe


def _decode_head(data: bytes) -> str:
    for encoding in ("utf-8-sig", "gb18030", "gbk", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _probe_xlsx(path: Path) -> tuple[list[str], str]:
    from openpyxl import load_workbook

    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        sheets = list(wb.sheetnames)
        rows: list[str] = []
        if sheets:
            ws = wb[sheets[0]]
            for index, row in enumerate(ws.iter_rows(values_only=True)):
                if index >= 20:
                    break
                rows.append(" | ".join("" if value is None else str(value) for value in row))
        return sheets, "\n".join(rows)
    finally:
        wb.close()


def _probe_pdf(path: Path) -> str:
    import pymupdf

    doc = pymupdf.open(path)
    try:
        if doc.needs_pass:
            return ""
        return doc[0].get_text()
    finally:
        doc.close()


def probe_file(path: Path) -> FileProbe:
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix in {".csv", ".txt"}:
        data = path.read_bytes()[:2000]
        return FileProbe(
            suffix=suffix,
            head_text=_decode_head(data),
            sheet_names=[],
            first_page_text="",
        )
    if suffix == ".xlsx":
        try:
            sheets, text = _probe_xlsx(path)
        except Exception:
            sheets, text = [], ""
        return FileProbe(
            suffix=suffix,
            head_text=text,
            sheet_names=sheets,
            first_page_text="",
        )
    if suffix == ".pdf":
        try:
            text = _probe_pdf(path)
        except Exception:
            text = ""
        return FileProbe(
            suffix=suffix,
            head_text="",
            sheet_names=[],
            first_page_text=text,
        )
    return FileProbe(
        suffix=suffix,
        head_text=_decode_head(path.read_bytes()[:2000]),
        sheet_names=[],
        first_page_text="",
    )


__all__ = ["probe_file"]
