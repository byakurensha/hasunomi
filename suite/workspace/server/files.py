"""添付の保存・配信と共有ドライブ URL 解決。"""
from __future__ import annotations

import json
import mimetypes
import os
import re
import shutil
import uuid
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any

from . import db
from .http_util import (
    IMAGE_EXTENSIONS,
    MAX_IMAGE_BYTES,
    MAX_PDF_BYTES,
    ApiError,
    clean_text,
    json_response,
    now_iso,
    read_json,
    read_multipart_file,
    safe_link_url,
)

# 共有ドライブの ID はポリシーが唯一の定義（直書きしない）。
# **既定は無効**: env WORKSPACE_DRIVE_POLICY を設定した場合のみ有効。
_policy_env = os.environ.get("WORKSPACE_DRIVE_POLICY")
DRIVE_POLICY_PATH = Path(_policy_env) if _policy_env else None
DRIVE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{10,200}$")


def drive_folder_url(drive_key: str) -> str:
    """共有ドライブの URL をポリシーから作る。引けなければ空文字（既定は無効）。"""
    if DRIVE_POLICY_PATH is None:
        return ""
    try:
        drives = json.loads(DRIVE_POLICY_PATH.read_text(encoding="utf-8"))["drives"]
        drive_id = str(drives[drive_key]["drive_id"])
    except (OSError, ValueError, TypeError, KeyError):
        return ""
    if not DRIVE_ID_RE.fullmatch(drive_id):
        return ""
    return f"https://drive.google.com/drive/folders/{drive_id}"


def page_dir_for(page_id: str) -> Path:
    """添付ディレクトリを安全に解決する（URL 由来の page_id をそのままパスに使わない）。"""
    if not db.PAGE_ID_RE.match(page_id or ""):
        raise ApiError("page id が不正です。", 400)
    candidate = (db.ATTACHMENT_ROOT / page_id).resolve()
    root = db.ATTACHMENT_ROOT.resolve()
    if candidate != root / page_id or root not in candidate.parents:
        raise ApiError("page id が不正です。", 400)
    return candidate


def store_attachment_file(page_id: str, data: bytes, filename: str) -> Path:
    """添付を原子的に保存する（一時ファイル → fsync → rename）。失敗時は一時ファイルを残さない。"""
    page_dir = page_dir_for(page_id)
    page_dir.mkdir(parents=True, exist_ok=True)
    target = page_dir / filename
    if not db.contained_in(target, db.DATA_ROOT) or not db.contained_in(page_dir, db.DATA_ROOT):
        raise ApiError("添付の保存先がデータ領域の外を指しています。", 400)
    tmp_path = page_dir / f".{filename}.tmp-{uuid.uuid4().hex}"
    try:
        with open(tmp_path, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, target)
    except BaseException:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return target


def _insert_attachment(attachment_id: str, page_id: str, filename: str, original: str,
                       mime: str, size: int, target: Path) -> None:
    ts = now_iso()
    try:
        with db.connect() as conn:
            conn.execute(
                "INSERT INTO attachments (id, page_id, filename, original_name, mime_type, size, storage_path, source, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (attachment_id, page_id, filename, original, mime, size,
                 str(target.relative_to(db.DATA_ROOT)), "workspace", ts),
            )
    except BaseException:
        target.unlink(missing_ok=True)   # DB 登録に失敗したら実体を残さない
        raise


SVG_FORBIDDEN_RE = re.compile(
    r"""<\s*script|foreignObject|\son[a-z]+\s*=|href\s*=\s*["']\s*https?:|xlink:href\s*=\s*["']\s*https?:|url\(\s*https?: """,
    re.IGNORECASE,
)


