from __future__ import annotations

import argparse
import calendar
import json
import os
from datetime import date
from pathlib import Path

from .categorize.rules import set_manual_category
from .categorize.ai import (
    KEYCHAIN_SERVICE,
    categorize_unknown,
    generate_narrative,
    keychain_clear,
    keychain_get,
    keychain_set,
    load_ai_config,
)
from .config import ensure_config, resolve_config
from .doctor import run_doctor
from .export import export_review, export_transactions
from .importer import ImportOutcome, import_file
from .matching.review import assign_funding, decide, list_review_items
from .models import AccountKind
from .pipeline import run_matching
from .report import build_summary, write_report
from .store import Store


SUPPORTED_SUFFIXES = {".xlsx", ".csv", ".pdf"}


def _common() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--data-dir", type=Path, default=None)
    return parser


def build_parser() -> argparse.ArgumentParser:
    common = _common()
    parser = argparse.ArgumentParser(prog="ledger")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init", parents=[common], help="初始化本地账本")

    imp = sub.add_parser("import", parents=[common], help="导入账单文件")
    imp.add_argument("paths", nargs="+", type=Path)
    imp.add_argument("--allow-mismatch", action="store_true")

    run = sub.add_parser("run", parents=[common], help="导入、匹配并生成月报")
    run.add_argument("path", type=Path)
    run.add_argument("--month", default=None)
    run.add_argument("--out", type=Path, default=None)

    report = sub.add_parser("report", parents=[common], help="生成报表")
    report.add_argument("--month", default=None)
    report.add_argument("--from", dest="from_date", default=None)
    report.add_argument("--to", dest="to_date", default=None)
    report.add_argument("--out", type=Path, default=None)

    review = sub.add_parser("review", parents=[common], help="查看或裁决待确认项")
    review.add_argument(
        "action",
        choices=["list", "confirm", "reject", "assign-funding"],
        nargs="?",
        default="list",
    )
    review.add_argument("review_id", type=int, nargs="?")
    review.add_argument("--month", default=None)
    review.add_argument("--reason", default="")
    review.add_argument("--kind", choices=[kind.value for kind in AccountKind], default=None)
    review.add_argument("--institution", default="")
    review.add_argument("--tail", default="")
    review.add_argument("--name", default="")

    categorize = sub.add_parser("categorize", parents=[common], help="分类")
    categorize.add_argument("action", choices=["set", "list"])
    categorize.add_argument("transaction_id", type=int, nargs="?")
    categorize.add_argument("category", nargs="?")
    categorize.add_argument("--month", default=None)

    ai = sub.add_parser("ai", parents=[common], help="可选 AI 分类/解读/key 管理")
    ai.add_argument("action", choices=["categorize", "narrative", "key"])
    ai.add_argument("key_action", choices=["set", "status", "clear"], nargs="?")
    ai.add_argument("--month", default=None)
    ai.add_argument("--yes", action="store_true")

    ui = sub.add_parser("ui", parents=[common], help="打开本地对账界面")
    ui.add_argument("--port", type=int, default=8765)
    ui.add_argument("--no-open", action="store_true")

    sub.add_parser("doctor", parents=[common], help="检查本地账本")
    return parser


def _month_range(month: str) -> tuple[date, date]:
    start = date.fromisoformat(f"{month}-01")
    last = calendar.monthrange(start.year, start.month)[1]
    return start, date(start.year, start.month, last)


def _range(args) -> tuple[date, date]:
    if getattr(args, "from_date", None) and getattr(args, "to_date", None):
        return date.fromisoformat(args.from_date), date.fromisoformat(args.to_date)
    if getattr(args, "month", None):
        return _month_range(args.month)
    today = date.today()
    return _month_range(f"{today.year:04d}-{today.month:02d}")


def _open_store(args) -> tuple[Store, object]:
    config = resolve_config(args.data_dir)
    ensure_config(config)
    store = Store(config.db_path)
    store.migrate()
    return store, config


def _files(path: Path) -> list[Path]:
    path = Path(path)
    if path.is_dir():
        return sorted(
            child
            for child in path.iterdir()
            if child.is_file() and child.suffix.lower() in SUPPORTED_SUFFIXES
        )
    return [path] if path.is_file() else []


def _import_many(
    store: Store,
    paths: list[Path],
    allow_mismatch: bool,
) -> list[ImportOutcome]:
    return [import_file(store, path, allow_mismatch=allow_mismatch) for path in paths]


