# Personal Ledger Core

本地优先的个人流水对账内核：导入微信个人对账 XLSX、支付宝 CSV、招商银行储蓄卡 / 信用卡 PDF，统一成交易模型，跨来源去重，识别内部搬运和退款，规则分类，输出月报。

第一版核心仍然是 CLI；另提供一个本地对账工作台 `ledger ui`，用于查看待确认项并逐条确认/拒绝。解析、匹配、分类、报表都放在可复用的 service 模块里。

## 安装

```bash
python3.12 -m venv .venv
.venv/bin/pip install -e ".[dev]"
```

## 使用

```bash
ledger init
ledger run ~/statements/2026-11 --month 2026-11
ledger report --month 2026-11
ledger review list --month 2026-11
ledger review confirm 1
ledger review assign-funding 1 --kind bank_card --institution 招商银行 --tail 1234
ledger categorize list --month 2026-11
ledger categorize set 123 餐饮
ledger ui
ledger doctor
```

`ledger run` 会在 `~/.personal-ledger/reports/2026-11/` 生成：

- `report.md`
- `transactions.csv`
- `review.csv`
- `import-log.json`

`transactions.csv` 导出全部规范化交易；用 `in_period=true` 且 `included_in_stats=true` 过滤后，按 `stats_bucket` 汇总 `effective_amount_cents`，应等于报告的总收入/总支出。

## 对账界面

```bash
ledger ui
```

启动一个只监听 `127.0.0.1` 的本地服务，默认打开 `http://127.0.0.1:8765/`。界面读取 `~/.personal-ledger/ledger.db`，按月份展示真实 `review_items`：

- 左侧按类型筛选：疑似重复、内部搬运、退款冲正、分类建议、出资账户。
- 0 元交易默认不进入队列，也不计入月报；点筛选里的“0 元”可以查看被隐藏的待确认项，「规则」tab 会列出本月全部 0 元交易，方便核对是否误伤真实支出。
- 中间是单条证据卡，支持确认、拒绝、稍后；确认/拒绝直接写回 SQLite。
- 分类建议可以改选分类后确认；出资账户只能选择账本里已有的账户。
- “稍后”只把该项移到本次会话的队尾，不落库。
- 左侧“导入”按钮可以把微信 XLSX、支付宝 CSV、招行储蓄卡 / 信用卡 PDF 直接拖进界面，导入后自动匹配并刷新待确认队列。
- 月报 tab 按当前账期生成支出/收入分类、支出最高商户、内部搬运和退款冲正；有未确认项时会提示数字可能变化。
- 「规则」tab 可以把同一类型、同一机构、同一卡尾号的不同账户后缀归并到一个主账户；先预览会移动多少笔、多少金额，再创建规则。规则会在每次匹配前自动应用，之后导入的新变体也会自动归并。

可用参数：

```bash
ledger ui --data-dir /path/to/ledger-home --port 8877 --no-open
```

界面不联网，不使用 CDN；关闭终端里的服务即可停止。

导入账单时：

- 支持一次选多个 `.xlsx` / `.csv` / `.pdf`，单个文件上限 40MB。
- 微信/支付宝的加密 ZIP 需要先解压；界面不处理 ZIP。
- 导入后会自动运行匹配并切到月报 tab；界面不写 `report.md`，需要文件时继续用 `ledger report`。
- 上传文件只用于本次导入，导入结束即删除临时文件；“允许汇总不一致”只建议在已知口径差异时使用。
- 导入完成后会自动切到最新有流水的月份。

### 月报

月报 tab 实时读取当前账期：

- 本月支出/收入、净结余、退款冲正、内部搬运和计入统计笔数。
- 0 元交易不计入收支和分类汇总；需要核对时去「规则」tab 看完整列表。
- 支出分类、收入分类、支出最高商户。
- 数据质量里的导入告警。
- 还有待确认项时显示“月报数字可能变化”，可以直接点“去处理”回对账队列。
- 导入成功后自动切到月报 tab；界面不自动写 `report.md`，需要文件时用 `ledger report`。

### 一键打开

在 Finder 里双击 `scripts/open-ledger-ui.command`：

- 如果已经生成 `个人账本.app`，直接打开 app；
- 否则在后台启动服务并打开浏览器；
- 服务在后台运行，用 `停止个人账本.app` 或 `scripts/stop-ledger-ui-bg.sh` 停止。

可以把该文件拖到 Dock，或在 Raycast 里给它建一个 Open 快捷键。macOS 首次打开 `.command` 若被拦截，右键选择“打开”。

### macOS App

已生成到 `~/Applications`：

- `个人账本.app`：双击启动或打开浏览器，服务在后台运行，不显示终端。
- `停止个人账本.app`：停止后台服务。

把 `个人账本.app` 拖到 Dock 即可一键打开。启动日志在 `~/.personal-ledger/ui.log`，后台进程的 PID/端口记录在 `~/.personal-ledger/ui.pid` 和 `ui.port`。

启动器会请求本地 `/api/health`，对比后台服务和当前代码的 build 指纹。代码更新后重新打开 app，如果后台还是旧版本，会自动停掉旧进程并启动新版；不会出现界面是新的、API 是旧的情况。手动 `ledger ui` 启动的服务仍需自己停止/重启。

如果仓库移动或启动脚本有更新，重新生成：

```bash
scripts/build-ledger-app.sh
```

