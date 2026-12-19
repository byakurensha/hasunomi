"""起動・CLI・ルーティング（customer_admin_ods_server）"""
from __future__ import annotations

from __future__ import annotations

import argparse
import fcntl
import hashlib
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unicodedata
import zipfile
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse
from xml.etree import ElementTree as ET

import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
del _sys, _Path

# =====================================================================
# CONFIG 節（環境変数で設定。既定はすべて localhost・空/架空データ用）
# ---------------------------------------------------------------------
# CRM_HOST          待ち受けアドレス（既定 127.0.0.1。公開しないこと）
# CRM_PORT          待ち受けポート（既定 8787）
# CRM_DATA_DIR      データ ディレクトリ（既定 <このファイルの親>/data）
# CRM_ODS_PATH      台帳 ODS（既定 CRM_DATA_DIR/crm.ods）
# CRM_REPORT_PATH   検査レポート JSON（既定 CRM_DATA_DIR/crm-report.json）
# CRM_APP_DATA_PATH 画面用データ app-data.js（既定 CRM_DATA_DIR/app-data.js）
# CRM_BACKUP_DIR    保存前バックアップ先（既定 CRM_DATA_DIR/backups）
# CRM_LOCK_PATH     更新ロック（既定 CRM_DATA_DIR/crm.lock）
# CRM_AUDIT_USER    監査ログに記録する操作者名（既定 "local"）
# CRM_UPLOAD_API_BASE 添付の外部保存連携 API（既定 空＝**無効**）
# CRM_ATTACHMENT_DRIVE_KEY / CRM_ATTACHMENT_DRIVE_NAME
#                   添付の外部保存先ラベル（既定 空。外部保存連携を有効にする場合のみ）
# =====================================================================
APP_DIR = Path(__file__).resolve().parent
RELEASE_ROOT = APP_DIR.parent
DEFAULT_DATA_DIR = RELEASE_ROOT / "data"
STATIC_DIR = RELEASE_ROOT / "Static"

def config_path(env_name: str, default: Path) -> Path:
    value = os.environ.get(env_name, "").strip()
    return Path(value) if value else default

CONFIG = {
    "host": os.environ.get("CRM_HOST", "127.0.0.1").strip() or "127.0.0.1",
    "port": int(os.environ.get("CRM_PORT", "8787") or "8787"),
    "data_dir": config_path("CRM_DATA_DIR", DEFAULT_DATA_DIR),
    "audit_user": os.environ.get("CRM_AUDIT_USER", "local").strip() or "local",
    "upload_api_base": os.environ.get("CRM_UPLOAD_API_BASE", "").strip(),
    "attachment_drive_key": os.environ.get("CRM_ATTACHMENT_DRIVE_KEY", "").strip(),
    "attachment_drive_name": os.environ.get("CRM_ATTACHMENT_DRIVE_NAME", "").strip(),
}
CONFIG["ods_path"] = config_path("CRM_ODS_PATH", CONFIG["data_dir"] / "crm.ods")
CONFIG["report_path"] = config_path("CRM_REPORT_PATH", CONFIG["data_dir"] / "crm-report.json")
CONFIG["app_data_path"] = config_path("CRM_APP_DATA_PATH", CONFIG["data_dir"] / "app-data.js")
CONFIG["backup_dir"] = config_path("CRM_BACKUP_DIR", CONFIG["data_dir"] / "backups")
CONFIG["lock_path"] = config_path("CRM_LOCK_PATH", CONFIG["data_dir"] / "crm.lock")

# テスト互換: 分割前の単一ファイルと同じ名を公開する
from api_read import customer_detail_payload, customer_search_payload, death_date_text, era_year_text, health_payload, libreoffice_command, memorial_pdf_html, pdf_file_name, public_current_member, public_customer_summary, render_memorial_pdf, representative_search_blob
from api_write import apply_field_definitions, cascade_attachment_status, clean_attachment_value, migrate_annual_toba, save_attachment, update_check, update_field
from audit import _audit_note, read_audit_entries
from checks import integrity_checks, relationship_checks, sheet_meta
from constants import ACTIVE_STATUS, ANNUAL_ITEMS, APP_SHEETS, SERVICE_VERSION, ATTACHMENT_HEADERS, ATTACHMENT_SHEET, DELETED_STATUS, DISABLED_STATUS, EDITABLE_FIELDS, LEGACY_TOBA_ITEMS, MAX_ADD_VALUES_PER_NOTE, MAX_BACKUPS, MAX_FIELD_DEFINITIONS_PER_SAVE, MAX_FIELD_NAME_LENGTH, MEMORIAL_ITEMS, NS, OFFICE, PDF_FONT_FAMILY, PROTECTED_FIELDS, RETIRED_FIELDS, ROW_ID_FIELDS, STATEFUL_SHEETS, STATUS_FIELDS, TABLE, TEXT, UI_SHEETS
from domain import ConflictError, SHEET_ID_FIELDS, XML_INVALID_RE, add_missing_columns, append_annual_row, duplicate_group_count, find_row, html_escape, identity_address, identity_name, identity_postal, next_id, normalize_mark, normalize_note_items, normalize_search_text, now_jst_text, parse_int_text, representative_label, row_active, row_primary_id, set_row_status, value_or_blank, xml_safe_text
from ods_io import AppState, _iter_group_rows, _write_text_atomic, active_view, app_data_ods_hash, backup_ods, cell_text, ensure_annual_rows_for_active_reps, ensure_attachment_sheet, ensure_status_columns, expanded_row, is_active_row, make_cell, make_row, make_table, prune_ods_backups, read_ods, sha256, trim, write_app_data, write_ods_from_sheets
from records import _add_content_digest, _applied_add_landed, _cascade_attachment_count, _delete_pre_image, _memorial_digest, _rep_cascade_targets, add_record, add_representative, apply_batch, apply_logical_delete

