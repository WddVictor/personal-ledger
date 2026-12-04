# 个人流水对账内核 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 建一个本地优先的 CLI 账本内核：导入微信个人对账 XLSX、支付宝 CSV、招行储蓄卡 PDF，跨来源去重，识别内部搬运和退款，规则分类，输出可复算的月报。

**Architecture:** Python 3.12 + SQLite。解析层用 `platform × format × layout` 注册表；所有解析器输出统一的 `ParsedRow`；导入层负责校验和幂等；匹配层只处理规范化交易；报表只读 `stats_bucket` 和 `effective_amount_cents`。

**Tech Stack:** Python 3.12、SQLite（标准库）、openpyxl、PyMuPDF、httpx、pytest。

**Spec:** `docs/superpowers/specs/2026-12-04-personal-ledger-core-design.md`

## Global Constraints

- 金额一律用整数分；解析阶段用 `Decimal`，禁止浮点运算。
- 原始账单只读取，不改写；仓库内不得提交真实姓名、账号、商户、金额或原始账单文件。
- 导入必须幂等；重复文件按 SHA-256 跳过，重复行按指纹标记为 `reimport_duplicate`。
- 任何无法确定的匹配都进入 `review_items`，不得静默计入或剔除。
- 默认不联网；只有显式执行 `ledger ai ...` 才允许调用 AI。
- 第一版只实现：`wechat/xlsx/personal`、`alipay/csv/personal`、`cmb/pdf/savings`。
- 招行信用卡 PDF 属于后续 `cmb/pdf/credit`，第一版只保留注册表能力，不实现。
- CLI 入口固定为 `ledger`；默认数据目录 `~/.personal-ledger`，可用 `LEDGER_HOME` 或 `--data-dir` 覆盖。
- 用户可见输出用中文；代码标识符用英文。

## Review Focus

以下是最容易在真实数据上出错的五类输入，每个都必须在所属任务的测试里出现：

1. 支付宝页头金额是净额口径，直接求和会不一致；必须告警并解释，不能硬失败。
2. 招行 PDF 有只有文本层、没有表格线的页面；必须用行解析兜底，且余额链断点不能静默。
3. 渠道账单中的银行卡支付必须落到 `funding_account`，不能整份归到微信零钱/支付宝余额。
4. 退款必须作为独立负向交易挂到原交易组；跨月和部分退款不能双冲或重述旧月报。
5. AI 请求不得携带卡尾号、账号、交易号、完整时间；AI 关闭时不得发起任何请求。

## File Structure

```text
.gitignore
pyproject.toml
README.md
ledger/
  __init__.py
  cli.py                 # argparse 命令入口
  config.py              # 数据目录、config.toml
  models.py              # dataclass / enum
  store.py               # SQLite schema、仓储方法
  importer.py            # 解析 -> 校验 -> 幂等入库
  report.py              # 月报汇总与 Markdown
  export.py              # transactions.csv / review.csv
  doctor.py              # 完整性检查
  rules.toml             # 默认分类规则
  parsers/
    base.py              # ParseResult / ParsedRow / FileProbe
    registry.py          # ParserSpec 注册表
    detect.py            # 内容探测
    tabular.py           # CSV/XLSX 通用读取
    alipay_csv.py
    wechat_xlsx.py
    cmb_pdf.py
  matching/
    duplicates.py
    transfers.py
    refunds.py
    review.py
  categorize/
    rules.py
    ai.py
scripts/
  accept_samples.py
tests/
  conftest.py            # store fixture
  factories.py           # 合成账单与交易 helper
  test_*.py
```

职责边界：解析器只把文件读成 `ParsedRow`；`importer` 只负责校验、入库、幂等；`matching` 只处理规范化交易；`report`/`export` 只读 `stats_bucket` 和 `effective_amount_cents`。任何解析器都不得直接改统计口径。

---

### Task 1: 项目骨架、配置、模型、SQLite schema、`ledger init`

**Files:**
- Create: `pyproject.toml`
- Create: `.gitignore`
- Create: `ledger/__init__.py`
- Create: `ledger/config.py`
- Create: `ledger/models.py`
- Create: `ledger/store.py`
- Create: `ledger/cli.py`
- Create: `tests/conftest.py`
- Test: `tests/test_init.py`

**Interfaces:**
- Produces: `AppConfig`, `resolve_config(data_dir: Path | None) -> AppConfig`
- Produces: `Platform`, `Direction`, `StatsBucket`, `AccountKind`, `AccountRef`, `ParserKey`, `Capabilities`, `ParsedRow`, `BillMeta`, `ParseResult`, `TransactionRecord`, `ReviewItem`
- Produces: `Store(db_path: Path)`, `Store.migrate() -> None`, `Store.close() -> None`, `Store.count_transactions() -> int`, `Store.get_transaction(transaction_id: int) -> TransactionRecord | None`
- Produces: `main(argv: list[str] | None = None) -> int`
- Test fixture: `store`（临时 `Store`，已迁移 schema）

**Schema requirements:** `accounts`, `imports`, `raw_records`, `transactions`, `match_groups`, `match_group_members`, `review_items`, `decisions`, `categories`, `rules`, `ai_suggestions`, `settings`, `schema_migrations`。`transactions` 至少包含 `platform`、`occurred_at`、`amount_cents`、`direction`、`is_successful`、`channel_account_id`、`funding_account_id`、`stats_bucket`、`effective_amount_cents`、`match_status`、`category_id`、`category_source`。`imports` 至少包含 `file_sha256 UNIQUE`、`parser_key`、`parsed_count`、`status`。

