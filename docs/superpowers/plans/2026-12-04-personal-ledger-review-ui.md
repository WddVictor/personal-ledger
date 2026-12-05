# 个人账本对账界面（第一阶段）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 用 `ledger ui` 启动本地对账工作台，读取真实 SQLite 待确认队列，并让确认/拒绝/分类/出资账户操作写回账本。

**Architecture:** 标准库 `ThreadingHTTPServer` 提供 loopback JSON API 和静态文件；`ledger/web/presenter.py` 把 `ReviewItem` 与交易转成前端 view model；动作复用 `matching.review` 的 `decide` 与 `assign_funding`。前端沿用已确认的原型，只把示例数据替换为 API 数据。

**Tech Stack:** Python 3.12、SQLite、标准库 `http.server`、原生 HTML/CSS/JS、pytest。

**Spec:** `docs/superpowers/specs/2026-12-04-personal-ledger-review-ui-design.md`

## Global Constraints

- 只绑定 `127.0.0.1`；不联网、不使用 CDN；图标本地内联。
- 不新增运行时依赖。
- 金额用整数分；不在前端做金额运算，只做格式化。
- POST 只接受同源 JSON，并要求 `X-Ledger-UI: 1`。
- 真实账单、账号、金额不得进入仓库或测试 fixture。
- 用户未要求提交；不执行 `git commit`，改动留在工作区。
- 月报、导入、匹配裁决撤销不在本阶段。

## Review Focus

1. 没有账单或没有待确认项时，界面不能显示假数据或空白卡；要给出可执行的下一步。
2. `funding` 项没有可选账户时，不能把确认按钮做成无效点击；要明确提示用 CLI 指定。
3. 分类项必须使用用户当前选中的分类，而不是永远使用 AI 建议。
4. 月份切换后，计数、进度、证据和操作都必须基于该月，不能残留上个月状态。
5. 动作失败（review 已处理、交易缺失、端口/服务错误）要显示错误并重新拉取，而不是静默吞掉。

---

### Task 1: 真实队列 view model

**Files:**
- Create: `ledger/web/__init__.py`
- Create: `ledger/web/presenter.py`
- Test: `tests/test_review_ui_payload.py`

**Interfaces:**
- Consumes: `Store.get_transaction(id)`, `list_review_items(store, month)`, `build_summary(...)`, `RefundLedger.remaining(id)`.
- Produces: `build_review_payload(store: Store, month: str | None = None) -> dict`.
- Produces: `list_months(store: Store) -> list[str]`.

- [ ] **Step 1: Write the failing test**

```python
def test_payload_presents_duplicate_item_and_month_counts(store):
    bank_id = insert_txn(store, make_txn(id=1, platform=Platform.CMB, amount_cents=12800,
                                         occurred_at="2026-11-03T18:42:00",
                                         counterparty="财付通-全家便利店"))
    channel_id = insert_txn(store, make_txn(id=2, platform=Platform.WECHAT, amount_cents=12800,
                                            occurred_at="2026-11-03T18:41:00",
                                            counterparty="全家便利店"))
    create_review_item(store, "duplicate", [bank_id, channel_id], "confirm or reject",
                       confidence=0.83, evidence={"amount": "exact", "unique": True})

    payload = build_review_payload(store, "2026-11")

    assert payload["month"] == "2026-11"
    assert payload["counts"]["duplicate"] == 1
    assert payload["items"][0]["type"] == "duplicate"
    assert payload["items"][0]["title"] == "招行与微信可能是同一笔"
    assert payload["items"][0]["subjects"][0]["platform"] == "cmb"
    assert any("金额一致" in chip["text"] for chip in payload["items"][0]["evidence"])
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_review_ui_payload.py::test_payload_presents_duplicate_item_and_month_counts -v`
Expected: FAIL because `ledger.web.presenter` does not exist.

- [ ] **Step 3: Implement `build_review_payload`**

- `list_months` queries `DISTINCT substr(occurred_at,1,7)`.
- Resolve the requested month or latest month.
- Count confirmed/rejected review items in that month for `processed`; open items come from `list_review_items`.
- Build `summary` with `build_summary`.
- Present known types `duplicate/transfer/refund/category/funding`; unknown types are skipped.
- Each item includes `id`, `type`, `title`, `confidence`, `suggestion`, `summary_amount_cents`, `summary_merchant`, `subjects`, `evidence`, `connector`, `connector_icon`, `verdict`, optional `side_note`.

