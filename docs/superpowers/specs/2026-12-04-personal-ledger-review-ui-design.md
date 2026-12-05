# 个人账本对账界面（第一阶段）设计

日期：2026-12-04
状态：已确认方向（用户确认按原型 A 实现；2026-12-05 追加导入和月报）

## 1. 背景

当前项目只有 CLI。用户在真实使用中已经能导入账单、跑匹配、生成 `review.csv`，但待确认项只能逐条在终端里看 ID 和处理，证据不直观。已用可视化原型确认了界面形态：左侧类型筛选与队列，中间单条证据卡，底部确认/拒绝/稍后；月报是第二个 tab。

本阶段把真实 SQLite 的待确认队列接上，并让确认/拒绝真正写回账本。导入界面和月报在 2026-12-05 追加。

## 2. 目标

- `ledger ui` 启动一个只监听 `127.0.0.1` 的本地服务，浏览器打开对账工作台。
- 默认展示最新有流水的月份，可切换月份。
- 读取真实 `review_items`，按类型筛选，展示涉及的交易、金额、账户尾号、置信度和证据。
- 支持确认、拒绝、稍后（稍后仅本次会话内移到队尾，不落库）。
- 支持分类建议的选择与写回；支持为 `funding` 项指定已有账户。
- 操作后立即返回新的队列、计数和进度，不要求刷新页面。
- 没有账单、没有待确认项、服务错误时都有明确空状态。

## 3. 非目标

- 不做 `report.md` / `transactions.csv` 的界面导出；月报是实时视图。
- 不做账单导入的月报文件生成；导入后更新账本、待确认队列和月报视图。
- 不做匹配类裁决的撤销；现有账本没有可逆的 match group/refund 回滚接口。
- 不做交易明细编辑、批量确认、多用户、云同步、登录。
- 不改 AI 分类、解析器、报表口径。

## 4. 约束

- 默认不联网；服务只绑定 loopback，静态资源全部本地。
- 不新增运行时依赖；使用 Python 标准库 `http.server`。
- 金额仍用整数分；界面只做展示和调用现有 service。
- 真实账单、账号、金额不得进入仓库或测试 fixture。
- 所有 POST 必须为同源 JSON 请求，并带自定义请求头；拒绝跨站表单式写入。
- 代码标识符用英文，用户可见文案用中文。
- 用户未要求提交；实现完成后改动留在工作区，不执行 `git commit`。

## 5. 方案

### 5.1 候选

**A. 标准库 HTTP 服务 + 静态 HTML/CSS/JS（选用）**

`ledger ui` 启动 `ThreadingHTTPServer`，提供 `/api/review` 和确认/拒绝接口，静态文件放在 `ledger/web/`。前端沿用已确认的原型样式，只把示例数据换成 API 数据。优点：零新依赖、启动快、和本地 SQLite 服务层贴合。代价：路由和静态文件服务要自己写；只适合单机单用户。

**B. FastAPI + 前端构建**

接口和类型更规整，但会引入 FastAPI/Uvicorn 以及前端构建链；当前只有一个只读队列和三个动作，收益不足以抵消依赖和启动复杂度。

**C. 终端 TUI**

键盘操作很顺，但会放弃已经确认的证据卡布局和桌面浏览器形态，不符合这次的用户选择。

### 5.2 结构

```text
浏览器
  ↓ fetch
ledger/web/server.py       loopback HTTP、JSON、静态文件、CSRF 检查
  ↓
ledger/web/presenter.py    ReviewItem + TransactionRecord → 前端 view model
  ↓
ledger/matching/review.py  现有 decide / assign_funding
  ↓
ledger/store.py            SQLite
```

每次 API 请求创建并关闭一个 `Store`，避免 SQLite 连接跨线程共享。服务启动时只做一次 `migrate()`。

### 5.3 API

`GET /api/review?month=YYYY-MM`

返回：

```json
{
  "month": "2026-11",
  "months": ["2026-11", "2026-10"],
  "has_transactions": true,
  "processed": 41,
  "total": 50,
  "counts": {"all": 9, "duplicate": 3, "transfer": 2, "refund": 2, "category": 1, "funding": 1},
  "summary": {"income_cents": 1842000, "expense_cents": 983640, "net_cents": 858360},
  "categories": ["餐饮", "交通"],
  "accounts": [{"id": 1, "label": "招商银行 · 储蓄卡尾号 1234"}],
  "items": [
    {
      "id": 18,
      "type": "duplicate",
      "title": "招行与微信可能是同一笔",
      "confidence": 0.83,
      "suggestion": "",
      "summary_amount_cents": 12800,
      "summary_merchant": "全家便利店",
      "subjects": [],
      "evidence": [{"text": "金额一致 ¥128.00", "tone": "neutral"}],
      "connector": "同一笔？",
      "connector_icon": "link-2",
      "verdict": "确认后银行卡这笔排除，渠道这笔保留；本月支出只计一次。"
    }
  ]
}
```

