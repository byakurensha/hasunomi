"""起動・ルーティング表・静的配信（DESIGN「サーバ構成」）。

起動: python3 -m server.app --db <path> --data <dir> --port 8794 --host 127.0.0.1
"""
from __future__ import annotations

import argparse
import mimetypes
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from . import db
from .ai import handle_ai_answer_note, handle_ai_run
from .daily import handle_daily_note_append, handle_daily_note_ensure, handle_daily_note_get
from .files import (
    handle_attachment_drive_save,
    handle_attachment_meta,
    handle_attachment_serve,
    handle_image_upload,
    handle_pdf_upload,
    handle_system_attachment,
)
from .history import handle_version_get, handle_versions_list, handle_version_restore
from .http_util import (
    error_response,
    json_response,
    now_iso,
)
from .pages import (
    handle_archive,
    handle_create_page,
    handle_favorite,
    handle_favorites_list,
    handle_icon,
    handle_move_page,
    handle_restore,
    handle_sort,
    handle_title,
    page_payload,
)
from .blocks import block_payload, handle_blocks_get, handle_save_blocks
from .office import (
    handle_edit_start,
    handle_file_archive,
    handle_file_create,
    handle_file_download,
    handle_file_drive_save,
    handle_file_get,
    handle_file_preview,
    handle_file_rename,
    handle_file_restore,
    handle_file_save_version,
    handle_file_trash_restore,
    handle_file_upload,
    handle_file_versions,
    handle_files_list,
)
from .search import handle_search
from .wopi import handle_wopi_request
from .systemmap import (
    handle_note_answer,
    handle_note_delete,
    handle_note_create,
    handle_note_list,
    handle_system_pages_list,
    handle_system_pages_post,
)

APP_ROOT = Path(__file__).resolve().parents[1]

RE_PAGE_BLOCKS_GET = re.compile(r"^/api/pages/([^/]+)/blocks$")
RE_DAILY_GET = re.compile(r"^/api/daily-notes/(\d{4}-\d{2}-\d{2})$")
RE_DAILY_APPEND = re.compile(r"^/api/daily-notes/(\d{4}-\d{2}-\d{2})/append$")
RE_PAGE_ACTION = re.compile(r"^/api/pages/([^/]+)/([a-z]+)$")
RE_V2_PAGE_FAVORITE = re.compile(r"^/api/v2/pages/([^/]+)/favorite$")
RE_V2_PAGE_SORT = re.compile(r"^/api/v2/pages/([^/]+)/sort$")
RE_V2_VERSIONS = re.compile(r"^/api/v2/pages/([^/]+)/versions$")
RE_V2_VERSION_GET = re.compile(r"^/api/v2/pages/([^/]+)/versions/([^/]+)$")
RE_V2_VERSION_RESTORE = re.compile(r"^/api/v2/pages/([^/]+)/versions/([^/]+)/restore$")
RE_NOTE_ANSWER = re.compile(r"^/api/v2/system/notes/([^/]+)/answer$")
RE_NOTE_DELETE = re.compile(r"^/api/v2/system/notes/([^/]+)$")
RE_SYS_ATTACHMENT = re.compile(r"^/api/v2/system/pages/([^/]+)/attachment$")
# 2026-12-15: Office ファイル API と WOPI ホスト
RE_WOPI = re.compile(r"^/wopi/files/([^/]+?)(?:/(contents))?$")
RE_V2_FILES = re.compile(r"^/api/v2/files$")
RE_V2_FILE_NEW = re.compile(r"^/api/v2/files/new$")
RE_V2_FILE_DOWNLOAD = re.compile(r"^/api/v2/files/([^/]+)/download$")
RE_V2_FILE_VERSIONS = re.compile(r"^/api/v2/files/([^/]+)/versions$")
RE_V2_FILE_VERSION_RESTORE = re.compile(r"^/api/v2/files/([^/]+)/versions/(\d+)/restore$")
RE_V2_FILE_PREVIEW = re.compile(r"^/api/v2/files/([^/]+)/preview$")
RE_V2_FILE_RENAME = re.compile(r"^/api/v2/files/([^/]+)/rename$")
RE_V2_FILE_ARCHIVE = re.compile(r"^/api/v2/files/([^/]+)/archive$")
RE_V2_FILE_TRASH_RESTORE = re.compile(r"^/api/v2/files/([^/]+)/restore$")
RE_V2_FILE_EDIT = re.compile(r"^/api/v2/files/([^/]+)/edit$")
# 2026-12-16: Drive 保管の記録と添付の記録取得
RE_V2_FILE_DRIVE_SAVE = re.compile(r"^/api/v2/files/([^/]+)/drive-save$")
RE_V2_ATTACHMENT_META = re.compile(r"^/api/v2/attachments/([^/]+)$")
RE_V2_ATTACHMENT_DRIVE_SAVE = re.compile(r"^/api/v2/attachments/([^/]+)/drive-save$")
RE_V2_FILE = re.compile(r"^/api/v2/files/([^/]+)$")