- [ ] **Step 4: Add tests for month filtering and processed count**

```python
def test_payload_filters_by_month(store):
    ...
    payload = build_review_payload(store, "2026-10")
    assert payload["counts"]["all"] == 0
    assert "2026-10" in payload["months"]

def test_payload_counts_confirmed_item_as_processed(store):
    item_id = ...
    decide(store, item_id, "confirm")
    payload = build_review_payload(store, "2026-11")
    assert payload["processed"] == 1
    assert payload["items"] == []
```

- [ ] **Step 5: Run tests**

Run: `pytest tests/test_review_ui_payload.py -q`
Expected: PASS.

---

### Task 2: 分类覆盖与已有账户绑定

**Files:**
- Modify: `ledger/matching/review.py`
- Test: `tests/test_refunds_review.py`

**Interfaces:**
- Produces: `decide(store, review_id, action, reason="", category: str | None = None) -> None`.
- Produces: `assign_funding_account(store, review_id, account_id: int) -> None`.

- [ ] **Step 1: Write failing tests**

```python
def test_category_confirm_uses_explicit_category(store):
    txn_id = insert_txn(store, make_txn(id=1, counterparty="美团外卖"))
    item_id = create_review_item(store, "category", [txn_id], suggestion="餐饮")
    decide(store, item_id, "confirm", category="交通")
    assert store.get_transaction(txn_id).category_id == "交通"

def test_assign_funding_account_uses_existing_account(store):
    account_id = store.get_or_create_account(
        AccountRef(AccountKind.BANK_CARD, institution="招商银行", tail="1234")
    )
    txn_id = insert_txn(store, make_txn(id=1, counterparty="未知支付方式"))
    item_id = create_review_item(store, "funding", [txn_id], suggestion="assign")
    assign_funding_account(store, item_id, account_id)
    assert store.get_transaction(txn_id).funding_account_kind == "bank_card"
    assert store.get_review_item(item_id).status == "confirmed"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_refunds_review.py::test_category_confirm_uses_explicit_category tests/test_refunds_review.py::test_assign_funding_account_uses_existing_account -v`
Expected: FAIL because the optional argument/function does not exist.

- [ ] **Step 3: Implement**

- `decide` uses `category or item.suggestion` for category items.
- `assign_funding_account` validates the review type/subject and the account row, updates `funding_account_id`, marks the review confirmed, and records `assign_funding` with `funding_account_id=<id>`.
- Keep `assign_funding` behavior unchanged for CLI.

- [ ] **Step 4: Run tests**

Run: `pytest tests/test_refunds_review.py -q`
Expected: PASS.

---

### Task 3: 本地 HTTP 服务与 `ledger ui`

**Files:**
- Create: `ledger/web/server.py`
- Modify: `ledger/cli.py`
- Modify: `pyproject.toml`
- Test: `tests/test_review_ui_server.py`

**Interfaces:**
- Produces: `make_server(config: AppConfig, port: int = 8765) -> ThreadingHTTPServer`.
- Produces: `serve(config: AppConfig, port: int = 8765, open_browser: bool = True) -> int`.
- CLI: `ledger ui [--port N] [--no-open] [--data-dir PATH]`.

- [ ] **Step 1: Write failing API test**

```python
def test_get_review_and_confirm_over_http(tmp_path, store):
    ...
    server = make_server(config, port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    with urlopen(base + "/api/review?month=2026-11") as response:
        payload = json.load(response)
    assert payload["items"][0]["type"] == "category"
    request = Request(
        base + f"/api/review/{item_id}/confirm",
        data=json.dumps({"month": "2026-11", "category": "交通"}).encode(),
        headers={"Content-Type": "application/json", "X-Ledger-UI": "1"},
        method="POST",
    )
    with urlopen(request) as response:
        result = json.load(response)
    assert result["ok"] is True
    server.shutdown()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_review_ui_server.py -v`
Expected: FAIL because `ledger.web.server` does not exist.

- [ ] **Step 3: Implement server**

- `GET /` and `/app.css`, `/app.js`, `/icons.js` serve from `ledger/web/`.
- `GET /api/review` returns `build_review_payload`.
- `POST /api/review/{id}/confirm|reject|funding` validates JSON/header/origin, calls `decide`/`assign_funding_account`, then returns `{"ok": true, "payload": ...}`.
- Per-request `Store`; no shared SQLite connection.
- Add security headers.

- [ ] **Step 4: Wire CLI**