构建脚本只使用 macOS 自带的 `swift`、`osacompile`、`sips`、`iconutil`；生成的 app 是本地 ad-hoc 签名，不会上传任何内容。

## 第一版输入

| 平台 | 第一版格式 | 后续格式 |
|---|---|---|
| 微信 | “用于个人对账”的 XLSX | CSV、证明材料 PDF |
| 支付宝 | 个人对账 CSV（GB18030/GBK/UTF-8） | XLSX、证明材料 PDF |
| 招行 | 储蓄卡 PDF、信用卡对账单 PDF | 储蓄卡 CSV、其他信用卡版式 |

解析器按 `platform × format × layout` 注册。新增格式只需要增加 parser 和 fixture，不改匹配、分类、报表。

招行信用卡对账单目前支持“个人消费卡账户”版式：按交易明细读取交易日、记账日、摘要、人民币金额和卡号末四位；消费/费用计支出，退款按退款处理，还款记为内部搬运。信用卡消费会参与和微信/支付宝流水的跨来源去重。其他银行或其他信用卡版式仍需要新增 layout。

PDF 版式兼容策略：信用卡解析优先读表头并按列名别名映射，不依赖固定列顺序；`交易摘要/交易描述`、`卡号末四位/卡号后四位` 这类措辞小改仍可解析。表头顺序或列数变化会写入 warning；真正无法解析时会明确报“未识别的信用卡对账单版式”，不会静默导入半份数据。新增版式只需增加 parser + fixture。银行如果同时提供 CSV，优先用 CSV，PDF 始终是版式耦合格式。

## 校验口径

- 微信：笔数、收入、支出、中性交易必须与页头汇总一致，否则该文件不导入。
- 支付宝：笔数硬校验；页头金额是净额口径，直接求和差异会作为告警写入报告。
- 招行 PDF：没有页头汇总，使用余额链校验；文本层页面用行解析兜底。
- 状态型“已退款”但没有独立退款行：生成 `refund_adjustment` 负向交易；部分退款因金额未知会进入 `review.csv`。

## AI（可选）

默认关闭，不需要 AI 也能完成导入、去重、分类和报表。最直接的方式是写进 `~/.personal-ledger/config.toml`：

```toml
[ai]
enabled = true
base_url = "https://api.openai.com/v1"
model = "your-model"
api_key = "sk-..."
```

配置文件权限保持 `0600`；`ledger init` 和 app 启动时会确保这一点。不要把 `config.toml` 提交到仓库。

key 的读取顺序是：

1. `LEDGER_AI_API_KEY` 环境变量；
2. macOS Keychain（`personal-ledger.ai`）；
3. `config.toml` 的 `[ai].api_key`。

你现在没有配置 Keychain，所以 `config.toml` 里的 key 会直接生效。`ledger ai key status` 会显示 key 来源；如果以后同时配置了 Keychain，Keychain 会优先于 config.toml，`ledger ai key clear` 可以删除 Keychain 项。

可选：如果不想把 key 明文放进 config，再用 Keychain：

```bash
ledger ai key set
ledger ai key status
```

CLI 临时使用可以只设环境变量：

```bash
export LEDGER_AI_API_KEY="..."
ledger ai categorize --month 2026-11
ledger ai narrative --month 2026-11
```

注意：从 Finder 打开的 `个人账本.app` **不会继承 `.zshrc` 里的环境变量**；app 或后续界面 AI 请用 config.toml 或 Keychain。

AI 分类只发送规范化商户、商品说明、方向和取整金额；不发送账号、卡尾号、交易号或完整时间。AI 低置信度结果进入 `review.csv`。

## 隐私

- 数据默认只存在 `~/.personal-ledger/ledger.db`。
- 配置文件权限为 `0600`。
- 除显式执行 `ledger ai ...` 外不联网。
- `.gitignore` 阻止 `*.pdf`、`*.csv`、`*.xlsx`、`*.db` 和真实报告进入版本库。

## 当前限制

- 跨来源的同一笔退款、连续多次部分退款采用持久化退款账本和保守匹配；拿不准的会留在 `review.csv`，不会静默冲正。
- 无法识别支付方式的渠道行会进入 `funding` 待确认项，用 `ledger review assign-funding` 指定资金账户。
- 招行 PDF 已支持储蓄卡流水和“个人消费卡账户”信用卡对账单；其他信用卡版式按新 layout 增加。
- 旧版本数据库不会自动重建派生匹配结果；升级后建议重新导入/重跑一次。
- 界面暂不支持撤销匹配类裁决；确认后如需反悔，需要后续补可逆的 match group/refund 回滚。
- 界面暂不支持新建出资账户；没有可选账户时，先用 `ledger review assign-funding` 指定。
- 出资账户归并只允许有卡尾号的账户，按“类型 + 机构 + 尾号”归组；没有尾号的余额、理财账户不会被合并。删除归并规则只停止后续匹配，不回滚已经移动的交易。
- 界面月报是实时视图，不自动写 `report.md` / `transactions.csv`；需要文件时用 `ledger report`。

## 开发

```bash
.venv/bin/pytest -q
.venv/bin/python scripts/accept_samples.py \
  --wechat /path/to/wechat.xlsx \
  --alipay /path/to/alipay.csv \
  --cmb /path/to/cmb.pdf \
  --month 2026-11 \
  --data-dir /tmp/personal-ledger-accept
```

真实账单只在本机验收，不复制进仓库。