def handle_system_attachment(handler: BaseHTTPRequestHandler, page_id: str) -> None:
    from .systemmap import _require_system_enabled
    _require_system_enabled()
    """G: system ページ専用の添付口（loopback 直のみ・公開経路 403）。

    SVG のみ。script / foreignObject / イベント属性 / 外部参照を含まないことを
    検査してから保存する（全体図の図を于此で受ける）。
    """
    with db.connect() as conn:
        row = conn.execute("SELECT kind FROM pages WHERE id = ?", (page_id,)).fetchone()
    if row is None:
        json_response(handler, 404, {"error": "page not found"})
        return
    if row["kind"] != "system":
        raise ApiError("system 以外のページには添付できません。", 400)
    incoming_name, data = read_multipart_file(
        handler,
        max_file_bytes=2_000_000,
        empty_message="ファイルを選んでください。",
        too_large_message="添付は 2MB 以下にしてください。",
    )
    original = clean_text(Path(incoming_name).name, 180)
    if not original.lower().endswith(".svg"):
        raise ApiError("system 添付は SVG のみです。", 400)
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise ApiError("SVG を UTF-8 で読めません。", 400)
    if SVG_FORBIDDEN_RE.search(text):
        raise ApiError("SVG に script・foreignObject・イベント属性・外部参照は含められません。", 400)
    attachment_id = uuid.uuid4().hex
    filename = f"{attachment_id}.svg"
    target = store_attachment_file(page_id, data, filename)
    _insert_attachment(attachment_id, page_id, filename, original, "image/svg+xml", len(data), target)
    json_response(handler, 200, {"ok": True, "attachment_id": attachment_id})


def handle_image_upload(handler: BaseHTTPRequestHandler, page_id: str) -> None:
    incoming_name, image_data = read_multipart_file(
        handler,
        max_file_bytes=MAX_IMAGE_BYTES,
        empty_message="画像を選んでください。",
        too_large_message="画像は20MB以下にしてください。",
    )
    original = clean_text(Path(incoming_name).name, 180)
    ext = Path(original).suffix.lower()
    if ext not in IMAGE_EXTENSIONS:
        raise ValueError("画像ファイルだけをWorkspace内へ保存できます。")
    size = len(image_data)
    if size > MAX_IMAGE_BYTES:
        raise ValueError("画像は20MB以下にしてください。")
    attachment_id = uuid.uuid4().hex
    filename = f"{attachment_id}{ext}"
    with db.connect() as conn:
        page = conn.execute("SELECT id FROM pages WHERE id = ?", (page_id,)).fetchone()
    if page is None:
        raise ApiError("Page not found.", 404)
    target = store_attachment_file(page_id, image_data, filename)
    mime = mimetypes.guess_type(original)[0] or "application/octet-stream"
    _insert_attachment(attachment_id, page_id, filename, original, mime, size, target)
    json_response(handler, 200, {
        "ok": True,
        "attachment": {
            "id": attachment_id, "filename": filename, "original_name": original,
            "mime_type": mime, "size": size,
            "url": f"/workspace/api/attachments/{attachment_id}",
        },
    })


def handle_pdf_upload(handler: BaseHTTPRequestHandler, page_id: str) -> None:
    incoming_name, pdf_data = read_multipart_file(
        handler,
        max_file_bytes=MAX_PDF_BYTES,
        empty_message="PDFを選んでください。",
        too_large_message="PDFは20MB以下にしてください。",
    )
    original = clean_text(Path(incoming_name).name, 180)
    if Path(original).suffix.lower() != ".pdf":
        raise ValueError("PDFファイルだけをWorkspace内へ保存できます。")
    if not pdf_data.startswith(b"%PDF-"):
        raise ValueError("有効なPDFファイルを選んでください。")
    size = len(pdf_data)
    if size > MAX_PDF_BYTES:
        raise ValueError("PDFは20MB以下にしてください。")
    attachment_id = uuid.uuid4().hex
    filename = f"{attachment_id}.pdf"
    with db.connect() as conn:
        page = conn.execute("SELECT id FROM pages WHERE id = ?", (page_id,)).fetchone()
    if page is None:
        raise ApiError("Page not found.", 404)
    target = store_attachment_file(page_id, pdf_data, filename)
    _insert_attachment(attachment_id, page_id, filename, original, "application/pdf", size, target)
    json_response(handler, 200, {
        "ok": True,
        "attachment": {
            "id": attachment_id, "filename": filename, "original_name": original,
            "mime_type": "application/pdf", "size": size,
            "url": f"/workspace/api/attachments/{attachment_id}",
        },
    })