from api_read import customer_detail_payload, customer_search_payload, health_payload, render_memorial_pdf
from api_write import migrate_annual_toba, save_attachment, update_check, update_field
from audit import _audit_note, read_audit_entries
from domain import ConflictError
from ods_io import AppState
from records import apply_batch

def make_handler(app_state: AppState):
    class Handler(BaseHTTPRequestHandler):
        server_version = "CustomerAdminOdsServer/0.1"

        def log_message(self, fmt: str, *args) -> None:
            print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {self.address_string()} {fmt % args}", flush=True)

        def _send_json(self, status: int, payload: dict[str, object]) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _send_pdf(self, payload: bytes, filename: str) -> None:
            encoded_name = quote(filename)
            self.send_response(200)
            self.send_header("Content-Type", "application/pdf")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{encoded_name}")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def _read_json(self) -> dict[str, object]:
            length = int(self.headers.get("Content-Length", "0") or "0")
            if length > 1024 * 1024:
                raise ValueError("リクエストが大きすぎます")
            raw = self.rfile.read(length)
            return json.loads(raw.decode("utf-8") or "{}")

        def _serve_static(self, path: str) -> bool:
            """Static/ のファイルを配信する（パス外脱出を拒否）。/ は index.html。"""
            rel = path.lstrip("/")
            if rel == "":
                rel = "index.html"
            elif rel.startswith("Static/"):
                rel = rel[len("Static/"):]
            candidate = (STATIC_DIR / rel).resolve()
            static_root = STATIC_DIR.resolve()
            if not str(candidate).startswith(str(static_root) + "/") or not candidate.is_file():
                return False
            content_type = {
                ".html": "text/html; charset=utf-8",
                ".css": "text/css; charset=utf-8",
                ".js": "application/javascript; charset=utf-8",
                ".json": "application/json; charset=utf-8",
                ".svg": "image/svg+xml",
                ".png": "image/png",
            }.get(candidate.suffix, "application/octet-stream")
            data = candidate.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return True

        def do_GET(self) -> None:
            try:
                self._handle_get()
            except ValueError as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
            except Exception as exc:
                print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} API error {self.command} {self.path.split('?', 1)[0]} type={type(exc).__name__}", flush=True)
                self._send_json(500, {"ok": False, "error": "内部エラーが発生しました。時間をおいて再試行してください。"})

        def _handle_get(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            if path.endswith("/health") or path == "/api/health":
                payload = health_payload(app_state)
                self._send_json(200 if payload["ok"] else 503, payload)
                return
            if path in ("/app-data.js", "/report.json"):
                if path == "/app-data.js":
                    target = app_state.app_data_path
                    content_type = "application/javascript; charset=utf-8"
                else:
                    target = app_state.report_path
                    content_type = "application/json; charset=utf-8"
                if not target.is_file():
                    self._send_json(404, {"ok": False, "error": "生成ファイルが見つかりません。"})
                    return
                data = target.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", content_type)
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            if path == "/app-config.js":
                # 画面側の設定（外部保存連携は既定 空＝無効）。env から生成する。
                config_payload = {
                    "uploadApiBase": CONFIG["upload_api_base"],
                    "attachmentDriveKey": CONFIG["attachment_drive_key"],
                    "attachmentDriveName": CONFIG["attachment_drive_name"],
                }
                data = ("window.CRM_CONFIG = " + json.dumps(config_payload, ensure_ascii=False) + ";\n").encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/javascript; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            if self._serve_static(path):
                return
            if path.endswith("/audit") or path == "/api/audit":
                # 誰が何を変えたか（読取専用）。監査ログのファイルを正本のまま読む。
                params = parse_qs(parsed.query)
                try:
                    limit = int((params.get("limit") or ["50"])[0] or "50")
                except ValueError:
                    limit = 50
                user = str((params.get("user") or [""])[0])
                since = str((params.get("since") or [""])[0])
                entries = read_audit_entries(app_state.audit_log_path, limit=limit, user=user, since=since)
                self._send_json(200, {"ok": True, "count": len(entries), "entries": entries})
                return
            if path.endswith("/memorial-pdf") or path == "/api/memorial-pdf":
                try:
                    params = parse_qs(parsed.query)
                    past_id = str((params.get("pastId") or [""])[0])
                    if not past_id:
                        raise ValueError("過去帳IDがありません")
                    pdf_payload, filename = render_memorial_pdf(app_state.ods_path, past_id)
                    self._send_pdf(pdf_payload, filename)
                except Exception as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                return
            self._send_json(404, {"ok": False, "error": "見つかりません。"})

        def do_POST(self) -> None:
            path = urlparse(self.path).path
            try:
                body = self._read_json()
                if path.endswith("/search") or path == "/api/search":
                    self._send_json(200, customer_search_payload(app_state.ods_path, body))
                    return
                if path.endswith("/detail") or path == "/api/detail":
                    self._send_json(200, customer_detail_payload(app_state.ods_path, body))
                    return
                if path.endswith("/save-field") or path == "/api/save-field":
                    result = app_state.locked_update(
                        lambda headers, sheets: update_field(headers, sheets, body),
                        user=CONFIG["audit_user"],
                        notes=[_audit_note(body, "value")] if isinstance(body, dict) else None, endpoint="save-field",
                    )
                    self._send_json(200, result)
                    return
                if path.endswith("/save-check") or path == "/api/save-check":
                    result = app_state.locked_update(
                        lambda headers, sheets: update_check(headers, sheets, body),
                        user=CONFIG["audit_user"],
                        notes=[_audit_note(body, "mark")] if isinstance(body, dict) else None, endpoint="save-check",
                    )
                    self._send_json(200, result)
                    return
                if path.endswith("/save-batch") or path == "/api/save-batch":
                    batch_id = str(body.get("batchId") or "")
                    user = CONFIG["audit_user"]
                    result = app_state.locked_update(
                        # 2026-10-07: noteKey 単位の冪等性ストアを apply_batch へ渡す
                        # （再送バッチが同じ追加候補を2度適用しないようにする）
                        lambda headers, sheets: apply_batch(headers, sheets, body, applied_adds=app_state._applied_adds),
                        batch_id=batch_id, user=user,
                        notes=body.get("notes") if isinstance(body.get("notes"), list) else None,
                        endpoint="save-batch",
                    )
                    self._send_json(200, result)
                    return
                if path.endswith("/save-attachment") or path == "/api/save-attachment":
                    result = app_state.locked_update(lambda headers, sheets: save_attachment(headers, sheets, body))
                    self._send_json(200, result)
                    return
                self._send_json(404, {"ok": False, "error": "見つかりません。"})
            except ConflictError as exc:
                print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} API conflict {self.command} {self.path.split('?', 1)[0]}", flush=True)
                self._send_json(409, {"ok": False, "conflict": True, "currentValue": getattr(exc, "current_value", ""), "target": getattr(exc, "target", None) or {}, "error": str(exc)})
            except ValueError as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
            except Exception as exc:
                print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} API error {self.command} {self.path.split('?', 1)[0]} type={type(exc).__name__}", flush=True)
                self._send_json(500, {"ok": False, "error": "内部エラーが発生しました。時間をおいて再試行してください。"})
    return Handler