- [ ] **Step 1: Write the failing test**

```python
import sqlite3
from ledger.config import resolve_config
from ledger.cli import main


def test_init_creates_schema_and_config(tmp_path):
    cfg = resolve_config(tmp_path)
    assert main(["init", "--data-dir", str(tmp_path)]) == 0
    assert cfg.db_path.exists()
    assert cfg.config_path.exists()
    with sqlite3.connect(cfg.db_path) as conn:
        tables = {r[0] for r in conn.execute("select name from sqlite_master where type='table'")}
    assert {
        "accounts", "imports", "raw_records", "transactions",
        "match_groups", "match_group_members", "review_items",
        "decisions", "categories", "rules", "ai_suggestions", "settings",
    } <= tables
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_init.py::test_init_creates_schema_and_config -v`
Expected: FAIL with `ModuleNotFoundError` / `ledger` not found.

- [ ] **Step 3: Implement the project skeleton**

`pyproject.toml` uses `requires-python = ">=3.12"`, dependencies `openpyxl>=3.1`, `pymupdf>=1.24`, `httpx>=0.27`, dev extra `pytest>=8`, and script entry `ledger = "ledger.cli:main"`.

`AppConfig` resolves `home`, `db_path=home/ledger.db`, `config_path=home/config.toml`, `reports_dir=home/reports`. `ledger init` creates the directory, writes `config.toml` with mode `0600`, and runs `Store.migrate()`. Write schema SQL with foreign keys enabled and a `schema_migrations` row for version 1. Add `.gitignore` for `.venv/`, `*.db`, `*.pdf`, `*.csv`, `*.xlsx`, `reports/`, and `work/`.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_init.py::test_init_creates_schema_and_config -v`
Expected: PASS.

- [ ] **Step 5: Initialize git and commit**

```bash
git init
git add .gitignore pyproject.toml ledger tests docs
git commit -m "chore: bootstrap personal ledger core"
```

---

### Task 2: Parser contract, registry, file probing

**Files:**
- Create: `ledger/parsers/__init__.py`
- Create: `ledger/parsers/base.py`
- Create: `ledger/parsers/registry.py`
- Create: `ledger/parsers/detect.py`
- Test: `tests/test_parser_registry.py`

**Interfaces:**
- Produces: `FileProbe(suffix: str, head_text: str, sheet_names: list[str], first_page_text: str)`
- Produces: `ParserSpec(key: ParserKey, capabilities: Capabilities, detect: Callable[[FileProbe], bool], parse: Callable[[Path], ParseResult])`
- Produces: `register_parser(spec: ParserSpec) -> None`, `reset_registry() -> None`, `select_parser(probe: FileProbe) -> ParserSpec`
- Produces: `probe_file(path: Path) -> FileProbe`
- Raises: `UnsupportedFormat`

- [ ] **Step 1: Write the failing test**

```python
from pathlib import Path
from ledger.models import Platform, ParserKey, Capabilities
from ledger.parsers.base import FileProbe
from ledger.parsers.registry import ParserSpec, register_parser, reset_registry, select_parser


def test_select_parser_by_content_not_filename():
    reset_registry()
    spec = ParserSpec(
        key=ParserKey(Platform.ALIPAY, "csv", "personal"),
        capabilities=Capabilities(has_summary=True),
        detect=lambda p: "支付宝" in p.head_text and "交易时间" in p.head_text,
        parse=lambda path: None,
    )
    register_parser(spec)
    probe = FileProbe(suffix=".txt", head_text="支付宝交易明细 交易时间", sheet_names=[], first_page_text="")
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
    probe = FileProbe(suffix=".pdf", head_text="", sheet_names=[], first_page_text="招商银行信用卡")
    assert select_parser(probe).key.layout == "credit"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_parser_registry.py -v`
Expected: FAIL with import error.

- [ ] **Step 3: Implement the registry and probes**

`probe_file` reads at most 2000 bytes for CSV/plain text; for XLSX uses `openpyxl.load_workbook(..., read_only=True)` and collects sheet names plus first 20 rows as text; for PDF uses `pymupdf.open` and the first page text. `select_parser` iterates registered specs in registration order and returns the first matching `detect`.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_parser_registry.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add ledger/parsers tests/test_parser_registry.py
git commit -m "feat: add parser registry and content-based detection"
```

---

### Task 3: 支付宝 CSV 解析器

**Files:**
- Create: `ledger/parsers/tabular.py`
- Create: `ledger/parsers/alipay_csv.py`
- Test: `tests/test_alipay_csv.py`

**Interfaces:**
- Produces: `read_text_rows(path: Path) -> list[list[str]]`（按 `utf-8-sig`、`gb18030`、`gbk` 依次尝试）
- Produces: `find_header(rows: list[list[str]], required: list[str]) -> int`
- Produces: `parse(path: Path) -> ParseResult` with `ParserKey(Platform.ALIPAY, "csv", "personal")`
- Test helper: `tests/factories.py::write_alipay_csv(path: Path, rows: list[dict], declared: dict | None = None) -> Path`；后续导入测试复用它。
- Test helper: `tests/factories.py::make_parsed_row(**overrides) -> ParsedRow`。

- [ ] **Step 1: Write the failing test**