def _transactions_range(store: Store, month: str | None) -> tuple[date, date]:
    if month:
        return _month_range(month)
    transactions = store.list_transactions()
    if not transactions:
        today = date.today()
        return _month_range(f"{today.year:04d}-{today.month:02d}")
    days = sorted(txn.occurred_at[:10] for txn in transactions)
    return date.fromisoformat(days[0]), date.fromisoformat(days[-1])


def _write_outputs(
    store: Store,
    start: date,
    end: date,
    out: Path,
    *,
    import_log: list[dict] | None = None,
) -> None:
    reviews = list_review_items(store, None, start=start, end=end)
    transactions = store.list_transactions()
    warnings = [
        f"{entry['file']}: {warning}"
        for entry in (import_log or [])
        for warning in entry.get("warnings", [])
    ]
    if import_log is None:
        for row in store.conn.execute(
            "SELECT file_name, warnings_json FROM imports WHERE status = 'imported'"
        ):
            for warning in json.loads(row["warnings_json"]):
                warnings.append(f"{row['file_name']}: {warning}")
    summary = build_summary(
        transactions,
        start,
        end,
        review_count=len(reviews),
        warnings=warnings,
    )
    out.mkdir(parents=True, exist_ok=True)
    write_report(summary, out / "report.md")
    export_transactions(transactions, out / "transactions.csv", start, end)
    export_review(reviews, out / "review.csv")
    if import_log is not None:
        (out / "import-log.json").write_text(
            json.dumps(import_log, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    print(
        f"{start.isoformat()}..{end.isoformat()}: "
        f"收入 ¥{summary.total_income_cents / 100:.2f}, "
        f"支出 ¥{summary.total_expense_cents / 100:.2f}, "
        f"待确认 {summary.review_count}"
    )
    print(f"报告：{out / 'report.md'}")


def _cmd_init(args) -> int:
    config = resolve_config(args.data_dir)
    ensure_config(config)
    store = Store(config.db_path)
    store.migrate()
    store.close()
    print(f"initialized {config.home}")
    return 0


def _cmd_import(args, store: Store) -> int:
    outcomes = _import_many(store, args.paths, args.allow_mismatch)
    failed = False
    for path, outcome in zip(args.paths, outcomes):
        print(
            f"{path.name}: {outcome.status}, parsed={outcome.parsed_count}, "
            f"new={outcome.new_transactions}"
        )
        for warning in outcome.warnings:
            print(f"  warning: {warning}")
        failed = failed or outcome.status == "failed"
    return 1 if failed else 0


def _cmd_run(args, store: Store, config) -> int:
    paths = _files(args.path)
    if not paths:
        print(f"no supported statements under {args.path}")
        return 1
    outcomes = _import_many(store, paths, False)
    import_log = [
        {
            "file": path.name,
            "status": outcome.status,
            "parsed_count": outcome.parsed_count,
            "new_transactions": outcome.new_transactions,
            "warnings": outcome.warnings,
        }
        for path, outcome in zip(paths, outcomes)
    ]
    run_matching(store)
    start, end = _transactions_range(store, args.month)
    out = args.out or config.reports_dir / (args.month or f"{start}_{end}")
    _write_outputs(store, start, end, out, import_log=import_log)
    return 1 if any(outcome.status == "failed" for outcome in outcomes) else 0


def _cmd_report(args, store: Store, config) -> int:
    start, end = _range(args)
    out = args.out or config.reports_dir / f"{start}_{end}"
    _write_outputs(store, start, end, out)
    return 0


def _cmd_review(args, store: Store) -> int:
    if args.action == "list":
        items = list_review_items(store, args.month)
        if not items:
            print("没有待确认项")
            return 0
        for item in items:
            print(
                f"{item.id}\t{item.type}\t{item.status}\t{item.suggestion}\t"
                f"{item.confidence:.2f}\t{item.subject_ids}"
            )
        return 0
    if args.action == "assign-funding":
        if args.review_id is None or args.kind is None:
            print("usage: ledger review assign-funding <id> --kind bank_card --institution ... --tail ...")
            return 2
        assign_funding(
            store,
            args.review_id,
            kind=args.kind,
            institution=args.institution,
            tail=args.tail,
            name=args.name,
        )
        print(f"review {args.review_id}: funding account assigned")
        return 0
    if args.review_id is None:
        print("review id is required")
        return 2
    decide(store, args.review_id, args.action, args.reason)
    print(f"review {args.review_id}: {args.action}")
    return 0


def _cmd_categorize(args, store: Store) -> int:
    if args.action == "set":
        if args.transaction_id is None or not args.category:
            print("usage: ledger categorize set <transaction_id> <category>")
            return 2
        set_manual_category(store, args.transaction_id, args.category)
        print(f"transaction {args.transaction_id}: {args.category}")
        return 0
    for txn in store.list_transactions():
        if args.month and not txn.occurred_at.startswith(args.month):
            continue
        if txn.category_id is None:
            print(
                f"{txn.id}\t{txn.occurred_at[:10]}\t{txn.counterparty}\t"
                f"{txn.description}\t{txn.amount_cents / 100:.2f}"
            )
    return 0


def _cmd_ai(args, store: Store, config) -> int:
    if args.action == "key":
        return _cmd_ai_key(args, config)
    ai_config = load_ai_config(config.config_path)
    if not ai_config.enabled:
        print("AI 未启用：在 config.toml 设置 enabled/model，并用 ledger ai key set（或环境变量/config.toml）设置 key")
        return 0
    if args.action == "categorize":
        if not args.yes:
            count = sum(
                1
                for txn in store.list_transactions()
                if txn.category_source == "uncategorized"
                and txn.included_in_stats
                and txn.stats_bucket == "expense"
                and (args.month is None or txn.occurred_at.startswith(args.month))
            )
            print(f"将发送 {count} 条脱敏后的商户/说明/方向/取整金额；加 --yes 确认发送")
            return 0
        suggestions = categorize_unknown(store, ai_config, month=args.month)
        print(f"AI 分类建议：{len(suggestions)} 条")
        return 0
    if not args.yes:
        print("将发送月度聚合数据（不含单笔明细）；加 --yes 确认发送")
        return 0
    start, end = _range(args)
    summary = build_summary(store.list_transactions(), start, end)
    narrative = generate_narrative(summary, ai_config)
    if not narrative:
        print("AI 解读失败或未返回内容")
        return 0
    out = config.reports_dir / f"{start}_{end}"
    out.mkdir(parents=True, exist_ok=True)
    path = out / "report.md"
    if path.exists():
        with path.open("a", encoding="utf-8") as handle:
            handle.write("\n\n## AI 解读\n\n")
            handle.write(narrative)
            handle.write("\n")
    else:
        (out / "ai-narrative.md").write_text(narrative, encoding="utf-8")
    print(f"AI 解读：{out}")
    return 0


def _cmd_ai_key(args, config) -> int:
    action = args.key_action or "status"
    if action == "set":
        print("把 API key 粘贴到 macOS Keychain 提示中；不会写入 shell 历史。")
        if keychain_set() == 0:
            print(f"已保存到 Keychain：{KEYCHAIN_SERVICE}")
            return 0
        print("保存失败：需要 macOS Keychain；其他系统用 LEDGER_AI_API_KEY 或 config.toml")
        return 1
    if action == "clear":
        if keychain_clear() == 0:
            print(f"已删除 Keychain 中的 {KEYCHAIN_SERVICE}")
        else:
            print("Keychain 中没有找到 AI key，或删除失败")
        return 0

    ai_config = load_ai_config(config.config_path)
    env_key = bool(os.environ.get("LEDGER_AI_API_KEY"))
    keychain_key = bool(keychain_get())
    source = (
        "环境变量"
        if env_key
        else "Keychain"
        if keychain_key
        else "config.toml"
        if ai_config.api_key
        else "未配置"
    )
    print(f"AI: {'启用' if ai_config.enabled else '未启用'}")
    print(f"key: {source}")
    print(f"model: {ai_config.model or '未设置'}")
    print(f"base_url: {ai_config.base_url}")
    if not ai_config.enabled:
        print("提示：config.toml 需要 enabled=true 和 model；key 可用 key set / 环境变量 / config.toml")
    return 0


def _cmd_doctor(store: Store) -> int:
    problems = run_doctor(store)
    if not problems:
        print("doctor: ok")
        return 0
    for problem in problems:
        print(f"doctor: {problem}")
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "init":
        return _cmd_init(args)
    if args.command == "ui":
        from .web.server import serve

        config = resolve_config(args.data_dir)
        ensure_config(config)
        return serve(
            config,
            port=args.port,
            open_browser=not args.no_open,
        )
    store, config = _open_store(args)
    try:
        if args.command == "import":
            return _cmd_import(args, store)
        if args.command == "run":
            return _cmd_run(args, store, config)
        if args.command == "report":
            return _cmd_report(args, store, config)
        if args.command == "review":
            return _cmd_review(args, store)
        if args.command == "categorize":
            return _cmd_categorize(args, store)
        if args.command == "ai":
            return _cmd_ai(args, store, config)
        if args.command == "doctor":
            return _cmd_doctor(store)
    finally:
        store.close()
    parser.error(f"unknown command: {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
