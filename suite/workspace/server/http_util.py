"""HTTP 層の共通道具（JSON 応答・エラー分類・本文読み・上限・時刻）。"""
from __future__ import annotations

import json
import re
import uuid
from datetime import datetime
from email import policy
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler
from typing import Any

# 上限と拒否（超過は 400。黙って切り詰めない）
MAX_JSON_BYTES = 2 * 1024 * 1024
MAX_BLOCKS_PER_PAGE = 1000
BLOCK_TEXT_MAX = 12000
MAX_IMAGE_BYTES = 20 * 1024 * 1024
MAX_PDF_BYTES = 20 * 1024 * 1024
# 2026-12-15: Office ファイル
MAX_OFFICE_BYTES = 100 * 1024 * 1024
# 2026-12-16: odg（ODF 図形描画）も Office として受理。
OFFICE_EXTENSIONS = {".docx", ".xlsx", ".pptx", ".odt", ".ods", ".odp", ".odg"}
# 2026-12-16: 「その他のファイル」（zip/txt/csv/mp3 等・種類 other）。
# 上限は Office と同じ 100MB。公開経路の nginx上限（/workspace/api/ = 25MB）とは別問題
MAX_OTHER_BYTES = 100 * 1024 * 1024
# 危険な種類（実行ファイル等）: 保存はするがブラウザで開かずダウンロードのみ。
DANGEROUS_EXTENSIONS = {
    ".exe", ".dll", ".bat", ".cmd", ".com", ".scr", ".msi", ".sh", ".ps1",
    ".js", ".jar", ".apk", ".app", ".deb", ".rpm", ".py", ".pl", ".vbs", ".wsf",
}
# Office の実体検査用マジックバイト: zip（OOXML/ODF）と OLE（旧 .doc/.xls/.ppt）。
# 受け付ける種類は上の 6 種（すべて zip）。OLE は種類に対応しないため 400 で拒否する。
ZIP_MAGIC = b"PK\x03\x04"
OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"

# 許可ブロック（12 種＋5 種＋office_file/file）
ALLOWED_BLOCK_TYPES = {
    "text", "heading", "bold_text", "link_card", "image", "pdf", "code",
    "gallery", "upload", "table", "divider", "page_link",
    "bulleted_list", "numbered_list", "checklist", "quote", "callout",
    # office_file: / メニューの Office 項目が作るブロック。
    # 未登録だとブロック保存が 400 になり編集ビューのリンクが永続化されなかった。
    "office_file",
    # file: その他のファイル（種類 other）のブロック。
    "file",
}
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".tif", ".tiff", ".heic", ".heif"}

# system_notes の本文上限
NOTE_TEXT_MAX = 4000


def now_iso() -> str:
    """全書き込み経路で microsecond 精度に統一（旧実装と同じ規約）。"""
    return datetime.now().astimezone().isoformat(timespec="microseconds")


class ApiError(Exception):
    """HTTP 状態コードを持つアプリ内エラー（利用者向けの安全なメッセージのみ）。"""

    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


class ConflictError(ApiError):
    def __init__(self, message: str, **extra: Any) -> None:
        super().__init__(message, status=409)
        self.extra = extra


SYSTEM_EDIT_ERROR = "system ページは通常 API から編集できません（/api/v2/system/* のみ）。"


def clean_text(value: Any, limit: int = BLOCK_TEXT_MAX) -> str:
    text = str(value or "")
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", text)
    return text[:limit]


def safe_link_url(value: Any) -> str:
    """http(s)/mailto/tel または相対リンクのみ許可（旧実装と同じ）。"""
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError("link URL must be a string")
    text = value.strip()
    if not text:
        return ""
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in text):
        raise ValueError("link URL contains control characters")
    lower = text.lower()
    if lower.startswith(("http://", "https://", "mailto:", "tel:")):
        return text
    if text.startswith(("/", "./", "../", "#", "?")):
        return text
    if not re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", text):
        return text
    raise ValueError("link URL scheme is not allowed")


def json_response(handler: BaseHTTPRequestHandler, status: int, payload: Any) -> None:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    try:
        handler.wfile.write(body)
    except (BrokenPipeError, ConnectionResetError):
        return


