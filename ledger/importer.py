from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .models import Direction, ParseResult, Platform, StatsBucket
from .parsers.base import UnsupportedFormat
from .parsers.detect import probe_file
from .parsers.registry import registered_parsers, select_parser
from .store import Store


@dataclass
class ValidationReport:
    hard_failures: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass
class ImportOutcome:
    status: str
    parsed_count: int = 0
    new_transactions: int = 0
    warnings: list[str] = field(default_factory=list)
    skipped: bool = False


def _sum(rows, direction: Direction) -> int:
    return sum(row.amount_cents for row in rows if row.direction == direction)


def validate(result: ParseResult) -> ValidationReport:
    report = ValidationReport()
    meta = result.meta
    platform = result.parser_key.platform
    if not result.rows:
        report.hard_failures.append("statement produced no transaction rows")
    for row in result.rows:
        try:
            datetime.fromisoformat(row.occurred_at)
        except ValueError:
            report.hard_failures.append(f"invalid date: {row.occurred_at!r}")
        if abs(row.amount_cents) > 2**63 - 1:
            report.hard_failures.append(
                f"amount outside SQLite integer range: {row.amount_cents}"
            )

    if platform == Platform.WECHAT:
        checks = [
            ("count", meta.declared_count, len(result.rows)),
            ("income", meta.declared_income_cents, _sum(result.rows, Direction.INFLOW)),
            ("expense", meta.declared_expense_cents, _sum(result.rows, Direction.OUTFLOW)),
            ("neutral", meta.declared_neutral_cents, _sum(result.rows, Direction.NEUTRAL)),
        ]
        for name, declared, actual in checks:
            if declared is not None and declared != actual:
                report.hard_failures.append(
                    f"wechat declared {name} {declared} != parsed {actual}"
                )
    elif platform == Platform.ALIPAY:
        if meta.declared_count is not None and meta.declared_count != len(result.rows):
            report.hard_failures.append(
                f"alipay declared count {meta.declared_count} != parsed {len(result.rows)}"
            )
        bucket_specs = [
            ("income", Direction.INFLOW, "declared_income_count", meta.declared_income_cents),
            ("expense", Direction.OUTFLOW, "declared_expense_count", meta.declared_expense_cents),
            ("neutral", Direction.NEUTRAL, "declared_neutral_count", meta.declared_neutral_cents),
        ]
        for name, direction, count_key, declared in bucket_specs:
            bucket_rows = [row for row in result.rows if row.direction == direction]
            declared_count = meta.extra.get(count_key)
            if declared_count is not None and declared_count != len(bucket_rows):
                report.hard_failures.append(
                    f"alipay declared {name} count {declared_count} != parsed {len(bucket_rows)}"
                )
            actual = sum(row.amount_cents for row in bucket_rows)
            closed = sum(row.amount_cents for row in bucket_rows if not row.is_successful)
            refunds = sum(row.amount_cents for row in bucket_rows if row.is_refund)
            if declared is not None and declared != actual:
                unexplained = declared - (actual - closed - refunds)
                report.warnings.append(
                    f"alipay {name}: declared {declared} != direct {actual}; "
                    f"closed={closed}, refunds={refunds}, unexplained={unexplained}"
                )
    elif platform == Platform.CMB:
        for index in range(1, len(result.rows)):
            previous = result.rows[index - 1]
            current = result.rows[index]
            if previous.balance_after_cents is None or current.balance_after_cents is None:
                continue
            signed = (
                current.amount_cents
                if current.direction == Direction.INFLOW
                else -current.amount_cents
                if current.direction == Direction.OUTFLOW
                else 0
            )
            expected = previous.balance_after_cents + signed
            if expected != current.balance_after_cents:
                report.warnings.append(
                    f"balance break at {current.occurred_at}: "
                    f"expected {expected}, got {current.balance_after_cents}"
                )
    return report


def _ensure_builtin_parsers() -> None:
    from .parsers import alipay_csv, cmb_credit_pdf, cmb_pdf, wechat_xlsx

    existing = {spec.key for spec in registered_parsers()}
    for module in (alipay_csv, wechat_xlsx, cmb_pdf, cmb_credit_pdf):
        if module.SPEC.key not in existing:
            module.register()
            existing.add(module.SPEC.key)