`POST /api/review/{id}/confirm`

```json
{"month": "2026-11", "category": "交通"}
```

`POST /api/review/{id}/reject`

```json
{"month": "2026-11"}
```

`POST /api/review/{id}/funding`

```json
{"month": "2026-11", "account_id": 1}
```

动作成功后返回 `{"ok": true, "payload": <同 GET 的完整 payload>}`，前端直接替换队列，不额外请求。

### 5.4 视图映射

- `duplicate`：银行卡交易在前，渠道交易在后；证据展示金额一致/合计、同卡尾号、时间差、同额候选是否唯一。
- `transfer`：双边展示资金搬运；单边展示“资金去向”说明。
- `refund`：原消费与退款并排；展示原金额、退款金额、时间差、剩余可冲正。部分退款且金额未知时标黄。
- `category`：单笔交易 + 分类 chips；默认选中建议分类，可改；确认时把选择写回交易。
- `funding`：单笔交易 + 已有账户下拉；确认时绑定 `funding_account_id`。没有账户时提示先用 CLI 指定。

### 5.5 安全

- 只绑定 `127.0.0.1`。
- POST 要求 `Content-Type: application/json`、`X-Ledger-UI: 1`；若带 `Origin`，只允许当前 loopback 端口。
- 响应加 `Content-Security-Policy`、`X-Content-Type-Options: nosniff`、`X-Frame-Options: DENY`。
- 不读取远程资源，不使用 CDN；图标本地内联。

### 5.6 明确不做

- `report.md` / CSV 文件导出按钮（需要文件时用 CLI）。
- 匹配类裁决撤销（需要新的回滚语义）。
- 批量确认/拒绝（导入支持多文件，但不做批量裁决）。

### 5.7 追加：界面导入（2026-12-05）

左侧队列头增加“导入”入口，空账本页也提供“导入账单”。点击后打开原生 dialog，支持拖拽或多选 `.xlsx` / `.csv` / `.pdf`。

- `POST /api/import` 使用 `application/octet-stream` 单文件上传；文件名放在 `X-Ledger-Filename`。
- 服务端把文件写入 `0700` 临时目录，调用现有 `import_file`，再通过共享的 `pipeline.run_matching` 运行匹配；返回导入结果和最新月份的完整 payload。
- 临时文件在请求结束时删除；单文件上限 40MB；不支持加密 ZIP，前端提示先解压。
- 多个文件按顺序上传；每导入一个文件就写回 SQLite，最后一个 payload 用来刷新队列。导入完成后自动切到最新有流水的月份。
- “允许汇总不一致”对应 `X-Ledger-Allow-Mismatch: 1`，只建议用于已知口径差异。
- 导入更新账本、待确认队列和月报视图，不生成 `report.md`。

### 5.8 追加：月报 tab（2026-12-05）

月报不再占位，直接复用 `report.build_summary` 的数据：

- `build_review_payload` 同时返回 `report`：本月收支、净结余、退款冲正、内部搬运、计入统计笔数、支出/收入分类、支出最高商户，以及该月相关导入的 warnings。
- 月报 tab 按当前账期渲染；有待确认项时显示“月报数字可能变化”和“去处理”，没有待确认但有告警时提示数据质量。
- 成功导入后自动关闭导入 dialog 并切到月报 tab；失败时保留导入结果，方便看到具体 warnings。
- 界面月报是实时视图，不写 `report.md` / `transactions.csv`；需要文件时继续用 `ledger report`。
- payload 带 `features: ["review", "import", "report"]`；如果界面检测到没有 `report` 的旧 payload，会提示先停止并重新打开 app。

### 5.9 追加：build 指纹与旧服务自动重启（2026-12-05）

后台服务复用导致过一个真实问题：app 还在用旧进程，静态界面已经更新，调用新接口时 404。规避方式是版本握手：

- `ledger/web/build.py` 对 `ledger/**/*.py`、`rules.toml`、`ledger/web/*` 和 `pyproject.toml` 做 SHA-256，取短指纹作为 `build_id`。
- `GET /api/health` 返回 `build_id`、`features` 和当前服务 `pid`。
- app/启动脚本启动前先请求 `/api/health`；`build_id` 相同则复用，不同则停止旧进程并启动当前代码。没有 `/api/health` 的旧服务按 legacy 处理，也自动重启。
- 界面兜底：payload 没有 `features`/`report` 时提示旧服务；导入 404 时提示先停止并重新打开 app。
- 手动 `ledger ui` 仍是开发入口；开发者改代码后需要自己重启。

## 6. 验收

- `pytest -q` 全绿。
- `ledger ui --data-dir <临时目录> --no-open` 能启动并返回对账页。
- 用临时 SQLite 造出真实 `review_items`，GET 返回正确月份、计数和证据；POST confirm/reject 后数据库状态与 payload 一致。
- 浏览器中排队列、筛选、确认/拒绝、分类选择、出资账户、空状态和错误状态可用。