```python
from pathlib import Path
from ledger.models import AccountKind, Direction, ParserKey, Platform
from ledger.parsers.alipay_csv import parse


def write_alipay(tmp_path: Path) -> Path:
    p = tmp_path / "alipay.csv"
    text = "\n".join([
        "支付宝交易明细",
        "共4笔记录",
        "收入：0笔 0.00元",
        "支出：2笔 106.80元",
        "不计收支：2笔 526.00元",
        "",
        "交易时间,交易分类,交易对方,对方账号,商品说明,收/支,金额,收/付款方式,交易状态,交易订单号,商家订单号,备注,",
        "2026-11-01 12:00:00,餐饮美食,便利店,a@b.com,午饭,支出,6.80,招商银行信用卡(5678),交易成功,T1,M1,,",
        "2026-11-02 12:00:00,日用百货,小荷包,a@b.com,转出,不计收支,506.00,支付宝小荷包(xx),交易成功,T2,M2,,",
        "2026-11-03 12:00:00,退款,商家,a@b.com,退款,不计收支,21.71,账户余额,退款成功,T3,M3,,",
        "2026-11-04 12:00:00,餐饮美食,商家,a@b.com,关闭订单,支出,100.00,账户余额,交易关闭,T4,M4,,",
    ])
    p.write_bytes(text.encode("gb18030"))
    return p


def test_alipay_parser_shapes_rows(tmp_path):
    result = parse(write_alipay(tmp_path))
    assert result.parser_key == ParserKey(Platform.ALIPAY, "csv", "personal")
    assert len(result.rows) == 4
    assert result.meta.declared_count == 4
    assert result.rows[0].funding_account.kind == AccountKind.CREDIT_CARD
    assert result.rows[0].funding_account.tail == "5678"
    assert result.rows[1].direction == Direction.NEUTRAL
    assert result.rows[2].is_refund is True
    assert result.rows[3].is_successful is False
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_alipay_csv.py -v`
Expected: FAIL with import error.

- [ ] **Step 3: Implement the parser**

Header detection requires `交易时间`, `交易对方`, `收/支`, `金额`. Direction mapping: `收入 -> inflow`, `支出 -> outflow`, `不计收支 -> neutral`. `is_successful = status != "交易关闭"`. `is_refund = 交易分类 == "退款" or "退款" in 交易状态`. Parse `收/付款方式` with patterns `招商银行信用卡(5678)`, `招商银行储蓄卡(1234)`, `账户余额`, `余额宝`, `零钱通`, `小荷包`, `哈啰骑行卡`; produce `AccountRef` with the correct `AccountKind`.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_alipay_csv.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add ledger/parsers/tabular.py ledger/parsers/alipay_csv.py tests/test_alipay_csv.py
git commit -m "feat: parse Alipay personal CSV"
```

---

### Task 4: 微信个人对账 XLSX 解析器

**Files:**
- Create: `ledger/parsers/wechat_xlsx.py`
- Test: `tests/test_wechat_xlsx.py`

**Interfaces:**
- Produces: `parse(path: Path) -> ParseResult` with `ParserKey(Platform.WECHAT, "xlsx", "personal")`
- Header columns: `交易时间`, `交易类型`, `交易对方`, `商品`, `收/支`, `金额(元)`, `支付方式`, `当前状态`, `交易单号`, `商户单号`, `备注`
- Test helper: 在 `tests/factories.py` 增加 `write_wechat_xlsx(path: Path, rows: list[dict], declared: dict | None = None) -> Path`。

- [ ] **Step 1: Write the failing test**

```python
from openpyxl import Workbook
from ledger.models import AccountKind, Direction, ParserKey, Platform
from ledger.parsers.wechat_xlsx import parse


def test_wechat_parser_reads_summary_and_payment_methods(tmp_path):
    wb = Workbook()
    ws = wb.active
    ws.append(["微信支付账单明细"])
    ws.append(["共3笔记录"])
    ws.append(["收入：1笔 168.00元"])
    ws.append(["支出：2笔 316.70元"])
    ws.append(["中性交易：0笔 0.00元"])
    for _ in range(6):
        ws.append([])
    ws.append(["交易时间","交易类型","交易对方","商品","收/支","金额(元)","支付方式","当前状态","交易单号","商户单号","备注"])
    ws.append(["2026-11-01 10:00:00","商户消费","咖啡店","咖啡","支出",14.9,"零钱","支付成功","W1","M1","/"])
    ws.append(["2026-11-02 10:00:00","商户消费","京东","商品","支出",301.8,"招商银行信用卡(5678)","支付成功","W2","M2","/"])
    ws.append(["2026-11-03 10:00:00","转账","朋友","转账","收入",168,"/","已存入零钱","W3","M3","/"])
    p = tmp_path / "wechat.xlsx"
    wb.save(p)

    result = parse(p)
    assert result.parser_key == ParserKey(Platform.WECHAT, "xlsx", "personal")
    assert len(result.rows) == 3
    assert result.meta.declared_count == 3
    assert result.meta.declared_income_cents == 16800
    assert result.rows[0].funding_account.kind == AccountKind.WECHAT_WALLET
    assert result.rows[1].funding_account.kind == AccountKind.CREDIT_CARD
    assert result.rows[2].direction == Direction.INFLOW
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_wechat_xlsx.py -v`
Expected: FAIL with import error.

- [ ] **Step 3: Implement the parser**

Use `openpyxl.load_workbook(read_only=True, data_only=True)`. Scan the first 30 rows for the header containing all required columns. Parse summary lines with regex `共(\d+)笔记录`, `收入：(\d+)笔 ([\d.]+)元`, `支出：(\d+)笔 ([\d.]+)元`, `中性交易：(\d+)笔 ([\d.]+)元`. `收/支` mapping: `收入 -> inflow`, `支出 -> outflow`, `/ -> neutral`. Payment method mapping: `零钱/零钱通` -> wallet or investment; `招商银行信用卡(5678)` -> credit card; `招商银行储蓄卡(1234)` -> bank card; `/` -> no funding account.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_wechat_xlsx.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add ledger/parsers/wechat_xlsx.py tests/test_wechat_xlsx.py
git commit -m "feat: parse WeChat personal XLSX"
```