def _fingerprint(row, funding_account_id: int | None) -> str:
    payload = "|".join(
        [
            row.platform.value,
            row.occurred_at,
            str(row.amount_cents),
            row.direction.value,
            row.counterparty,
            row.external_id,
            str(funding_account_id or ""),
            str(row.balance_after_cents if row.balance_after_cents is not None else ""),
        ]
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _initial_bucket(row) -> str:
    if not row.is_successful:
        return StatsBucket.EXCLUDE.value
    if row.is_refund and row.direction != Direction.OUTFLOW:
        return StatsBucket.INCOME.value
    if row.direction == Direction.OUTFLOW:
        return StatsBucket.EXPENSE.value
    if row.direction == Direction.INFLOW:
        return StatsBucket.INCOME.value
    return StatsBucket.TRANSFER.value


def import_file(
    store: Store,
    path: Path,
    *,
    allow_mismatch: bool = False,
) -> ImportOutcome:
    path = Path(path)
    try:
        _ensure_builtin_parsers()
        parser = select_parser(probe_file(path))
    except UnsupportedFormat as exc:
        return ImportOutcome(status="failed", warnings=[str(exc)])

    file_hash = hashlib.sha256(path.read_bytes()).hexdigest()
    existing = store.find_import_by_hash(file_hash)
    if existing is not None:
        warnings = json.loads(existing["warnings_json"])
        return ImportOutcome(
            status="skipped",
            parsed_count=int(existing["parsed_count"]),
            warnings=warnings,
            skipped=True,
        )

    try:
        result = parser.parse(path)
    except Exception as exc:
        return ImportOutcome(
            status="failed",
            warnings=[f"parse failed: {type(exc).__name__}: {exc}"],
        )
    validation = validate(result)
    warnings = list(result.warnings) + list(validation.warnings)
    if validation.hard_failures and not allow_mismatch:
        return ImportOutcome(
            status="failed",
            parsed_count=len(result.rows),
            warnings=warnings + validation.hard_failures,
        )
    if allow_mismatch:
        warnings.extend(validation.hard_failures)

    import_id = store.insert_import(
        file_name=path.name,
        file_sha256=file_hash,
        parser_key=parser.key.as_string(),
        parser_version=parser.key.version,
        imported_at=datetime.now().isoformat(timespec="seconds"),
        period_start=result.meta.period_start,
        period_end=result.meta.period_end,
        declared_count=result.meta.declared_count,
        parsed_count=len(result.rows),
        status="imported",
        warnings=warnings,
    )
    new_transactions = 0
    seen_in_import: dict[str, int] = {}
    try:
        with store.conn:
            for index, row in enumerate(result.rows):
                row.is_self_transfer = bool(
                    result.meta.owner_name
                    and result.meta.owner_name in row.counterparty
                )
                channel_id = store.get_or_create_account(row.channel_account)
                funding_id = store.get_or_create_account(row.funding_account)
                fingerprint = _fingerprint(row, funding_id)
                occurrence = seen_in_import.get(fingerprint, 0) + 1
                seen_in_import[fingerprint] = occurrence
                existing_count = store.count_raw_by_fingerprint(
                    fingerprint,
                    exclude_import_id=import_id,
                )
                duplicate = occurrence <= existing_count
                raw_id = store.insert_raw_record(
                    import_id,
                    index,
                    json.dumps(row.raw, ensure_ascii=False, default=str),
                    fingerprint,
                )
                bucket = StatsBucket.EXCLUDE.value if duplicate else _initial_bucket(row)
                effective = (
                    row.amount_cents
                    if bucket in {StatsBucket.EXPENSE.value, StatsBucket.INCOME.value}
                    else 0
                )
                transaction_id = store.insert_transaction(
                    raw_record_id=raw_id,
                    import_id=import_id,
                    platform=row.platform.value,
                    occurred_at=row.occurred_at,
                    time_precision=row.time_precision,
                    amount_cents=row.amount_cents,
                    direction=row.direction.value,
                    source_status=row.source_status,
                    is_successful=row.is_successful,
                    channel_account_id=channel_id,
                    funding_account_id=funding_id,
                    counterparty=row.counterparty,
                    description=row.description,
                    external_id=row.external_id,
                    merchant_order_id=row.merchant_order_id,
                    pay_method_raw=row.pay_method_raw,
                    balance_after_cents=row.balance_after_cents,
                    is_refund=row.is_refund,
                    is_self_transfer=row.is_self_transfer,
                    stats_bucket=bucket,
                    effective_amount_cents=effective,
                    match_status="reimport_duplicate" if duplicate else "normal",
                    source_file=path.name,
                )
                if funding_id is None and row.platform in {
                    Platform.ALIPAY,
                    Platform.WECHAT,
                }:
                    store.conn.execute(
                        """
                        INSERT INTO review_items(
                            type, status, subject_ids_json, suggestion, confidence,
                            evidence_json, created_at
                        ) VALUES ('funding', 'open', ?, 'confirm funding account', 0, '{}', ?)
                        """,
                        (
                            json.dumps([transaction_id]),
                            datetime.now().isoformat(timespec="seconds"),
                        ),
                    )
                if not duplicate:
                    new_transactions += 1
    except Exception as exc:
        store.rollback()
        return ImportOutcome(
            status="failed",
            parsed_count=len(result.rows),
            warnings=warnings + [f"import failed: {type(exc).__name__}: {exc}"],
        )
    store.commit()
    return ImportOutcome(
        status="imported",
        parsed_count=len(result.rows),
        new_transactions=new_transactions,
        warnings=warnings,
    )