- Add `ui` subcommand with `--port` (default 8765) and `--no-open`.
- `ledger ui` resolves config, ensures/migrates DB, starts server, prints URL, optionally opens browser.

- [ ] **Step 5: Package data**

- Add `web/*.html`, `web/*.css`, `web/*.js` to `[tool.setuptools.package-data]`.

- [ ] **Step 6: Run tests**

Run: `pytest tests/test_review_ui_server.py -q`
Expected: PASS, including a POST without `X-Ledger-UI` returning 403.

---

### Task 4: 前端接上 API

**Files:**
- Create: `ledger/web/index.html`
- Create: `ledger/web/app.css`
- Create: `ledger/web/icons.js`
- Create: `ledger/web/app.js`

**Interfaces:**
- Consumes: `GET /api/review?month=...`, POST endpoints above.
- Produces: month select, type filters, queue, evidence card, actions, loading/empty/error states, report placeholder.

- [ ] **Step 1: Build static shell**

- Reuse the approved prototype shell and CSS.
- App bar: brand, 对账/月报 tabs, month `<select>`, 未联网.
- Context bar: real income/expense/net/pending IDs + progress IDs.
- Rail: filters and queue containers.
- Center: card wrap + recent line.
- Toast: status message, no undo.
- Report tab: placeholder only.

- [ ] **Step 2: Add local icons**

- Inline SVG symbol map for the prototype icons; provide a `window.lucide.createIcons` shim so the prototype markup can keep using `data-lucide`.

- [ ] **Step 3: Wire data and actions**

- Initial `load(null)`; month change reloads.
- Render filters/counts/queue/card from payload.
- Confirm/reject POST with `X-Ledger-UI: 1`; replace state with returned payload.
- Category POST includes selected category; funding POST includes `account_id`.
- Skip moves item to queue end locally only.
- Errors show a toast and reload; empty states explain the CLI next step.

- [ ] **Step 4: Verify in browser**

- Start `ledger ui --data-dir <temp> --no-open --port <free>`.
- Use a temp DB with seeded review items.
- Check month switch, duplicate confirm, category override, funding select, reject, empty state, narrow width, dark mode.

---

### Task 5: 文档与全量验证

**Files:**
- Modify: `README.md`

- [ ] **Step 1: Document `ledger ui`**

- Add usage, scope, local-only behavior, and current limits (月报/撤销/导入仍后续).

- [ ] **Step 2: Run full suite**

Run: `pytest -q`
Expected: PASS.

- [ ] **Step 3: Smoke test**

Run: `ledger ui --data-dir <temp> --no-open --port <free>`
Expected: prints a loopback URL; GET `/api/review` returns JSON; Ctrl+C exits cleanly.

### Task 6: 界面导入（2026-12-05 追加）

**Files:**
- Create: `ledger/pipeline.py`
- Modify: `ledger/cli.py`
- Modify: `ledger/web/server.py`
- Modify: `ledger/web/index.html`
- Modify: `ledger/web/app.css`
- Modify: `ledger/web/app.js`
- Test: `tests/test_review_ui_server.py`

**Interfaces:**
- Produces: `POST /api/import` with `application/octet-stream`, `X-Ledger-Filename`, optional `X-Ledger-Allow-Mismatch`.
- Produces: `run_matching(store)` shared by CLI and web.

- [x] 抽出共享匹配流程 `ledger/pipeline.py:run_matching`，CLI 改为调用它。
- [x] 服务端接收单文件上传，写入 0700 临时目录，导入后删除；校验后缀、40MB 上限和 CSRF 头。
- [x] 导入成功后运行匹配并返回最新月份 payload；失败文件返回明细，不吞掉 warnings。
- [x] 队列头增加“导入”入口；空账本页增加“导入账单”按钮；原生 dialog 支持拖拽/多选、逐文件结果和“允许汇总不一致”。
- [x] 导入完成后刷新队列并切到最新月份；不生成月报。
- [x] API 测试覆盖正常导入、未知后缀、缺少 UI 头和 allow-mismatch。

### Task 7: 月报 tab（2026-12-05 追加）

**Files:**
- Modify: `ledger/web/presenter.py`
- Modify: `ledger/web/index.html`
- Modify: `ledger/web/app.css`
- Modify: `ledger/web/app.js`
- Test: `tests/test_review_ui_payload.py`