---

### Task 5: 招行储蓄卡 PDF 解析器（表格 + 文本兜底）

**Files:**
- Create: `ledger/parsers/cmb_pdf.py`
- Create: `tests/fixtures/make_cmb_pdf.py`
- Test: `tests/test_cmb_pdf.py`

**Interfaces:**
- Produces: `parse(path: Path) -> ParseResult` with `ParserKey(Platform.CMB, "pdf", "savings")`
- Produces: `parse_text_lines(text: str) -> list[list[str]]`（测试可直接调用）
- Header columns: `记账日期`, `货币`, `交易金额`, `联机余额`, `交易摘要`, `对手信息`

- [ ] **Step 1: Write the failing test**

```python
from pathlib import Path
import pymupdf
from ledger.models import AccountKind, ParserKey, Platform
from ledger.parsers.cmb_pdf import parse, parse_text_lines


def make_pdf(tmp_path: Path) -> Path:
    p = tmp_path / "cmb.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "招商银行交易流水")
    page.insert_text((72, 96), "账号：6214000000001234")
    page.insert_text((72, 120), "2026-10-01 -- 2026-10-31")
    page2 = doc.new_page()
    page2.insert_text((40, 40), "记账日期 货币 交易金额 联机余额 交易摘要 对手信息")
    page2.insert_text((40, 70), "2026-10-01 CNY -10.00 1,000.00 快捷支付 便利店")
    page2.insert_text((40, 100), "2026-10-02 CNY 500.00 1,500.00 汇入汇款 自己")
    doc.save(p)
    doc.close()
    return p


def test_cmb_parser_reads_metadata_and_rows(tmp_path):
    result = parse(make_pdf(tmp_path))
    assert result.parser_key == ParserKey(Platform.CMB, "pdf", "savings")
    assert result.meta.account_number.endswith("1234")
    assert len(result.rows) == 2
    assert result.rows[0].funding_account.kind == AccountKind.BANK_CARD
    assert result.rows[0].amount_cents == 1000
    assert result.rows[0].balance_after_cents == 100000


def test_text_only_page_fallback():
    text = "\n".join([
        "记账日期", "货币", "交易金额", "联机余额", "交易摘要", "对手信息",
        "2026-10-03", "CNY", "-20.00", "980.00", "快捷支付", "咖啡店",
    ])
    rows = parse_text_lines(text)
    assert rows == [["2026-10-03", "CNY", "-20.00", "980.00", "快捷支付", "咖啡店"]]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_cmb_pdf.py -v`
Expected: FAIL with import error.

- [ ] **Step 3: Implement the parser**

Open with `pymupdf`. Parse account number, owner, period from page 1 text. For each page: try `page.find_tables()`; accept a table only when it has a header containing `记账日期` and six columns, and extract date rows. If no usable table, call `parse_text_lines(page.get_text())`: after the header, a record starts with `YYYY-MM-DD`; the next fields are currency, amount, balance, summary, and one or more counterparty lines until the next date. Join multi-line counterparty with a single space. Convert amounts with `Decimal`, strip commas, and store positive cents plus `Direction`.

The real sample has 39 pages and 915 date lines; table extraction alone returns only about 730 rows. Pages 18, 24, 29, 37 are text-only. The parser must return all rows and must not treat a missing table as an empty page.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_cmb_pdf.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add ledger/parsers/cmb_pdf.py tests/test_cmb_pdf.py tests/fixtures/make_cmb_pdf.py
git commit -m "feat: parse CMB savings PDF with text fallback"
```

---

### Task 6: 导入管线、按来源校验、幂等

**Files:**
- Create: `ledger/importer.py`
- Modify: `ledger/store.py`
- Test: `tests/test_importer.py`

**Interfaces:**
- Produces: `ValidationReport(hard_failures: list[str], warnings: list[str])`
- Produces: `validate(result: ParseResult) -> ValidationReport`
- Produces: `ImportOutcome(status: str, parsed_count: int, new_transactions: int, warnings: list[str], skipped: bool)`
- Produces: `import_file(store: Store, path: Path, *, allow_mismatch: bool = False) -> ImportOutcome`

- [ ] **Step 1: Write the failing test**

```python
from ledger.models import BillMeta, Capabilities, Direction, ParserKey, Platform
from ledger.parsers.base import ParseResult
from ledger.importer import import_file
from tests.factories import make_parsed_row, write_alipay_csv, write_wechat_xlsx


def test_wechat_summary_mismatch_is_hard_failure(tmp_path):
    path = write_wechat_xlsx(
        tmp_path / "wechat.xlsx",
        rows=[{"time": "2026-11-01 10:00:00", "counterparty": "店", "description": "咖啡",
               "direction": "支出", "amount": "10.00", "pay_method": "零钱", "status": "支付成功"}],
        declared={"count": 1, "income": 0, "expense": 999, "neutral": 0},
    )
    outcome = import_file(store, path)
    assert outcome.status == "failed"
    assert store.count_transactions() == 0


