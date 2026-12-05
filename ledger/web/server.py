from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from ..config import AppConfig
from ..funding_rules import create_merge_rule, delete_funding_rule, preview_merge
from ..importer import import_file
from ..matching.review import assign_funding_account, decide
from ..pipeline import run_matching
from ..store import Store
from .build import build_id
from .presenter import build_review_payload


WEB_DIR = Path(__file__).resolve().parent
MAX_BODY_BYTES = 64 * 1024
MAX_UPLOAD_BYTES = 40 * 1024 * 1024
UPLOAD_SUFFIXES = {".xlsx", ".csv", ".pdf"}
BUILD_ID = build_id()
FEATURES = ["review", "import", "report", "rules"]
REVIEW_ACTION = re.compile(r"^/api/review/(\d+)/(confirm|reject|funding)$")
FUNDING_RULE_DELETE = re.compile(r"^/api/funding-rules/(\d+)/delete$")
STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/icons.js": ("icons.js", "text/javascript; charset=utf-8"),
}
SECURITY_HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": (
        "default-src 'self'; "
        "script-src 'self'; "
        "style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; "
        "connect-src 'self'; "
        "frame-ancestors 'none'"
    ),
}


def _make_handler(config: AppConfig):
    class Handler(BaseHTTPRequestHandler):
        server_version = "PersonalLedgerUI/0.1"

        def log_message(self, format: str, *args) -> None:
            return

        def do_GET(self) -> None:
            parsed = urlsplit(self.path)
            try:
                if parsed.path == "/api/review":
                    month = parse_qs(parsed.query).get("month", [None])[0]
                    payload = self._with_store(
                        lambda store: build_review_payload(store, month)
                    )
                    payload["build_id"] = BUILD_ID
                    self._json(200, payload)
                    return
                if parsed.path == "/api/health":
                    self._json(
                        200,
                        {
                            "ok": True,
                            "build_id": BUILD_ID,
                            "features": FEATURES,
                            "pid": os.getpid(),
                        },
                    )
                    return
                static = STATIC_FILES.get(parsed.path)
                if static is None:
                    self._json(404, {"error": "not found"})
                    return
                filename, content_type = static
                path = WEB_DIR / filename
                if not path.is_file():
                    self._json(404, {"error": "static asset not found"})
                    return
                self._bytes(200, path.read_bytes(), content_type)
            except ValueError as exc:
                self._json(400, {"error": str(exc)})
            except Exception as exc:  # pragma: no cover - defensive boundary
                print(f"ledger ui GET error: {exc}", file=sys.stderr)
                self._json(500, {"error": "internal error"})

        def do_POST(self) -> None:
            try:
                path = urlsplit(self.path).path
                if path == "/api/open-config":
                    self._do_open_config()
                elif path == "/api/import":
                    self._do_import()
                elif path == "/api/funding-rules/preview":
                    self._do_funding_rule_preview()
                elif path == "/api/funding-rules":
                    self._do_funding_rule_create()
                elif FUNDING_RULE_DELETE.match(path):
                    self._do_funding_rule_delete(FUNDING_RULE_DELETE.match(path))
                else:
                    self._do_review_post()
            except PermissionError as exc:
                self._json(403, {"error": str(exc)})
            except ValueError as exc:
                self._json(400, {"error": str(exc)})
            except Exception as exc:  # pragma: no cover - defensive boundary
                print(f"ledger ui POST error: {exc}", file=sys.stderr)
                self._json(500, {"error": "internal error"})

        def _require_ui_post(self) -> None:
            if self.headers.get("X-Ledger-UI") != "1":
                raise PermissionError("missing X-Ledger-UI header")
            origin = self.headers.get("Origin")
            if origin and not self._origin_allowed(origin):
                raise PermissionError("origin not allowed")

        def _do_review_post(self) -> None:
            parsed = urlsplit(self.path)
            match = REVIEW_ACTION.match(parsed.path)
            if match is None:
                self._json(404, {"error": "not found"})
                return
            self._require_ui_post()
            content_type = self.headers.get("Content-Type", "").split(";")[0].strip().lower()
            if content_type != "application/json":
                raise PermissionError("POST requires application/json")

            try:
                length = int(self.headers.get("Content-Length", "0") or 0)
            except ValueError as exc:
                raise ValueError("invalid Content-Length") from exc
            if length <= 0 or length > MAX_BODY_BYTES:
                raise ValueError("request body is empty or too large")
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(body, dict):
                raise ValueError("request body must be an object")

            review_id = int(match.group(1))
            action = match.group(2)
            month = body.get("month")
            if month is not None and not isinstance(month, str):
                raise ValueError("month must be a string")
            store = Store(config.db_path)
            try:
                if action == "confirm":
                    category = body.get("category")
                    if category is not None and not isinstance(category, str):
                        raise ValueError("category must be a string")
                    decide(store, review_id, "confirm", category=category)
                elif action == "reject":
                    reason = body.get("reason", "")
                    if not isinstance(reason, str):
                        raise ValueError("reason must be a string")
                    decide(store, review_id, "reject", reason=reason)
                else:
                    account_id = body.get("account_id")
                    if not isinstance(account_id, int) or isinstance(account_id, bool):
                        raise ValueError("account_id must be an integer")
                    assign_funding_account(store, review_id, account_id)
                payload = build_review_payload(store, month)
            finally:
                store.close()
            self._json(200, {"ok": True, "payload": payload})

        def _do_import(self) -> None:
            self._require_ui_post()
            content_type = self.headers.get("Content-Type", "").split(";")[0].strip().lower()
            if content_type != "application/octet-stream":
                raise PermissionError("import requires application/octet-stream")

            raw_name = self.headers.get("X-Ledger-Filename", "").strip()
            if not raw_name:
                raise ValueError("missing X-Ledger-Filename")
            filename = Path(unquote(raw_name)).name
            suffix = Path(filename).suffix.lower()
            if suffix == ".zip":
                raise ValueError("请先解压微信/支付宝的加密 ZIP，再上传 XLSX/CSV")
            if suffix not in UPLOAD_SUFFIXES:
                raise ValueError("只支持 .xlsx / .csv / .pdf")

            try:
                length = int(self.headers.get("Content-Length", "0") or 0)
            except ValueError as exc:
                raise ValueError("invalid Content-Length") from exc
            if length <= 0 or length > MAX_UPLOAD_BYTES:
                raise ValueError("文件为空或超过 40MB")
            data = self.rfile.read(length)
            if len(data) != length:
                raise ValueError("上传不完整")
            allow_mismatch = self.headers.get("X-Ledger-Allow-Mismatch") == "1"

            safe_stem = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff._-]+", "_", Path(filename).stem)
            safe_stem = safe_stem.strip("._-")[:80] or "upload"
            temp_dir = Path(tempfile.mkdtemp(prefix="ledger-import-"))
            try:
                path = temp_dir / f"{safe_stem}{suffix}"
                path.write_bytes(data)
                store = Store(config.db_path)
                try:
                    outcome = import_file(
                        store,
                        path,
                        allow_mismatch=allow_mismatch,
                    )
                    if outcome.status != "failed":
                        run_matching(store)
                    payload = build_review_payload(store, None)
                finally:
                    store.close()
            finally:
                shutil.rmtree(temp_dir, ignore_errors=True)

            self._json(
                200,
                {
                    "ok": outcome.status != "failed",
                    "import": {
                        "file": filename,
                        "status": outcome.status,
                        "parsed_count": outcome.parsed_count,
                        "new_transactions": outcome.new_transactions,
                        "skipped": outcome.skipped,
                        "warnings": outcome.warnings,
                    },
                    "payload": payload,
                },
            )

        def _do_open_config(self) -> None:
            self._require_ui_post()
            content_type = self.headers.get("Content-Type", "").split(";")[0].strip().lower()
            if content_type != "application/json":
                raise PermissionError("open-config requires application/json")
            try:
                length = int(self.headers.get("Content-Length", "0") or 0)
            except ValueError as exc:
                raise ValueError("invalid Content-Length") from exc
            if length > MAX_BODY_BYTES:
                raise ValueError("request body is too large")
            if length:
                self.rfile.read(length)
            path = config.config_path
            if not path.is_file():
                raise ValueError("config.toml not found")
            try:
                subprocess.run(
                    ["open", "-t", str(path)],
                    check=True,
                    timeout=5,
                )
            except (OSError, subprocess.SubprocessError) as exc:
                raise RuntimeError("failed to open config.toml") from exc
            self._json(200, {"ok": True})

        def _json_body(self) -> dict:
            self._require_ui_post()
            content_type = self.headers.get("Content-Type", "").split(";")[0].strip().lower()
            if content_type != "application/json":
                raise PermissionError("endpoint requires application/json")
            try:
                length = int(self.headers.get("Content-Length", "0") or 0)
            except ValueError as exc:
                raise ValueError("invalid Content-Length") from exc
            if length <= 0 or length > MAX_BODY_BYTES:
                raise ValueError("request body is empty or too large")
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(body, dict):
                raise ValueError("request body must be an object")
            return body

        @staticmethod
        def _rule_input(body: dict) -> tuple[str, list[int], int]:
            name = body.get("name", "")
            if not isinstance(name, str):
                raise ValueError("name must be a string")
            source_ids = body.get("source_account_ids")
            if not isinstance(source_ids, list) or not source_ids:
                raise ValueError("source_account_ids must be a non-empty list")
            if not all(
                isinstance(value, int) and not isinstance(value, bool)
                for value in source_ids
            ):
                raise ValueError("source_account_ids must contain integers")
            canonical = body.get("canonical_account_id")
            if not isinstance(canonical, int) or isinstance(canonical, bool):
                raise ValueError("canonical_account_id must be an integer")
            return name, source_ids, canonical

        def _do_funding_rule_preview(self) -> None:
            body = self._json_body()
            name, source_ids, canonical = self._rule_input(body)
            store = Store(config.db_path)
            try:
                preview = preview_merge(store, source_ids, canonical)
            finally:
                store.close()
            self._json(200, {"ok": True, "preview": preview})

        def _do_funding_rule_create(self) -> None:
            body = self._json_body()
            name, source_ids, canonical = self._rule_input(body)
            month = body.get("month")
            store = Store(config.db_path)
            try:
                rule_id, preview = create_merge_rule(
                    store,
                    name,
                    source_ids,
                    canonical,
                )
                payload = build_review_payload(store, month)
            finally:
                store.close()
            self._json(
                200,
                {
                    "ok": True,
                    "rule_id": rule_id,
                    "preview": preview,
                    "payload": payload,
                },
            )

        def _do_funding_rule_delete(self, match) -> None:
            body = self._json_body()
            month = body.get("month")
            store = Store(config.db_path)
            try:
                deleted = delete_funding_rule(store, int(match.group(1)))
                payload = build_review_payload(store, month)
            finally:
                store.close()
            self._json(
                200,
                {
                    "ok": True,
                    "deleted": deleted,
                    "payload": payload,
                },
            )

        def _origin_allowed(self, origin: str) -> bool:
            parsed = urlsplit(origin)
            return (
                parsed.scheme == "http"
                and parsed.hostname in {"127.0.0.1", "localhost"}
                and parsed.port == self.server.server_port
            )

        def _with_store(self, callback):
            store = Store(config.db_path)
            try:
                return callback(store)
            finally:
                store.close()

        def _json(self, status: int, payload: dict) -> None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self._bytes(status, data, "application/json; charset=utf-8")

        def _bytes(self, status: int, data: bytes, content_type: str) -> None:
            self.send_response(status)
            for key, value in SECURITY_HEADERS.items():
                self.send_header(key, value)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    return Handler


def make_server(config: AppConfig, port: int = 8765) -> ThreadingHTTPServer:
    store = Store(config.db_path)
    try:
        store.migrate()
    finally:
        store.close()
    server = ThreadingHTTPServer(("127.0.0.1", port), _make_handler(config))
    server.daemon_threads = True
    return server


def serve(config: AppConfig, port: int = 8765, open_browser: bool = True) -> int:
    try:
        server = make_server(config, port)
    except OSError as exc:
        print(f"无法启动界面：{exc}", file=sys.stderr)
        print("可以用 --port 换一个端口。", file=sys.stderr)
        return 1
    url = f"http://127.0.0.1:{server.server_port}/"
    print(f"ledger ui: {url}")
    print("按 Ctrl+C 停止")
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
    finally:
        server.server_close()
    return 0


__all__ = ["make_server", "serve"]