def handle_attachment_serve(handler: BaseHTTPRequestHandler, attachment_id: str) -> None:
    """実体配信。DB 行なし・データルート外は 404（containment 再検査）。"""
    with db.connect() as conn:
        row = conn.execute("SELECT * FROM attachments WHERE id = ?", (attachment_id,)).fetchone()
    if row is None:
        handler.send_error(404)
        return
    path = db.DATA_ROOT / row["storage_path"]
    if not db.contained_in(path, db.DATA_ROOT) or not path.exists():
        handler.send_error(404)
        return
    handler.send_response(200)
    handler.send_header("Content-Type", row["mime_type"])
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.send_header("Content-Length", str(path.stat().st_size))
    handler.send_header("Cache-Control", "private, max-age=86400")
    handler.end_headers()
    with path.open("rb") as handle:
        shutil.copyfileobj(handle, handler.wfile)


def attachment_payload(row: Any) -> dict[str, Any]:
    """添付の記録（drive_saved を含む）。"""
    payload = {
        "id": row["id"],
        "page_id": row["page_id"],
        "filename": row["filename"],
        "original_name": row["original_name"],
        "mime_type": row["mime_type"],
        "size": int(row["size"] or 0),
        "source": row["source"],
        "created_at": row["created_at"],
    }
    if row.get("drive_saved_at"):
        payload["drive_saved"] = {
            "at": row["drive_saved_at"],
            "key": row.get("drive_saved_key") or "",
            "name": row.get("drive_saved_name") or "",
            "url": row.get("drive_saved_url") or "",
        }
    else:
        payload["drive_saved"] = None
    return payload


def handle_attachment_meta(handler: BaseHTTPRequestHandler, attachment_id: str) -> None:
    """GET /api/v2/attachments/<id>: 添付の記録（Drive 保管済み表示の正本）。"""
    with db.connect() as conn:
        row = conn.execute("SELECT * FROM attachments WHERE id = ?", (attachment_id,)).fetchone()
    if row is None:
        raise ApiError("Attachment not found.", 404)
    json_response(handler, 200, {"ok": True, "attachment": attachment_payload(dict(row))})


def handle_attachment_drive_save(handler: BaseHTTPRequestHandler, attachment_id: str) -> None:
    """POST /api/v2/attachments/<id>/drive-save: Drive 保管の記録。

    upload アプリでの suggest→save 成功後にブラウザから呼ぶ（画像/PDF 添付用・
    files テーブルの handle_file_drive_save と同じ規則）。drive_key 必須。
    """
    payload = read_json(handler)
    key = clean_text(payload.get("drive_key") or "", 64)
    if not key:
        raise ApiError("drive_key が必要です。", 400)
    name = clean_text(payload.get("drive_name") or "", 200)
    filename = clean_text(payload.get("filename") or "", 300)
    try:
        url = safe_link_url(payload.get("url") or "")
    except ValueError:
        raise ApiError("url が不正です。", 400)
    ts = now_iso()
    with db.connect() as conn:
        row = conn.execute("SELECT * FROM attachments WHERE id = ?", (attachment_id,)).fetchone()
        if row is None:
            raise ApiError("Attachment not found.", 404)
        conn.execute(
            "UPDATE attachments SET drive_saved_at = ?, drive_saved_key = ?, "
            "drive_saved_name = ?, drive_saved_url = ? WHERE id = ?",
            (ts, key, name, url, attachment_id),
        )
        out = conn.execute("SELECT * FROM attachments WHERE id = ?", (attachment_id,)).fetchone()
    json_response(handler, 200, {"ok": True, "attachment": attachment_payload(dict(out))})