def test_alipay_amount_mismatch_is_warning_not_failure(tmp_path):
    path = write_alipay_csv(
        tmp_path / "alipay.csv",
        rows=[{"time": "2026-11-01 10:00:00", "category": "餐饮美食", "counterparty": "店",
               "description": "午饭", "direction": "支出", "amount": "10.00",
               "pay_method": "账户余额", "status": "交易成功"}],
        declared={"count": 1, "income": 0, "expense": 999, "neutral": 0},
    )
    outcome = import_file(store, path)
    assert outcome.status == "imported"
    assert outcome.warnings


def test_import_same_file_twice_is_idempotent(tmp_path):
    path = write_alipay_csv(
        tmp_path / "alipay.csv",
        rows=[{"time": "2026-11-01 10:00:00", "category": "餐饮美食", "counterparty": "店",
               "description": "午饭", "direction": "支出", "amount": "10.00",
               "pay_method": "账户余额", "status": "交易成功"}],
        declared={"count": 1, "income": 0, "expense": 1000, "neutral": 0},
    )
    first = import_file(store, path)
    second = import_file(store, path)
    assert first.new_transactions > 0
    assert second.skipped is True
    assert store.count_transactions() == first.new_transactions


def test_cmb_balance_break_is_warning_not_hard_failure():
    result = ParseResult(
        parser_key=ParserKey(Platform.CMB, "pdf", "savings"),
        capabilities=Capabilities(has_running_balance=True),
        rows=[
            make_parsed_row(amount_cents=1000, direction=Direction.OUTFLOW, balance_after_cents=100000),
            make_parsed_row(amount_cents=1000, direction=Direction.OUTFLOW, balance_after_cents=50000),
        ],
        meta=BillMeta(),
    )
    report = validate(result)
    assert report.hard_failures == []
    assert any("balance" in w.lower() for w in report.warnings)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_importer.py -v`
Expected: FAIL with missing importer/store methods.

- [ ] **Step 3: Implement validation and import**

WeChat: hard-fail if declared count, income, expense, or neutral differs. Alipay: hard-fail on declared count; amount mismatch is a warning with a breakdown of `closed`, `refund`, `cross_period`. CMB: no declared totals; compute balance chain `prev_balance + signed_amount == current_balance`; emit warning per break. `--allow-mismatch` downgrades hard failures to warnings and imports.

Import steps: hash file -> skip existing successful hash -> parse -> validate -> open one transaction -> insert `imports`, `raw_records`, `transactions` -> commit. Row fingerprint: `sha256(account + occurred_at + amount + direction + counterparty + external_id)`. Repeated fingerprint becomes `match_status='reimport_duplicate'`, `stats_bucket='exclude'`, `effective_amount_cents=0`.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_importer.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add ledger/importer.py ledger/store.py tests/test_importer.py
git commit -m "feat: add idempotent import with source-specific validation"
```

---

### Task 7: 跨来源去重与内部搬运

**Files:**
- Create: `ledger/matching/__init__.py`
- Create: `ledger/matching/duplicates.py`
- Create: `ledger/matching/transfers.py`
- Test: `tests/test_matching.py`

**Interfaces:**
- Consumes: `TransactionRecord` from Task 1（DB 行的只读投影，含 `id`, `platform`, `occurred_at`, `amount_cents`, `direction`, `counterparty`, `description`, `funding_account_kind`, `funding_account_tail`, `stats_bucket`, `effective_amount_cents`, `included_in_stats`, `match_status`, `category_id`, `category_source`）
- Produces: `MatchCandidate(kind: str, transactions: list[TransactionRecord], score: int, evidence: dict, auto: bool)`
- Produces: `score_duplicate(bank: TransactionRecord, channel: TransactionRecord) -> int`
- Produces: `find_duplicate_groups(transactions: list[TransactionRecord]) -> list[MatchCandidate]`
- Produces: `find_transfer_groups(transactions: list[TransactionRecord]) -> list[MatchCandidate]`
- Produces: `apply_match_groups(store: Store, groups: list[MatchCandidate]) -> None`
- Test helper: `tests/factories.py::make_txn(**overrides) -> TransactionRecord`，默认生成 2026-11-15、支出、`effective_amount_cents=amount_cents`、`included_in_stats=True` 的记录。

- [ ] **Step 1: Write the failing test**