- [x] `build_review_payload` 增加 `report`：收支、净结余、退款、内部搬运、分类、最高商户、导入 warnings。
- [x] 月报 tab 渲染实时报告；待确认项提示“数字可能变化”，可直接去处理；无待确认但有告警时提示数据质量。
- [x] 成功导入后关闭 dialog 并自动切到月报 tab；失败时保留导入结果。
- [x] 旧服务检测：没有 `features`/`report` 的 payload 提示先停止并重新打开 app；导入 404 映射为旧服务提示。
- [x] 测试覆盖 report 汇总、分类和导入 warnings。

### Task 8: 旧服务版本守卫（2026-12-05 追加）

**Files:**
- Create: `ledger/web/build.py`
- Modify: `ledger/web/server.py`
- Modify: `scripts/start-ledger-ui-bg.sh`
- Modify: `scripts/open-ledger-ui.command`
- Test: `tests/test_review_ui_server.py`

- [x] 对 ledger 代码、规则、web 资源和 pyproject 生成短 `build_id`。
- [x] `/api/health` 返回 `build_id`、`features`、`pid`；测试覆盖。
- [x] 启动脚本对比 build_id：相同复用，不同或没有 health 的旧服务自动停止并启动新版。
- [x] `.command` 优先打开 app，让点击入口走同一套版本检查。
- [x] 前端保留旧服务/404 兜底提示。
- [x] 用 legacy server 和 build probe 实测了两种自动重启路径。

### Task 9: 0 元过滤与出资账户归并规则（2026-12-05 追加）

**Files:**
- Create: `ledger/funding_rules.py`
- Modify: `ledger/report.py`
- Modify: `ledger/store.py`
- Modify: `ledger/pipeline.py`
- Modify: `ledger/web/presenter.py`
- Modify: `ledger/web/server.py`
- Modify: `ledger/web/index.html`
- Modify: `ledger/web/app.css`
- Modify: `ledger/web/app.js`
- Test: `tests/test_funding_rules.py`
- Test: `tests/test_review_ui_payload.py`
- Test: `tests/test_review_ui_server.py`

- [x] 月报汇总排除 0 元交易；review item 标记 `zero`，payload 带 `zero_transactions` / `zero_count`。
- [x] 对账队列默认隐藏 0 元项，增加“0 元”筛选；全部为 0 元时给出查看入口。
- [x] 新增「规则」tab：列出本月全部 0 元交易、账户分组、预览、创建规则和规则列表。
- [x] 归并按“类型 + 机构 + 尾号”匹配；只有带尾号的账户可以归并，主账户必须来自所选账户。
- [x] 规则在 `run_matching` 最前面应用；删除规则只停止后续归并，不回滚历史移动。
- [x] 测试覆盖 0 元 payload、预览、创建、删除、未来变体自动归并和无尾号拒绝。

## Execution status

- 2026-12-05：Task 1–9 已实现。
- `pytest -q`：92 passed。
- 用临时 SQLite 实测：重复确认、分类改选、出资账户绑定、月份切换、月报 tab、736 宽度、深色模式均通过。
- 浏览器实测导入：上传支付宝 CSV 后自动匹配、刷新摘要和月份；结果卡显示“解析 1 笔 · 新增 1 笔”。
- 浏览器实测月报：导入成功自动切到月报，显示支出分类、最高商户、内部搬运；有待确认项时显示“去处理”。
- 启动器实测：旧服务无 health 时自动重启；build 指纹不一致时自动重启；build 一致时复用同一 PID。
- 追加 `cmb/pdf/credit`：表头别名 + 列映射 + 文本兜底；真实招行个人消费卡对账单解析 170 笔、0 warnings；临时库导入 170 笔，生成 2 条退款 review。
- 追加 AI key 管理：`ledger ai key set/status/clear` 使用 macOS Keychain；读取顺序 env > Keychain > config.toml。
- 追加无终端 macOS 启动器：`scripts/build-ledger-app.sh` 生成 `~/Applications/个人账本.app` 与 `~/Applications/停止个人账本.app`；已用临时数据目录验证启动/复用/停止。
- 真实 2026-11 数据实测：队列 24 项中 14 项为 0 元，默认隐藏后显示 10 项；规则页列出 58 笔 0 元交易；招行尾号 9995 的 5 个账户变体预览移动 25 笔、¥284.77。
- 临时 SQLite 副本实测创建归并规则：169 笔归到主账户，规则列表显示 1 条；真实账本未写入测试规则。
- 按用户要求未执行 `git commit`，改动保留在工作区。