PAGE_ACTIONS = {
    "archive": handle_archive,
    "restore": handle_restore,
    "move": handle_move_page,
    "title": handle_title,
    "blocks": handle_save_blocks,
    "icon": handle_icon,
    "image": handle_image_upload,
    "pdf": handle_pdf_upload,
}


class WorkspaceHandler(BaseHTTPRequestHandler):
    server_version = "WorkspaceV2/0.1"

    def log_message(self, fmt: str, *args: Any) -> None:
        print(f"{self.address_string()} - {fmt % args}")

    def do_GET(self) -> None:
        try:
            parsed = urlparse(self.path)
            path = parsed.path
            if path == "/api/health":
                self.handle_health(parsed.query)
                return
            if path == "/api/version":
                self.handle_version()
                return
            if path == "/api/bootstrap":
                self.handle_bootstrap()
                return
            match = RE_PAGE_BLOCKS_GET.match(path)
            if match:
                handle_blocks_get(self, match.group(1))
                return
            match = RE_DAILY_GET.match(path)
            if match:
                handle_daily_note_get(self, match.group(1))
                return
            if path.startswith("/api/attachments/"):
                handle_attachment_serve(self, path.rsplit("/", 1)[-1])
                return
            if path == "/api/v2/search":
                handle_search(self, parsed.query)
                return
            if path == "/api/v2/favorites":
                handle_favorites_list(self)
                return
            if path == "/api/v2/system/pages":
                handle_system_pages_list(self)
                return
            if path == "/api/v2/system/notes":
                handle_note_list(self, parsed.query)
                return
            match = RE_V2_VERSIONS.match(path)
            if match:
                handle_versions_list(self, match.group(1))
                return
            match = RE_V2_VERSION_GET.match(path)
            if match:
                handle_version_get(self, match.group(1), match.group(2))
                return
            # --- Office ファイル API と WOPI---
            match = RE_WOPI.match(path)
            if match:
                handle_wopi_request(self, match.group(1), match.group(2) or "")
                return
            match = RE_V2_FILES.match(path)
            if match:
                handle_files_list(self, parsed.query)
                return
            match = RE_V2_FILE_DOWNLOAD.match(path)
            if match:
                handle_file_download(self, match.group(1), parsed.query)
                return
            match = RE_V2_FILE_VERSIONS.match(path)
            if match:
                handle_file_versions(self, match.group(1))
                return
            match = RE_V2_FILE_PREVIEW.match(path)
            if match:
                handle_file_preview(self, match.group(1), parsed.query)
                return
            match = RE_V2_ATTACHMENT_META.match(path)
            if match:
                handle_attachment_meta(self, match.group(1))
                return
            match = RE_V2_FILE.match(path)
            if match:
                handle_file_get(self, match.group(1))
                return
            if path.startswith("/api/"):
                json_response(self, 404, {"ok": False, "error": "見つかりません。"})
                return
            self.handle_static(path)
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception as exc:  # noqa: BLE001 - 分類して応答する
            error_response(self, exc)

    def _public_request(self) -> bool:
        """nginx 経由の要求には X-Workspace-Public: 1 が付く。"""
        return (self.headers.get("X-Workspace-Public") or "") == "1"

    def do_DELETE(self) -> None:
        try:
            parsed = urlparse(self.path)
            match = RE_NOTE_DELETE.match(parsed.path)
            if not match:
                json_response(self, 404, {"ok": False, "error": "見つかりません。"})
                return
            # 多層防御: 公開経路（nginx は DELETE を通す）からの system notes 削除は拒否。
            # loopback 直（管理ツールの notes 削除）のみ許可。
            if self._public_request():
                json_response(self, 403, {"error": "公開経路からは system notes の削除はできません（loopback 直のみ）。"})
                return
            handle_note_delete(self, match.group(1))
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception as exc:  # noqa: BLE001 - 分類して応答する
            error_response(self, exc)

    def do_POST(self) -> None:
        try:
            parsed = urlparse(self.path)
            path = parsed.path
            # 多層防御: 公開経路からは system の書き込み（ページ upsert・notes 回答・AI 回答案）を拒否。
            # notes の投稿（POST /api/v2/system/notes）・AI 提案（/api/v2/ai/run・DB 書込みなし）は許可。
            if self._public_request() and (
                path == "/api/v2/system/pages" or path == "/api/v2/ai/answer-note" or RE_NOTE_ANSWER.match(path)
                or RE_SYS_ATTACHMENT.match(path)
            ):
                json_response(self, 403, {"error": "公開経路からは system の書き込みはできません（loopback 直のみ）。"})
                return
            if path == "/api/pages":
                handle_create_page(self)
                return
            if path == "/api/daily-notes/ensure":
                handle_daily_note_ensure(self)
                return
            match = RE_DAILY_APPEND.match(path)
            if match:
                handle_daily_note_append(self, match.group(1))
                return
            # v2 のページ単位エンドポイントは旧ルート（/api/pages/<id>/<action>）より先に照合する
            match = RE_V2_PAGE_FAVORITE.match(path)
            if match:
                handle_favorite(self, match.group(1))
                return
            match = RE_V2_PAGE_SORT.match(path)
            if match:
                handle_sort(self, match.group(1))
                return
            match = RE_SYS_ATTACHMENT.match(path)
            if match:
                handle_system_attachment(self, match.group(1))
                return
            match = RE_PAGE_ACTION.match(path)
            if match:
                handler = PAGE_ACTIONS.get(match.group(2))
                if handler is not None:
                    handler(self, match.group(1))
                    return
                json_response(self, 404, {"ok": False, "error": "見つかりません。"})
                return
            match = RE_V2_VERSION_RESTORE.match(path)
            if match:
                handle_version_restore(self, match.group(1), match.group(2))
                return
            if path == "/api/v2/system/pages":
                handle_system_pages_post(self)
                return
            if path == "/api/v2/system/notes":
                handle_note_create(self)
                return
            if path == "/api/v2/ai/run":
                handle_ai_run(self)
                return
            if path == "/api/v2/ai/answer-note":
                handle_ai_answer_note(self)
                return
            match = RE_NOTE_ANSWER.match(path)
            if match:
                handle_note_answer(self, match.group(1))
                return
            # --- Office ファイル API と WOPI---
            match = RE_WOPI.match(path)
            if match:
                handle_wopi_request(self, match.group(1), match.group(2) or "")
                return
            match = RE_V2_FILE_NEW.match(path)
            if match:
                handle_file_create(self)
                return
            match = RE_V2_FILES.match(path)
            if match:
                handle_file_upload(self)
                return
            match = RE_V2_FILE_VERSION_RESTORE.match(path)
            if match:
                handle_file_restore(self, match.group(1), int(match.group(2)))
                return
            match = RE_V2_FILE_VERSIONS.match(path)
            if match:
                handle_file_save_version(self, match.group(1))
                return
            match = RE_V2_FILE_RENAME.match(path)
            if match:
                handle_file_rename(self, match.group(1))
                return
            match = RE_V2_FILE_ARCHIVE.match(path)
            if match:
                handle_file_archive(self, match.group(1))
                return
            match = RE_V2_FILE_TRASH_RESTORE.match(path)
            if match:
                handle_file_trash_restore(self, match.group(1))
                return
            match = RE_V2_FILE_EDIT.match(path)
            if match:
                handle_edit_start(self, match.group(1))
                return
            match = RE_V2_FILE_DRIVE_SAVE.match(path)
            if match:
                handle_file_drive_save(self, match.group(1))
                return
            match = RE_V2_ATTACHMENT_DRIVE_SAVE.match(path)
            if match:
                handle_attachment_drive_save(self, match.group(1))
                return
            json_response(self, 404, {"ok": False, "error": "見つかりません。"})
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception as exc:  # noqa: BLE001 - 分類して応答する
            error_response(self, exc)

    def handle_version(self) -> None:
        """配备先の web 版。

        客户端（開きっぱなしのタブ）が自分の APP_VERSION と比べる lightweight API。
        値の正本は配备先 web/app.js の APP_VERSION 定数（磁盘から読む＝配备実体そのもの）。
        読めない時は version=None（客户端はバナーを出さない）。
        """
        version = None
        try:
            app_js = (db.WEB_ROOT / "app.js").read_text(encoding="utf-8")
            match = re.search(r'export const APP_VERSION = "(\d{8}-\d+)"', app_js)
            if match:
                version = match.group(1)
        except OSError:
            version = None
        json_response(self, 200, {"ok": True, "version": version})

    def handle_health(self, query: str) -> None:
        from urllib.parse import parse_qs
        deep = (parse_qs(query).get("deep", ["0"])[0] or "").lower() in {"1", "true", "yes"}
        database = db.database_health(deep=deep)
        json_response(
            self,
            200 if database["ok"] else 503,
            {"ok": database["ok"],
                 # 共有規約 v1 の health 標準形に寄せる（追加のみ・既存キーは不変）
                 "service": "workspace", "version": "0.1",
                 "db": str(db.DB_PATH), "database": database, "ts": now_iso()},
        )

    def handle_bootstrap(self) -> None:
        """ページとブロックを同一スナップショットで返す。"""
        with db.connect() as conn:
            conn.execute("BEGIN")
            pages = [
                page_payload(row)
                for row in conn.execute("SELECT * FROM pages ORDER BY parent_id IS NOT NULL, sort_order, title")
            ]
            blocks: dict[str, list[dict[str, Any]]] = {}
            for row in conn.execute("SELECT * FROM blocks ORDER BY page_id, sort_order"):
                blocks.setdefault(row["page_id"], []).append(block_payload(row))
        json_response(self, 200, {"pages": pages, "blocks": blocks})

    def handle_static(self, path: str) -> None:
        """web/ のみを配信する（パス封じ込め・シンボリックリンク外は 404）。"""
        web_root = db.WEB_ROOT
        if not web_root or not web_root.exists():
            json_response(self, 404, {"ok": False, "error": "見つかりません。"})
            return
        root = web_root.resolve()
        rel = unquote(path).lstrip("/")
        if not rel:
            rel = "index.html"
        candidate = (web_root / rel)
        resolved = candidate.resolve()
        if resolved != root and root not in resolved.parents:
            json_response(self, 404, {"ok": False, "error": "見つかりません。"})
            return
        if resolved.is_dir():
            resolved = resolved / "index.html"
        if not resolved.is_file():
            json_response(self, 404, {"ok": False, "error": "見つかりません。"})
            return
        mime, _ = mimetypes.guess_type(str(resolved))
        data = resolved.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", mime or "application/octet-stream")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            return


def main() -> None:
    parser = argparse.ArgumentParser(description="Workspace v2 サーバ")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8794)
    parser.add_argument("--db", required=False, default=None, help="SQLite DB のパス")
    parser.add_argument("--data", required=False, default=None, help="データディレクトリ（添付の親）")
    parser.add_argument("--web", required=False, default=None, help="静的ファイルの置き場（既定はリポジトリの web/）")
    args = parser.parse_args()
    data_root = Path(args.data) if args.data else APP_ROOT / "Data"
    db_path = Path(args.db) if args.db else data_root / "workspace.sqlite3"
    web_root = Path(args.web) if args.web else APP_ROOT / "web"
    db.configure(db_path, data_root, web_root)
    db.setup_db()
    server = ThreadingHTTPServer((args.host, args.port), WorkspaceHandler)
    print(f"Workspace v2 API listening on {args.host}:{args.port} (db={db_path})")
    server.serve_forever()


if __name__ == "__main__":
    main()