```python
from tests.factories import make_txn
from ledger.matching.duplicates import find_duplicate_groups, score_duplicate
from ledger.matching.transfers import find_transfer_groups


def test_duplicate_score_auto_merges_same_day_unique_card_match():
    bank = make_txn(id=1, platform=Platform.CMB, direction=Direction.OUTFLOW, amount_cents=10000,
                    funding_account_tail="1234", occurred_at="2026-11-01T10:00:00")
    channel = make_txn(id=2, platform=Platform.ALIPAY, direction=Direction.OUTFLOW, amount_cents=10000,
                       funding_account_tail="1234", occurred_at="2026-11-01T09:00:00")
    assert score_duplicate(bank, channel) >= 8


def test_only_amount_and_date_does_not_auto_merge():
    bank = make_txn(id=1, platform=Platform.CMB, direction=Direction.OUTFLOW, amount_cents=10000,
                    funding_account_tail="1234", occurred_at="2026-11-01T10:00:00")
    channel = make_txn(id=2, platform=Platform.ALIPAY, direction=Direction.OUTFLOW, amount_cents=10000,
                       funding_account_tail="5678", occurred_at="2026-11-02T10:00:00")
    assert score_duplicate(bank, channel) < 8


def test_wallet_topup_is_transfer():
    bank = make_txn(id=1, platform=Platform.CMB, direction=Direction.OUTFLOW, amount_cents=50000,
                    counterparty="支付宝支付科技有限公司")
    wallet = make_txn(id=2, platform=Platform.ALIPAY, direction=Direction.INFLOW, amount_cents=50000,
                      counterparty="充值")
    groups = find_transfer_groups([bank, wallet])
    assert groups[0].kind == "transfer"


def test_one_bank_payment_can_match_two_channel_rows():
    bank = make_txn(id=1, platform=Platform.CMB, direction=Direction.OUTFLOW, amount_cents=10000,
                    funding_account_tail="1234", occurred_at="2026-11-01T10:00:00")
    a = make_txn(id=2, platform=Platform.ALIPAY, direction=Direction.OUTFLOW, amount_cents=6000,
                 funding_account_tail="1234", occurred_at="2026-11-01T09:00:00")
    b = make_txn(id=3, platform=Platform.ALIPAY, direction=Direction.OUTFLOW, amount_cents=4000,
                 funding_account_tail="1234", occurred_at="2026-11-01T09:01:00")
    groups = find_duplicate_groups([bank, a, b])
    assert groups[0].kind == "duplicate"
    assert groups[0].auto is True


def test_amount_mismatch_goes_to_review():
    bank = make_txn(id=1, platform=Platform.CMB, direction=Direction.OUTFLOW, amount_cents=9900,
                    funding_account_tail="1234", occurred_at="2026-11-01T10:00:00")
    channel = make_txn(id=2, platform=Platform.ALIPAY, direction=Direction.OUTFLOW, amount_cents=10000,
                       funding_account_tail="1234", occurred_at="2026-11-01T09:00:00")
    groups = find_duplicate_groups([bank, channel])
    assert groups[0].auto is False
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_matching.py -v`
Expected: FAIL with import error.

- [ ] **Step 3: Implement the scoring and transfer rules**

Use the spec's fixed score: card tail +4, channel marker +4, exact amount +2, time delta ≤1 day +1, unique candidate +1. Auto-merge requires exact amount, delta ≤3 days, unique candidate, score ≥8, and no manual rejection. Support 1:N by summing channel amounts for a unique group; a bank amount that differs from the channel sum is a review candidate, never auto-merged. Mark channel record canonical; bank record `match_status='duplicate'`, `stats_bucket='exclude'`, `effective_amount_cents=0`.

Transfer rules: pair opposite directions, equal amount, ≤2 days, with at least one of: same owner/self-transfer keywords, `支付宝支付科技有限公司`/`财付通` settlement, `信用卡还款`, `基金/理财通/余额宝/零钱通/小荷包`. Set both `stats_bucket='transfer'`, `effective_amount_cents=0`, create a `transfer` group. Unpaired candidates become `review_items` type `transfer`.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_matching.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add ledger/matching tests/test_matching.py
git commit -m "feat: add duplicate scoring and transfer detection"
```

---

### Task 8: 退款匹配与统一待确认队列

**Files:**
- Create: `ledger/matching/refunds.py`
- Create: `ledger/matching/review.py`
- Modify: `ledger/store.py`
- Test: `tests/test_refunds_review.py`

**Interfaces:**
- Produces: `match_refunds(transactions: list[TransactionRecord]) -> list[MatchCandidate]`
- Produces: `unmatched_refund_bucket(refund: TransactionRecord) -> str`
- Produces: `ReviewItem(id: int, type: str, status: str, subject_ids: list[int], suggestion: str, confidence: float, evidence: dict)`
- Produces: `list_review_items(store: Store, month: str | None = None) -> list[ReviewItem]`
- Produces: `decide(store: Store, review_id: int, action: str, reason: str = "") -> None`
- Produces: `create_review_item(store: Store, type: str, subject_ids: list[int], suggestion: str, confidence: float = 0.0, evidence: dict | None = None) -> int`
- Store additions: `get_review_item(review_id: int) -> ReviewItem`

- [ ] **Step 1: Write the failing test**

```python
from tests.factories import make_txn
from ledger.matching.refunds import match_refunds, unmatched_refund_bucket
from ledger.matching.review import create_review_item, decide


def test_cross_month_refund_is_negative_expense():
    original = make_txn(id=1, direction=Direction.OUTFLOW, amount_cents=10000,
                        occurred_at="2026-01-31T20:00:00")
    refund = make_txn(id=2, direction=Direction.INFLOW, amount_cents=10000,
                      occurred_at="2026-02-01T09:00:00", is_refund=True)
    groups = match_refunds([original, refund])
    assert groups[0].kind == "refund"
    assert groups[0].evidence["refund_id"] == 2


def test_unmatched_refund_becomes_income():
    refund = make_txn(id=2, direction=Direction.INFLOW, amount_cents=10000, is_refund=True)
    candidate = unmatched_refund_bucket(refund)
    assert candidate == "income"


def test_review_item_has_type_and_can_be_confirmed(tmp_path):
    item_id = create_review_item(store, type="category", subject_ids=[1], suggestion="餐饮")
    decide(store, item_id, "confirm")
    assert store.get_review_item(item_id).status == "confirmed"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_refunds_review.py -v`
Expected: FAIL with import error.

- [ ] **Step 3: Implement refunds and review**

Match refunds to originals by merchant similarity, amount ≤ original, same platform/funding when available, and within 90 days. Set refund `stats_bucket='expense'`, `effective_amount_cents=-amount`, `match_status='refund_linked'`, and create a `refund` group; leave original `effective_amount_cents=+amount`. If no original, set `stats_bucket='income'`, category `退款`. `review_items` supports `match`, `transfer`, `refund`, `category`; `decisions` records confirm/reject with timestamp.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_refunds_review.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add ledger/matching/refunds.py ledger/matching/review.py ledger/store.py tests/test_refunds_review.py
git commit -m "feat: add refund matching and review queue"
```

