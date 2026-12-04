# Personal Ledger Core

本地优先的个人流水对账内核：导入微信个人对账 XLSX、支付宝 CSV、招商银行储蓄卡 PDF，统一成交易模型，跨来源去重，识别内部搬运和退款，规则分类，输出月报。

第一版没有界面，CLI 只是薄层；解析、匹配、分类、报表都放在可复用的 service 模块里，后续可以接本地 FastAPI + PWA。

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
ledger doctor
```

`ledger run` 会在 `~/.personal-ledger/reports/2026-11/` 生成：

- `report.md`
- `transactions.csv`
- `review.csv`
- `import-log.json`

`transactions.csv` 导出全部规范化交易；用 `in_period=true` 且 `included_in_stats=true` 过滤后，按 `stats_bucket` 汇总 `effective_amount_cents`，应等于报告的总收入/总支出。

## 第一版输入

| 平台 | 第一版格式 | 后续格式 |
|---|---|---|
| 微信 | “用于个人对账”的 XLSX | CSV、证明材料 PDF |
| 支付宝 | 个人对账 CSV（GB18030/GBK/UTF-8） | XLSX、证明材料 PDF |
| 招行 | 储蓄卡 PDF | 储蓄卡 CSV、信用卡 PDF |

解析器按 `platform × format × layout` 注册。新增格式只需要增加 parser 和 fixture，不改匹配、分类、报表。

## 校验口径

- 微信：笔数、收入、支出、中性交易必须与页头汇总一致，否则该文件不导入。
- 支付宝：笔数硬校验；页头金额是净额口径，直接求和差异会作为告警写入报告。
- 招行 PDF：没有页头汇总，使用余额链校验；文本层页面用行解析兜底。
- 状态型“已退款”但没有独立退款行：生成 `refund_adjustment` 负向交易；部分退款因金额未知会进入 `review.csv`。

## AI（可选）

默认关闭，不需要 AI 也能完成导入、去重、分类和报表。启用时编辑 `~/.personal-ledger/config.toml`：

```toml
[ai]
enabled = true
base_url = "https://api.openai.com/v1"
model = "your-model"
```

API Key 优先读环境变量：

```bash
export LEDGER_AI_API_KEY="..."
ledger ai categorize --month 2026-11
ledger ai narrative --month 2026-11
```

AI 分类只发送规范化商户、商品说明、方向和取整金额；不发送账号、卡尾号、交易号或完整时间。AI 低置信度结果进入 `review.csv`。

## 隐私

- 数据默认只存在 `~/.personal-ledger/ledger.db`。
- 配置文件权限为 `0600`。
- 除显式执行 `ledger ai ...` 外不联网。
- `.gitignore` 阻止 `*.pdf`、`*.csv`、`*.xlsx`、`*.db` 和真实报告进入版本库。

## 当前限制

- 跨来源的同一笔退款、连续多次部分退款采用持久化退款账本和保守匹配；拿不准的会留在 `review.csv`，不会静默冲正。
- 无法识别支付方式的渠道行会进入 `funding` 待确认项，用 `ledger review assign-funding` 指定资金账户。
- 招行 PDF 第一版只支持储蓄卡；信用卡 PDF 是后续 layout。
- 旧版本数据库不会自动重建派生匹配结果；升级后建议重新导入/重跑一次。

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