def main() -> None:
    parser = argparse.ArgumentParser(description="寺院顧客管理（汎用・MIT）ローカルサーバー")
    parser.add_argument("--host", default=CONFIG["host"])
    parser.add_argument("--port", type=int, default=CONFIG["port"])
    parser.add_argument("--ods", default=str(CONFIG["ods_path"]))
    parser.add_argument("--report", default=str(CONFIG["report_path"]))
    parser.add_argument("--app-data", default=str(CONFIG["app_data_path"]))
    parser.add_argument("--mirror-report", action="append", default=[])
    parser.add_argument("--mirror-app-data", action="append", default=[])
    parser.add_argument("--backup-dir", default=str(CONFIG["backup_dir"]))
    parser.add_argument("--lock", default=str(CONFIG["lock_path"]))
    parser.add_argument("--migrate-annual-toba", action="store_true")
    args = parser.parse_args()

    app_state = AppState(
        ods_path=Path(args.ods),
        report_path=Path(args.report),
        app_data_path=Path(args.app_data),
        backup_dir=Path(args.backup_dir),
        lock_path=Path(args.lock),
        mirror_reports=[Path(path) for path in args.mirror_report],
        mirror_app_data=[Path(path) for path in args.mirror_app_data],
    )
    if args.migrate_annual_toba:
        result = app_state.locked_update(migrate_annual_toba)
        print(json.dumps(result, ensure_ascii=False), flush=True)
        return
    app_state.refresh_app_data()
    server = ThreadingHTTPServer((args.host, args.port), make_handler(app_state))
    print(f"customer-admin ODS server listening on {args.host}:{args.port}", flush=True)
    server.serve_forever()
if __name__ == "__main__":
    main()