---

### Task 9: 规则分类与人工覆盖

**Files:**
- Create: `ledger/categorize/__init__.py`
- Create: `ledger/categorize/rules.py`
- Create: `ledger/rules.toml`
- Test: `tests/test_rules.py`

**Interfaces:**
- Produces: `CategoryRule(id: str, priority: int, field: str, pattern: str, category: str, enabled: bool)`
- Produces: `load_rules(path: Path) -> list[CategoryRule]`
- Produces: `apply_rules(transactions: list[TransactionRecord], rules: list[CategoryRule]) -> list[tuple[int, str, str]]`（transaction_id, category, rule_id）
- Produces: `set_manual_category(store: Store, transaction_id: int, category: str) -> None`

- [ ] **Step 1: Write the failing test**

```python
from tests.factories import make_txn
from ledger.categorize.rules import CategoryRule, apply_rules


def test_higher_priority_rule_wins():
    rules = [
        CategoryRule("r1", 10, "counterparty", "美团", "餐饮", True),
        CategoryRule("r2", 20, "counterparty", "美团", "外卖", True),
    ]
    result = apply_rules([make_txn(id=1, counterparty="美团外卖")], rules)
    assert result == [(1, "外卖", "r2")]


def test_manual_category_is_skipped_by_rules():
    txn = make_txn(id=1, counterparty="美团", category_source="manual", category_id="医疗")
    rules = [CategoryRule("r1", 10, "counterparty", "美团", "餐饮", True)]
    assert apply_rules([txn], rules) == []
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_rules.py -v`
Expected: FAIL with import error.

- [ ] **Step 3: Implement rules and manual overrides**

Seed the default categories from the spec (餐饮、交通、购物、日用、住房、水电燃气、通讯、医疗、娱乐、教育、人情、旅行、保险、手续费、其他、工资、退款、其他收入). Rules are matched against `counterparty` or `description` using case-insensitive substring by default; a leading `re:` uses regex. Sort by priority descending; first match wins. Manual categories write `category_source='manual'` and are skipped by rule/AI runs. Provide `ledger categorize set <txn_id> <category>` and `ledger categorize list --uncategorized` in the CLI.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_rules.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add ledger/categorize ledger/rules.toml tests/test_rules.py
git commit -m "feat: add rule-based categorization with manual overrides"
```

---

### Task 10: 月报、CSV 导出、`ledger run`

**Files:**
- Create: `ledger/report.py`
- Create: `ledger/export.py`
- Modify: `ledger/cli.py`
- Test: `tests/test_report.py`

**Interfaces:**
- Produces: `ReportSummary(period_start, period_end, total_income_cents, total_expense_cents, categories, transfer_total_cents, review_count, warnings)`
- Produces: `build_summary(transactions: list[TransactionRecord], start: date, end: date) -> ReportSummary`
- Produces: `write_report(summary: ReportSummary, path: Path) -> None`
- Produces: `export_transactions(transactions: list[TransactionRecord], path: Path) -> None`
- Produces: `export_review(items: list[ReviewItem], path: Path) -> None`

- [ ] **Step 1: Write the failing test**

```python
import csv
from datetime import date
from tests.factories import make_txn
from ledger.export import export_transactions
from ledger.report import build_summary


def test_report_totals_match_csv_effective_amounts(tmp_path):
    transactions = [
        make_txn(id=1, direction=Direction.INFLOW, amount_cents=100000, stats_bucket="income", effective_amount_cents=100000),
        make_txn(id=2, direction=Direction.OUTFLOW, amount_cents=10000, stats_bucket="expense", effective_amount_cents=10000),
        make_txn(id=3, direction=Direction.OUTFLOW, amount_cents=10000, stats_bucket="exclude", effective_amount_cents=0),
        make_txn(id=4, direction=Direction.OUTFLOW, amount_cents=50000, stats_bucket="transfer", effective_amount_cents=0),
        make_txn(id=5, direction=Direction.OUTFLOW, amount_cents=3000, stats_bucket="expense", effective_amount_cents=-3000),
    ]
    summary = build_summary(transactions, date(2026, 11, 1), date(2026, 11, 30))
    assert summary.total_income_cents == 100000
    assert summary.total_expense_cents == 7000
    export_transactions(transactions, tmp_path / "transactions.csv")
    rows = list(csv.DictReader((tmp_path / "transactions.csv").open(encoding="utf-8")))
    assert len(rows) == 5
    assert {r["included_in_stats"] for r in rows if r["id"] in {"3", "4"}} == {"false"}
    assert sum(int(r["effective_amount_cents"]) for r in rows if r["included_in_stats"] == "true") == 107000
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_report.py -v`
Expected: FAIL with import error.

- [ ] **Step 3: Implement report and export**

`build_summary` filters by `occurred_at` date range, `is_successful=1`, and `stats_bucket in {expense, income}`; sums `effective_amount_cents`. `transactions.csv` includes all rows with `included_in_stats`, `stats_bucket`, `amount_cents`, `effective_amount_cents`, `match_status`, `category_source`, and source file; booleans are written as lowercase `true`/`false`. `report.md` includes totals, category table, top merchants, transfer summary, refund summary, review count, and data-quality warnings. `ledger run` imports all recognized files in a directory, applies duplicate/transfer/refund matching, applies rules, builds the report, and writes `report.md`, `transactions.csv`, `review.csv`, `import-log.json`.

Wire CLI subcommands: `import <paths...> [--allow-mismatch]`, `run <dir> --month YYYY-MM`, `report --month` or `--from/--to`, `review [--month]`, `review confirm/reject <id>`, `categorize set/list`. `--month` and `--from/--to` only filter the report; they never drop imported rows.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_report.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add ledger/report.py ledger/export.py ledger/cli.py tests/test_report.py
git commit -m "feat: add monthly report, CSV export, and run command"
```