def classify_error(exc: BaseException) -> tuple[int, dict[str, Any]]:
    """例外を HTTP 状態コードへ分類する（内部情報は本文へ出さない）。"""
    if isinstance(exc, ApiError):
        # 共有規約 v1（shared/source/docs/conventions.md）: エラー応答は {ok:false, error:<日本語>, ...}
        payload: dict[str, Any] = {"ok": False, "error": str(exc)}
        payload.update(getattr(exc, "extra", {}) or {})
        return exc.status, payload
    if isinstance(exc, ValueError):
        return 400, {"ok": False, "error": str(exc)}
    import sqlite3

    if isinstance(exc, sqlite3.OperationalError):
        text = str(exc).lower()
        if "locked" in text or "busy" in text:
            return 503, {"ok": False, "error": "混雑しています。少し待って再試行してください。", "retryable": True}
    return 500, {"ok": False, "error": "内部エラーが発生しました。"}


def error_response(handler: BaseHTTPRequestHandler, exc: BaseException) -> None:
    status, payload = classify_error(exc)
    if status >= 500:
        request_id = uuid.uuid4().hex[:12]
        payload["request_id"] = request_id
        print(f"[workspace-v2] request_id={request_id} status={status} {type(exc).__name__}: {exc}")
    json_response(handler, status, payload)


def read_json(handler: BaseHTTPRequestHandler) -> dict[str, Any]:
    length = int(handler.headers.get("Content-Length", "0") or "0")
    if length <= 0:
        return {}
    if length > MAX_JSON_BYTES:
        raise ValueError("Request body is too large.")
    return json.loads(handler.rfile.read(length).decode("utf-8"))


def read_multipart_file(
    handler: BaseHTTPRequestHandler,
    field_name: str = "file",
    max_file_bytes: int = MAX_IMAGE_BYTES,
    empty_message: str = "ファイルを選んでください。",
    too_large_message: str = "ファイルは20MB以下にしてください。",
) -> tuple[str, bytes]:
    filename, payload, _ = _read_multipart(
        handler, field_name, max_file_bytes, empty_message, too_large_message
    )
    return filename, payload


def read_multipart_file_with_fields(
    handler: BaseHTTPRequestHandler,
    field_name: str = "file",
    max_file_bytes: int = MAX_IMAGE_BYTES,
    empty_message: str = "ファイルを選んでください。",
    too_large_message: str = "ファイルは20MB以下にしてください。",
) -> tuple[str, bytes, dict[str, str]]:
    """2026-12-15: ファイル欄以外のフォーム値も返す（base_version 等）。"""
    return _read_multipart(handler, field_name, max_file_bytes, empty_message, too_large_message)


def _read_multipart(
    handler: BaseHTTPRequestHandler,
    field_name: str,
    max_file_bytes: int,
    empty_message: str,
    too_large_message: str,
) -> tuple[str, bytes, dict[str, str]]:
    length = int(handler.headers.get("Content-Length", "0") or "0")
    if length <= 0:
        raise ValueError(empty_message)
    if length > max_file_bytes + 2_000_000:
        raise ValueError(too_large_message)
    content_type = str(handler.headers.get("Content-Type") or "")
    if not content_type.lower().startswith("multipart/form-data"):
        raise ValueError("multipart/form-data が必要です。")
    body = handler.rfile.read(length)
    if len(body) != length:
        raise ValueError("ファイルデータを最後まで受信できませんでした。")
    message = BytesParser(policy=policy.default).parsebytes(
        f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("utf-8") + body
    )
    if not message.is_multipart():
        raise ValueError("フォームを解析できませんでした。")
    fields: dict[str, str] = {}
    for part in message.iter_parts():
        if part.get_content_disposition() != "form-data":
            continue
        name = part.get_param("name", header="content-disposition")
        if name == field_name:
            filename = part.get_filename() or ""
            payload = part.get_payload(decode=True) or b""
            if filename and payload:
                return filename, payload, fields
            continue
        payload = part.get_payload(decode=True) or b""
        try:
            fields[str(name)] = payload.decode("utf-8", errors="replace")
        except (AttributeError, UnicodeDecodeError):
            pass
    raise ValueError(empty_message)


def block(block_type: str, text: str = "", **data: Any) -> dict[str, Any]:
    return {"type": block_type, "text": text, "data": data}