---

### Task 11: OpenAI 兼容 AI 分类（可选）

**Files:**
- Create: `ledger/categorize/ai.py`
- Test: `tests/test_ai.py`

**Interfaces:**
- Produces: `AiConfig(enabled: bool, base_url: str, api_key: str, model: str)`
- Produces: `load_ai_config(config_path: Path, env: Mapping[str, str] | None = None) -> AiConfig`
- Produces: `build_ai_payload(rows: list[TransactionRecord]) -> dict`
- Produces: `AiSuggestion(transaction_id: int, category: str, confidence: float)`
- Produces: `categorize_unknown(store: Store, config: AiConfig, transport: httpx.BaseTransport | None = None) -> list[AiSuggestion]`
- Produces: `generate_narrative(summary: ReportSummary, config: AiConfig, transport=None) -> str | None`

- [ ] **Step 1: Write the failing test**

```python
import httpx
from tests.factories import make_txn
from ledger.categorize.ai import AiConfig, build_ai_payload, categorize_unknown


def test_ai_payload_redacts_sensitive_fields():
    payload = build_ai_payload([make_txn(
        id=1, counterparty="便利店", description="午饭", direction=Direction.OUTFLOW,
        amount_cents=2680, funding_account_tail="5678", occurred_at="2026-11-03T12:00:00",
        external_id="W1",
    )])
    body = str(payload)
    assert "5678" not in body
    assert "2026-11" not in body
    assert "W1" not in body
    assert "便利店" in body


def test_ai_disabled_makes_no_request():
    def handler(request):
        raise AssertionError("should not be called")
    categorize_unknown(store, AiConfig(False, "", "", ""), transport=httpx.MockTransport(handler))
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_ai.py -v`
Expected: FAIL with import error.

- [ ] **Step 3: Implement AI adapter**

POST to `{base_url}/chat/completions` with model and a JSON-only prompt. Batch at most 30 unknown transactions. Payload fields: normalized merchant, description, direction, amount in yuan rounded to integer. Exclude account numbers, card tails, full timestamps, external IDs, and raw rows. Store suggestions in `ai_suggestions`; confidence ≥0.8 updates category with `category_source='ai'`; lower confidence creates a `category` review item. Cache by SHA-256 of normalized merchant+description. If disabled or no key, return `[]` without network. Wire `ledger ai categorize --month`; optionally wire `ledger ai narrative --month` to append a clearly labeled aggregate-only section to `report.md`.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_ai.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add ledger/categorize/ai.py tests/test_ai.py
git commit -m "feat: add optional OpenAI-compatible categorization"
```

---

### Task 12: 真实样例验收、`doctor`、README

**Files:**
- Create: `scripts/accept_samples.py`
- Create: `ledger/doctor.py`
- Create: `README.md`
- Test: `tests/test_doctor.py`

**Interfaces:**
- Produces: `run_doctor(store: Store) -> list[str]`
- Produces: `scripts/accept_samples.py --wechat PATH --alipay PATH --cmb PATH --data-dir TMP`

- [ ] **Step 1: Write the failing test**

```python
from ledger.config import resolve_config
from ledger.doctor import run_doctor
from ledger.store import Store


def test_doctor_reports_empty_database(tmp_path):
    cfg = resolve_config(tmp_path)
    store = Store(cfg.db_path)
    store.migrate()
    problems = run_doctor(store)
    assert any("no imports" in p.lower() for p in problems)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_doctor.py -v`
Expected: FAIL with import error.

- [ ] **Step 3: Implement acceptance script and README**

`accept_samples.py` imports the three real files into a temporary DB, prints per-file parsed counts and validation results, applies matching, and prints the report totals for `--month`. It must never copy the files into the repo. README documents installation (`python -m venv`, `pip install -e .[dev]`), the three input formats, the parser matrix, `ledger run`, `ledger review`, `ledger report`, and AI configuration. Wire `ledger doctor`; it checks schema version, empty imports, orphan transactions, duplicate file hashes, and config permissions.

- [ ] **Step 4: Run acceptance**

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/python scripts/accept_samples.py \
  --wechat "/path/to/wechat.xlsx" \
  --alipay "/path/to/alipay.csv" \
  --cmb "/path/to/cmb.pdf" \
  --month 2026-11 \
  --data-dir /tmp/personal-ledger-accept
```

Expected: WeChat 46 rows with matching summary; Alipay 318 rows with count match and amount-difference explanation; CMB 915 rows with a continuous balance chain (or every remaining break explained); report generated.

- [ ] **Step 5: Run tests and commit**

```bash
pytest -q
git add scripts ledger/doctor.py README.md tests/test_doctor.py
git commit -m "docs: add sample acceptance and usage guide"
```
