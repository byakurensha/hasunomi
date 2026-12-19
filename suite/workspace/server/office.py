"""Office ファイル: 正本・版・プレビュー・ひな形・編集入口。

実体は Data/files/<file_id>/<版>.<拡張子>（原子的保存・パス封じ込め）。
削除はしない: 50 版を超えたら最古の実体を Data/files/_pruned/ へ退避し、
file_versions の行を archived にする（行は残す）。
版の保存者（saved_by）は 利用者のメール / "ai" / "agent:<名前>"。
版の経路（source）は upload / new / editor / agent / import の 5 種。
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import uuid
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlparse

from . import db
from .http_util import (
    DANGEROUS_EXTENSIONS,
    MAX_OFFICE_BYTES,
    MAX_OTHER_BYTES,
    OFFICE_EXTENSIONS,
    OLE_MAGIC,
    ZIP_MAGIC,
    ApiError,
    ConflictError,
    clean_text,
    json_response,
    now_iso,
    read_json,
    read_multipart_file_with_fields,
    safe_link_url,
)

# 文書ごとの版上限（超えたら最古から _pruned/ へ退避して archived にする）
MAX_VERSIONS = 50
# プレビュー変換のタイムアウト（秒）
PREVIEW_TIMEOUT_SECONDS = 90

# 2026-12-16: ODF の図形描画 odg も Office として扱う。
OFFICE_KINDS = ("docx", "xlsx", "pptx", "odt", "ods", "odp", "odg")
# 2026-12-16: kind=other の Workspace 保存は廃止。
# 音声・動画・zip 等は Drive へ保管し、Workspace にはリンクカードを残す。
# 2026-12-16: その他のファイル（zip/txt/csv/mp3 等）。編集・プレビューは
# Office と PDF のみ。その他はダウンロードと名前・版の表示のみ。
OTHER_KIND = "other"
KIND_EXTENSIONS = {kind: f".{kind}" for kind in OFFICE_KINDS}
KIND_MIME = {
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "odt": "application/vnd.oasis.opendocument.text",
    "ods": "application/vnd.oasis.opendocument.spreadsheet",
    "odp": "application/vnd.oasis.opendocument.presentation",
    "odg": "application/vnd.oasis.opendocument.graphics",
}
VERSION_SOURCES = ("upload", "new", "editor", "agent", "import")
TEMPLATE_KINDS = ("docx", "xlsx", "pptx")  # ひな形は server/templates/ に同梱（3 種のみ）

# 編集エンジン（Collabora CODE）の接続設定。**既定は無効**:
# env COOL_DISCOVERY_URL / COOL_CONVERT_URL を設定した場合のみ接続する（未設定時は接続試行なし）。
# （service_root=/office の場合、discovery は /office/hosting/discovery。）
COOL_DISCOVERY_URL = os.environ.get("COOL_DISCOVERY_URL") or ""
COOL_PUBLIC_PREFIX = os.environ.get("COOL_PUBLIC_PREFIX") or "/office"
WORKSPACE_PUBLIC_ORIGIN = os.environ.get("WORKSPACE_PUBLIC_ORIGIN") or "http://127.0.0.1:8789"
WORKSPACE_WOPI_SRC_BASE = os.environ.get("WORKSPACE_WOPI_SRC_BASE") or "http://127.0.0.1:8789/wopi/files"
# discovery 取得のタイムアウト。実測: エンジン停止中の最初の接続が起動トリガー
# になりコールドスタート約 3.5 秒（接続は kernel backlog で保持される）。30 秒以上を推奨。
DISCOVERY_TIMEOUT_SECONDS = 30
# 変換 API（プレビューの主経路）: coolwsd の /cool/convert-to。
# service_root=/office のため discovery と同じ前置。socket 活化のコールドスタート待ち
# （実測 ~3.5 秒）＋変換待ちを考慮し 60 秒。soffice 直接起動は予備（office.py の
# convert_to_pdf・本番サンドボックス ProcSubset=pid では失敗する）。
COOL_CONVERT_URL = os.environ.get("COOL_CONVERT_URL") or ""
CONVERT_TIMEOUT_SECONDS = 60


def office_engine_configured() -> bool:
    """Office 編集エンジン（Collabora）が設定されているか。既定は無効（env 無設定＝接続しない）。"""
    return bool(COOL_DISCOVERY_URL or COOL_CONVERT_URL)

TEMPLATE_DIR = Path(__file__).resolve().parent / "templates"

DEFAULT_NAMES = {"docx": "無題の文書", "xlsx": "無題の表計算", "pptx": "無題のプレゼンテーション"}


# --- 共通ヘルパ ---------------------------------------------------------------

def current_user(handler: BaseHTTPRequestHandler) -> str:
    """利用者名は nginx が付ける Cloudflare Access のメール見出し（無ければ "user"）。"""
    email = clean_text(handler.headers.get("Cf-Access-Authenticated-User-Email") or "", 200)
    return email or "user"


def saved_by_field(fields: dict[str, str], handler: BaseHTTPRequestHandler) -> str:
    """保存者。フォームの saved_by 指定（"ai" / "agent:<名前>" 等）がなければ Access のメール。"""
    explicit = clean_text(fields.get("saved_by") or "", 200)
    if explicit:
        return explicit
    return current_user(handler)


def office_magic_ok(data: bytes) -> str | None:
    """Office の実体検査。None なら OK。拒否理由は日本語メッセージ。"""
    if data.startswith(ZIP_MAGIC):
        return None
    if data.startswith(OLE_MAGIC):
        return "旧形式（.doc/.xls/.ppt 等の OLE）は受け付けていません。docx/xlsx/pptx/odt/ods/odp だけをアップロードできます。"
    return "Office ファイル（zip 形式）として認識できません。docx/xlsx/pptx/odt/ods/odp だけをアップロードできます。"


LEGACY_EXTENSIONS = (".doc", ".xls", ".ppt")


def check_extension(ext: str) -> str:
    value = ext.lower()
    if value not in OFFICE_EXTENSIONS:
        if value in LEGACY_EXTENSIONS:
            # 2026-12-16: 旧形式はそのまま受け付けず、再保存を促す。
            raise ApiError(
                "古い形式（.doc/.xls/.ppt）はそのまま追加できません。"
                "LibreOffice か Word/Excel で新しい形式"
                "（odt/ods/odp/odg・docx/xlsx/pptx）に保存してから追加してください。",
                400,
            )
        raise ApiError(f"受理種類は {'/'.join(OFFICE_EXTENSIONS)} です。", 400)
    return value


def file_dir(file_id: str) -> Path:
    """file_id を安全に解決する（URL 由来の値をそのままパスに使わない・封じ込め検査）。"""
    if not db.PAGE_ID_RE.match(file_id or ""):
        raise ApiError("file id が不正です。", 400)
    candidate = (db.FILES_ROOT / file_id).resolve()
    root = db.FILES_ROOT.resolve()
    if candidate != root / file_id or root not in candidate.parents:
        raise ApiError("file id が不正です。", 400)
    return candidate


def require_file(conn: db.sqlite3.Connection, file_id: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM files WHERE id = ?", (file_id,)).fetchone()
    if row is None:
        raise ApiError("File not found.", 404)
    return dict(row)


def active_lock(conn: db.sqlite3.Connection, file_id: str) -> dict[str, Any] | None:
    """有効な WOPI ロックを返す（期限切れは存在しない扱い）。"""
    row = conn.execute("SELECT * FROM wopi_locks WHERE file_id = ?", (file_id,)).fetchone()
    if row is None:
        return None
    if str(row["expires_at"]) <= now_iso():
        conn.execute("DELETE FROM wopi_locks WHERE file_id = ?", (file_id,))
        return None
    return dict(row)


def file_payload(row: dict[str, Any], lock: dict[str, Any] | None = None) -> dict[str, Any]:
    payload = {
        "id": row["id"],
        "page_id": row["page_id"],
        "name": row["name"],
        "kind": row["kind"],
        "current_version": int(row["current_version"] or 0),
        "created_by": row["created_by"],
        "import_source": row["import_source"],
        "archived": bool(row["archived"]),
        "archived_at": row["archived_at"] if "archived_at" in row else None,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }
    # 2026-12-16: other 種の拡張子と Drive 保管の記録
    if "ext" in row:
        payload["ext"] = row["ext"]
    if row.get("drive_saved_at"):
        payload["drive_saved"] = {
            "at": row["drive_saved_at"],
            "key": row.get("drive_saved_key") or "",
            "name": row.get("drive_saved_name") or "",
            "url": row.get("drive_saved_url") or "",
        }
    else:
        payload["drive_saved"] = None
    payload["lock"] = (
        {"locked_by": lock["locked_by"], "expires_at": lock["expires_at"]} if lock else None
    )
    return payload


# --- ゴミ箱（Notion 型） ------------------------------

def referenced_file_ids(conn: db.sqlite3.Connection) -> set[str]:
    """参照中の file_id（非アーカイブページの office_file / file ブロックの data.file_id のみ）。

    アーカイブ済みページのブロックは数えない（ページをアーカイブしたら中の文書もアーカイブ、
    ページを復元したら文書も復元＝参照が復活する）。
    """
    rows = conn.execute(
        "SELECT b.data_json FROM blocks b JOIN pages p ON p.id = b.page_id "
        "WHERE b.type IN ('office_file', 'file') AND p.archived_at IS NULL"
    ).fetchall()
    ids: set[str] = set()
    for row in rows:
        try:
            data = json.loads(row["data_json"] or "{}")
        except json.JSONDecodeError:
            continue
        file_id = str(data.get("file_id") or "").strip()
        if file_id:
            ids.add(file_id)
    return ids


def sync_office_archive(conn: db.sqlite3.Connection, ts: str | None = None) -> dict[str, int]:
    """ブロック参照に応じて文書のアーカイブ状態を同期する（呼び出し側はトランザクション内）。

    - 参照なし（非アーカイブページに office_file ブロックが無い）かつロックなし → アーカイブ。
    - 参照ありかつロックなし → アーカイブ解除（Undo の再保存・ページ復元で自動）。
    - 有効な WOPI ロックのある文書は対象外（ロックが外れてから）。
    - archived=1 で archived_at が無い古い行は now で補完（30 日 purge 時計の開始）。
    返値は {archived, restored, skipped_locked}（監査・テスト用）。
    """
    ts = ts or now_iso()
    referenced = referenced_file_ids(conn)
    locked = {
        str(row["file_id"])
        for row in conn.execute("SELECT file_id, expires_at FROM wopi_locks")
        if str(row["expires_at"]) > ts
    }
    archived = restored = 0
    rows = conn.execute("SELECT id, archived, archived_at FROM files").fetchall()
    for row in rows:
        file_id = str(row["id"])
        if file_id in locked:
            continue
        if file_id in referenced:
            if int(row["archived"]):
                conn.execute(
                    "UPDATE files SET archived = 0, archived_at = NULL, updated_at = ? WHERE id = ?",
                    (ts, file_id),
                )
                restored += 1
        else:
            if not int(row["archived"]):
                conn.execute(
                    "UPDATE files SET archived = 1, archived_at = ?, updated_at = ? WHERE id = ?",
                    (ts, ts, file_id),
                )
                archived += 1
            elif row["archived_at"] is None:
                conn.execute("UPDATE files SET archived_at = ? WHERE id = ?", (ts, file_id))
    return {"archived": archived, "restored": restored, "skipped_locked": len(locked)}


def version_ext(file_row: dict[str, Any]) -> str:
    """版実体の拡張子。Office 種は kind から決まり、other 種は files.ext（無ければ .bin）。"""
    kind = str(file_row.get("kind") or "")
    if kind in KIND_EXTENSIONS:
        return KIND_EXTENSIONS[kind]
    return str(file_row.get("ext") or ".bin")


def version_path(file_id: str, version: int, ext: str) -> Path:
    return file_dir(file_id) / f"{version}{ext}"


def store_version_bytes(file_id: str, version: int, ext: str, data: bytes) -> Path:
    """版の実体を原子的に保存する（一時ファイル → fsync → rename）。"""
    directory = file_dir(file_id)
    directory.mkdir(parents=True, exist_ok=True)
    target = version_path(file_id, version, ext)
    if not db.contained_in(target, db.DATA_ROOT):
        raise ApiError("保存先がデータ領域の外を指しています。", 400)
    tmp_path = directory / f".{version}{ext}.tmp-{uuid.uuid4().hex}"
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


def insert_version(conn: db.sqlite3.Connection, file_id: str, version: int, data: bytes,
                   storage_path: Path, saved_by: str, source: str, ts: str) -> None:
    try:
        conn.execute(
            "INSERT INTO file_versions (file_id, version, sha256, size, saved_by, source, storage_path, archived, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?)",
            (file_id, version, hashlib.sha256(data).hexdigest(), len(data),
             saved_by, source, str(storage_path.relative_to(db.DATA_ROOT)), ts),
        )
    except BaseException:
        storage_path.unlink(missing_ok=True)  # DB 登録に失敗したら実体を残さない
        raise


def prune_old_versions(conn: db.sqlite3.Connection, file_row: dict[str, Any],
                       ts: str | None = None) -> int:
    """50 版を超えたら最古から実体を _pruned/ へ退避し行を archived に（削除しない）。

    退避時刻は pruned_at に記録する（退避から 30 日で実体削除の基準）。
    """
    ts = ts or now_iso()
    file_id = file_row["id"]
    kind = file_row["kind"]
    rows = conn.execute(
        "SELECT * FROM file_versions WHERE file_id = ? AND archived = 0 ORDER BY version",
        (file_id,),
    ).fetchall()
    pruned = 0
    overflow = len(rows) - MAX_VERSIONS
    for row in rows[:max(overflow, 0)]:
        version = int(row["version"])
        if version == int(file_row["current_version"]):
            continue  # 現在の版は退避しない
        src = db.DATA_ROOT / row["storage_path"]
        dst_dir = db.FILES_ROOT / "_pruned" / file_id
        if src.exists() and db.contained_in(src, db.DATA_ROOT):
            dst_dir.mkdir(parents=True, exist_ok=True)
            dst = dst_dir / src.name
            try:
                shutil.move(str(src), str(dst))
            except OSError:
                pass  # 退避に失敗しても行は archived にする（実体は据え置き）
        conn.execute(
            "UPDATE file_versions SET archived = 1, pruned_at = ? WHERE file_id = ? AND version = ?",
            (ts, file_id, version),
        )
        pruned += 1
    return pruned


def save_new_version(conn: db.sqlite3.Connection, file_row: dict[str, Any], data: bytes,
                     saved_by: str, source: str, ts: str, base_version: int | None = None,
                     allow_locked: bool = False) -> dict[str, Any]:
    """新版を 1 つ保存して files 行を進める（呼び出し側は BEGIN IMMEDIATE 済み）。

    base_version が現在の版と違えば 409（ConflictError）。ロック中は 423。
    allow_locked=True はWOPIホストから「ロック保持者の検証済み保存」を行う時に使う
    （_put_file 側でロック一致を確認済み）。
    """
    file_id = file_row["id"]
    if source not in VERSION_SOURCES:
        raise ValueError("source must be one of upload/new/editor/agent/import")
    if not allow_locked:
        lock = active_lock(conn, file_id)
        if lock is not None:
            raise ApiError("ファイルは編集中（ロック中）のため保存できません。", 423)
    current = int(file_row["current_version"] or 0)
    if base_version is not None and int(base_version) != current:
        raise ConflictError(
            "他の場所でこのファイルが更新されています。",
            conflict="file_version", file_id=file_id,
            server_version=current, base_version=base_version,
        )
    if not data:
        raise ApiError("空のファイルは保存できません。", 400)
    new_version = current + 1
    storage_path = store_version_bytes(file_id, new_version, version_ext(file_row), data)
    insert_version(conn, file_id, new_version, data, storage_path, saved_by, source, ts)
    conn.execute(
        "UPDATE files SET current_version = ?, updated_at = ? WHERE id = ?",
        (new_version, ts, file_id),
    )
    prune_old_versions(conn, {**file_row, "current_version": new_version}, ts)
    row = conn.execute("SELECT * FROM files WHERE id = ?", (file_id,)).fetchone()
    return file_payload(dict(row), active_lock(conn, file_id))


# --- API handlers（/api/v2/files/...） ----------------------------------------

def handle_files_list(handler: BaseHTTPRequestHandler, query: str) -> None:
    """一覧（ページ別）。?page_id=<id> で絞り込み（省略時は全ページ）。
    ?archived=1 でアーカイブ済み（ゴミ箱）のみ。既定は非アーカイブ。"""
    from urllib.parse import parse_qs
    page_id = (parse_qs(query).get("page_id", [""])[0] or "").strip()
    if page_id and not db.PAGE_ID_RE.match(page_id):
        raise ApiError("page_id が不正です。", 400)
    archived_param = (parse_qs(query).get("archived", [""])[0] or "").strip()
    want_archived = archived_param.lower() in {"1", "true", "yes"}
    with db.connect() as conn:
        if page_id:
            rows = conn.execute(
                "SELECT f.*, p.title AS page_title FROM files f "
                "LEFT JOIN pages p ON p.id = f.page_id "
                "WHERE f.archived = ? AND f.page_id = ? ORDER BY f.updated_at DESC",
                (1 if want_archived else 0, page_id),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT f.*, p.title AS page_title FROM files f "
                "LEFT JOIN pages p ON p.id = f.page_id "
                "WHERE f.archived = ? ORDER BY f.updated_at DESC",
                (1 if want_archived else 0,),
            ).fetchall()
        files = []
        for row in rows:
            payload = file_payload(dict(row), active_lock(conn, row["id"]))
            payload["page_title"] = row["page_title"]
            files.append(payload)
    json_response(handler, 200, {"ok": True, "files": files})


def handle_file_get(handler: BaseHTTPRequestHandler, file_id: str) -> None:
    with db.connect() as conn:
        row = require_file(conn, file_id)
        payload = file_payload(row, active_lock(conn, file_id))
    json_response(handler, 200, {"ok": True, "file": payload})


def serve_file_bytes(handler: BaseHTTPRequestHandler, file_row: dict[str, Any], version: int,
                     disposition: str) -> None:
    with db.connect() as conn:
        vrow = conn.execute(
            "SELECT * FROM file_versions WHERE file_id = ? AND version = ? AND archived = 0",
            (file_row["id"], version),
        ).fetchone()
    if vrow is None:
        raise ApiError("版が見つかりません。", 404)
    path = db.DATA_ROOT / vrow["storage_path"]
    if not db.contained_in(path, db.DATA_ROOT) or not path.exists():
        raise ApiError("実体が見つかりません。", 404)
    data = path.read_bytes()
    kind = str(file_row["kind"])
    ext = version_ext(file_row)
    filename = f"{file_row['name']}{ext}"
    mime = KIND_MIME.get(kind, "application/octet-stream")
    # 配信は常にダウンロード（attachment）。other 種・危険な拡張子はブラウザで開かせない
    # （編集・プレビューは Office と PDF のみ）。
    disposition = "attachment"
    handler.send_response(200)
    handler.send_header("Content-Type", mime)
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.send_header("Content-Length", str(len(data)))
    handler.send_header("Content-Disposition",
                        f"{disposition}; filename*=UTF-8''{quote(filename)}")
    handler.end_headers()
    try:
        handler.wfile.write(data)
    except (BrokenPipeError, ConnectionResetError):
        return


def handle_file_download(handler: BaseHTTPRequestHandler, file_id: str, query: str) -> None:
    from urllib.parse import parse_qs
    with db.connect() as conn:
        row = require_file(conn, file_id)
    version = int(row["current_version"] or 0)
    raw = (parse_qs(query).get("version", [""])[0] or "").strip()
    if raw:
        try:
            version = int(raw)
        except ValueError:
            raise ApiError("version は整数で指定してください。", 400)
    serve_file_bytes(handler, row, version, "attachment")


def handle_file_upload(handler: BaseHTTPRequestHandler) -> None:
    """新規アップロード（Office は上限 100MB・拡張子とマジックバイト検査。
    kind=other は 100MB まで・拡張子任意・マジック検査なし・配信はダウンロードのみ）。"""
    incoming_name, data, fields = read_multipart_file_with_fields(
        handler,
        max_file_bytes=MAX_OTHER_BYTES,
        empty_message="ファイルを選んでください。",
        too_large_message="ファイルは 100MB 以下にしてください。",
    )
    original = clean_text(Path(incoming_name).name, 180)
    want_other = clean_text(fields.get("kind") or "", 20).lower() == OTHER_KIND
    if want_other:
        # 2026-12-16: kind=other の Workspace 保存は廃止。
        # 古いデータ互換のため描画（file ブロック）と DL 経路は残す。
        raise ApiError("このファイルは Drive に保管してください。", 400)
    ext = check_extension(Path(original).suffix.lower())
    reason = office_magic_ok(data)
    if reason:
        raise ApiError(reason, 400)
    kind = ext.lstrip(".")
    if not data:
        raise ApiError("空のファイルは保存できません。", 400)
    page_id = clean_text(fields.get("page_id") or "", 64) or None
    name = clean_text(fields.get("name") or Path(original).stem, 180) or "無題"
    import_source = clean_text(fields.get("import_source") or "", 200) or None
    saved_by = saved_by_field(fields, handler)
    source = "import" if import_source else "upload"
    ts = now_iso()
    file_id = uuid.uuid4().hex
    with db.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if page_id:
            page = conn.execute("SELECT id FROM pages WHERE id = ?", (page_id,)).fetchone()
            if page is None:
                raise ApiError("Page not found.", 404)
        conn.execute(
            "INSERT INTO files (id, page_id, name, kind, ext, current_version, created_by, "
            "import_source, archived, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, 0, ?, ?, 0, ?, ?)",
            (file_id, page_id, name, kind, ext if kind == OTHER_KIND else "",
             saved_by, import_source, ts, ts),
        )
        storage_path = store_version_bytes(file_id, 1, ext, data)
        insert_version(conn, file_id, 1, data, storage_path, saved_by, source, ts)
        conn.execute("UPDATE files SET current_version = 1 WHERE id = ?", (file_id,))
        row = conn.execute("SELECT * FROM files WHERE id = ?", (file_id,)).fetchone()
    json_response(handler, 200, {"ok": True, "file": file_payload(dict(row))})


def other_extension(original: str) -> str:
    """other 種の拡張子（小文字・英数 10 字以内・無ければ .bin）。危険な拡張子も受理する
    （配信は常に attachment・ブラウザで開かない）。"""
    ext = Path(original).suffix.lower()
    if not ext or not ext[1:].isalnum() or len(ext) > 11:
        return ".bin"
    return ext


def handle_file_create(handler: BaseHTTPRequestHandler) -> None:
    """空のひな形から新規作成（docx/xlsx/pptx の 3 種・テンプレは server/templates/）。"""
    payload = read_json(handler)
    kind = clean_text(payload.get("kind") or "", 10).lower()
    if kind not in TEMPLATE_KINDS:
        raise ApiError("ひな形から作れる種類は docx/xlsx/pptx の 3 種です。", 400)
    page_id = clean_text(payload.get("page_id") or "", 64) or None
    name = clean_text(payload.get("name") or "", 180) or DEFAULT_NAMES[kind]
    saved_by = clean_text(payload.get("saved_by") or "", 200) or current_user(handler)
    template = TEMPLATE_DIR / f"blank-{kind}{KIND_EXTENSIONS[kind]}"
    if not template.is_file():
        raise ApiError("ひな形が見つかりません（server/templates/）。", 500)
    data = template.read_bytes()
    ts = now_iso()
    file_id = uuid.uuid4().hex
    with db.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if page_id:
            page = conn.execute("SELECT id FROM pages WHERE id = ?", (page_id,)).fetchone()
            if page is None:
                raise ApiError("Page not found.", 404)
        conn.execute(
            "INSERT INTO files (id, page_id, name, kind, current_version, created_by, import_source, archived, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, 0, ?, NULL, 0, ?, ?)",
            (file_id, page_id, name, kind, saved_by, ts, ts),
        )
        storage_path = store_version_bytes(file_id, 1, KIND_EXTENSIONS[kind], data)
        insert_version(conn, file_id, 1, data, storage_path, saved_by, "new", ts)
        conn.execute("UPDATE files SET current_version = 1 WHERE id = ?", (file_id,))
        row = conn.execute("SELECT * FROM files WHERE id = ?", (file_id,)).fetchone()
    json_response(handler, 200, {"ok": True, "file": file_payload(dict(row))})


def handle_file_save_version(handler: BaseHTTPRequestHandler, file_id: str) -> None:
    """新しい版の保存（base_version 必須・不一致は 409・ロック中は 423）。multipart。"""
    incoming_name, data, fields = read_multipart_file_with_fields(
        handler,
        max_file_bytes=MAX_OFFICE_BYTES,
        empty_message="ファイルを選んでください。",
        too_large_message="ファイルは 100MB 以下にしてください。",
    )
    raw_base = fields.get("base_version")
    if raw_base is None or str(raw_base).strip() == "":
        raise ApiError("base_version が必要です。版の履歴を確認してから保存してください。", 400)
    try:
        base_version = int(str(raw_base).strip())
    except ValueError:
        raise ApiError("base_version は整数で指定してください。", 400)
    saved_by = saved_by_field(fields, handler)
    source = clean_text(fields.get("source") or "", 20) or "agent"
    if source not in VERSION_SOURCES:
        raise ApiError("source は upload/new/editor/agent/import のいずれかです。", 400)
    ts = now_iso()
    with db.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = require_file(conn, file_id)
        if row["archived"]:
            raise ApiError("アーカイブ済みのファイルには保存できません。", 400)
        if row["kind"] != OTHER_KIND:
            # Office 種のみ: 拡張子一致とマジックバイト検査（other 種は検査しない）
            ext = Path(incoming_name).suffix.lower()
            if ext and ext != KIND_EXTENSIONS[row["kind"]]:
                raise ApiError("拡張子がファイルの種類と違います。", 400)
            reason = office_magic_ok(data)
            if reason:
                raise ApiError(reason, 400)
        payload = save_new_version(conn, row, data, saved_by, source, ts, base_version)
    json_response(handler, 200, {"ok": True, "file": payload})


def handle_file_versions(handler: BaseHTTPRequestHandler, file_id: str) -> None:
    with db.connect() as conn:
        row = require_file(conn, file_id)
        rows = conn.execute(
            "SELECT * FROM file_versions WHERE file_id = ? AND archived = 0 ORDER BY version DESC",
            (file_id,),
        ).fetchall()
    versions = [{
        "version": int(r["version"]), "sha256": r["sha256"], "size": int(r["size"]),
        "saved_by": r["saved_by"], "source": r["source"], "created_at": r["created_at"],
    } for r in rows]
    json_response(handler, 200, {"ok": True, "file_id": file_id,
                                 "current_version": int(row["current_version"] or 0),
                                 "versions": versions})


def handle_file_restore(handler: BaseHTTPRequestHandler, file_id: str, version: int) -> None:
    """版の復元（復元も新しい版として記録する。base_version 必須・409 同規則）。"""
    payload = read_json(handler)
    raw_base = payload.get("base_version")
    if raw_base is None or isinstance(raw_base, bool):
        raise ApiError("base_version が必要です。", 400)
    try:
        base_version = int(raw_base)
    except (TypeError, ValueError):
        raise ApiError("base_version は整数で指定してください。", 400)
    saved_by = clean_text(payload.get("saved_by") or "", 200) or current_user(handler)
    ts = now_iso()
    with db.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = require_file(conn, file_id)
        if row["archived"]:
            raise ApiError("アーカイブ済みのファイルには復元できません。", 400)
        lock = active_lock(conn, file_id)
        if lock is not None:
            raise ApiError("ファイルは編集中（ロック中）のため復元できません。", 423)
        source_row = conn.execute(
            "SELECT * FROM file_versions WHERE file_id = ? AND version = ? AND archived = 0",
            (file_id, version),
        ).fetchone()
        if source_row is None:
            raise ApiError("版が見つかりません。", 404)
        current = int(row["current_version"] or 0)
        if base_version != current:
            raise ConflictError(
                "他の場所でこのファイルが更新されています。",
                conflict="file_version", file_id=file_id,
                server_version=current, base_version=base_version,
            )
        path = db.DATA_ROOT / source_row["storage_path"]
        if not db.contained_in(path, db.DATA_ROOT) or not path.exists():
            raise ApiError("実体が見つかりません。", 404)
        data = path.read_bytes()
        new_version = current + 1
        storage_path = store_version_bytes(file_id, new_version, version_ext(row), data)
        # 経路は復元元の実体の経路を写す（content は据え置き・記録だけ残す）
        insert_version(conn, file_id, new_version, data, storage_path, saved_by,
                       source_row["source"], ts)
        conn.execute(
            "UPDATE files SET current_version = ?, updated_at = ? WHERE id = ?",
            (new_version, ts, file_id),
        )
        prune_old_versions(conn, {**row, "current_version": new_version}, ts)
        out = conn.execute("SELECT * FROM files WHERE id = ?", (file_id,)).fetchone()
    json_response(handler, 200, {"ok": True, "file": file_payload(dict(out))})


def handle_file_rename(handler: BaseHTTPRequestHandler, file_id: str) -> None:
    payload = read_json(handler)
    name = clean_text(payload.get("name") or "", 180)
    if not name:
        raise ApiError("名前が空です。", 400)
    ts = now_iso()
    with db.connect() as conn:
        row = require_file(conn, file_id)
        conn.execute("UPDATE files SET name = ?, updated_at = ? WHERE id = ?", (name, ts, file_id))
        out = conn.execute("SELECT * FROM files WHERE id = ?", (file_id,)).fetchone()
    json_response(handler, 200, {"ok": True, "file": file_payload(dict(out))})


def handle_file_archive(handler: BaseHTTPRequestHandler, file_id: str) -> None:
    """アーカイブ（削除しない）。{"archived": false} で解除もできる。
    ロック中のアーカイブは 423・archived_at を記録/解除する。"""
    payload = read_json(handler)
    archived = payload.get("archived", True)
    if not isinstance(archived, bool):
        raise ApiError("archived は boolean です。", 400)
    ts = now_iso()
    with db.connect() as conn:
        row = require_file(conn, file_id)
        if archived and active_lock(conn, file_id) is not None:
            raise ApiError("ファイルは編集中（ロック中）のためアーカイブできません。", 423)
        if archived:
            conn.execute(
                "UPDATE files SET archived = 1, archived_at = COALESCE(archived_at, ?), updated_at = ? "
                "WHERE id = ?",
                (ts, ts, file_id),
            )
        else:
            conn.execute(
                "UPDATE files SET archived = 0, archived_at = NULL, updated_at = ? WHERE id = ?",
                (ts, file_id),
            )
        out = conn.execute("SELECT * FROM files WHERE id = ?", (file_id,)).fetchone()
    json_response(handler, 200, {"ok": True, "file": file_payload(dict(out))})


def handle_file_trash_restore(handler: BaseHTTPRequestHandler, file_id: str) -> None:
    """ゴミ箱からの復元: 元のページの末尾に
    office_file / file ブロック（kind に応じて）を戻す。参照が復活するので
    アーカイブは解除される（Undo と同じ道）。

    元のページが無い／アーカイブ済みなら 400（ページを先に復元する）。ロック中は 423。
    """
    ts = now_iso()
    with db.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = require_file(conn, file_id)
        if not int(row["archived"]):
            raise ApiError("この文書はゴミ箱にありません。", 400)
        if active_lock(conn, file_id) is not None:
            raise ApiError("ファイルは編集中（ロック中）のため復元できません。", 423)
        page_id = row["page_id"]
        page = (
            conn.execute("SELECT id, archived_at FROM pages WHERE id = ?", (page_id,)).fetchone()
            if page_id else None
        )
        if page is None:
            raise ApiError("元のページが無いので復元できません。", 400)
        if page["archived_at"] is not None:
            raise ApiError("元のページがアーカイブされています。先にページを復元してください。", 400)
        max_order = conn.execute(
            "SELECT COALESCE(MAX(sort_order), -10) AS value FROM blocks WHERE page_id = ?",
            (page_id,),
        ).fetchone()["value"]
        block_type = "office_file" if row["kind"] in OFFICE_KINDS else "file"
        conn.execute(
            "INSERT INTO blocks (id, page_id, type, text, data_json, sort_order, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                uuid.uuid4().hex,
                page_id,
                block_type,
                row["name"],
                json.dumps({"file_id": file_id, "kind": row["kind"], "name": row["name"]},
                           ensure_ascii=False),
                int(max_order) + 10,
                ts,
                ts,
            ),
        )
        db.bump_page_revision(conn, page_id, ts)
        conn.execute(
            "UPDATE files SET archived = 0, archived_at = NULL, updated_at = ? WHERE id = ?",
            (ts, file_id),
        )
        from .history import snapshot_page
        from .search import reindex_page
        snapshot_page(conn, page_id, ts)
        reindex_page(conn, page_id)
        out = conn.execute("SELECT * FROM files WHERE id = ?", (file_id,)).fetchone()
    json_response(handler, 200, {"ok": True, "file": file_payload(dict(out))})


def handle_file_drive_save(handler: BaseHTTPRequestHandler, file_id: str) -> None:
    """Drive 保管の記録。

    upload アプリでの suggest→save が成功したあと、ブラウザから呼ぶ。drive_saved_* を
    記録し「Drive に保管済み（日時・保管先）」表示の正本にする（files テーブルが正本、
    ブロック表示はこれを映す）。drive_key 必須・url は http(s) のみ。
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
        row = require_file(conn, file_id)
        conn.execute(
            "UPDATE files SET drive_saved_at = ?, drive_saved_key = ?, drive_saved_name = ?, "
            "drive_saved_url = ?, updated_at = ? WHERE id = ?",
            (ts, key, name, url, ts, file_id),
        )
        out = conn.execute("SELECT * FROM files WHERE id = ?", (file_id,)).fetchone()
    json_response(handler, 200, {"ok": True, "file": file_payload(dict(out))})


# --- プレビュー（PDF・LibreOffice headless） ----------------------------------

def convert_via_coolwsd(src: Path) -> bytes | None:
    """coolwsd の /cool/convert-to 端点で PDF 変換（プレビューの主経路）。

    multipart: フィールド名 `data`＋**filename 必須**（filename なしだと coolwsd がデータを読
    ない・上流 issue と本機実測で確認）。src.name の拡張子で変換フィルタが決まる
    （実体名 <版>.<拡張子> のためそのまま）。coolwsd 停止中は socket 活化で起動
    （コールドスタート実測 ~3.5 秒 → CONVERT_TIMEOUT_SECONDS 60 秒）。
    失敗時（停止・到達不能・ timeout・非 PDF 応答）は None＝呼び出し側が soffice 予備へ。
    未設定（既定）では接続せず即 None。
    """
    url = COOL_CONVERT_URL
    if not url or not _loopback_only(url):
        return None
    try:
        import urllib.request
        data = src.read_bytes()
    except OSError:
        return None
    boundary = "----workspace-preview-" + uuid.uuid4().hex
    body = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="data"; filename="{src.name}"\r\n'
        "Content-Type: application/octet-stream\r\n\r\n"
    ).encode() + data + f"\r\n--{boundary}--\r\n".encode()
    req = urllib.request.Request(url, data=body, method="POST")
    req.add_header("Content-Type", f"multipart/form-data; boundary={boundary}")
    try:
        with urllib.request.urlopen(req, timeout=CONVERT_TIMEOUT_SECONDS) as resp:
            out = resp.read()
    except Exception:  # noqa: BLE001 - 停止・到達不能・timeout はすべて None（予備へ）
        return None
    return out if out.startswith(b"%PDF-") else None


def convert_to_pdf(src: Path, out_dir: Path) -> Path | None:
    """soffice --headless --convert-to pdf（一時ディレクトリ・timeout 90 秒）。失敗は None。"""
    if not shutil.which("soffice"):
        return None
    profile_dir = out_dir / "profile"
    cmd = [
        "soffice", "--headless", "--norestore", "--convert-to", "pdf",
        "--outdir", str(out_dir),
        f"-env:UserInstallation=file://{profile_dir}",
        str(src),
    ]
    env = dict(os.environ)
    env["HOME"] = str(out_dir)
    try:
        subprocess.run(cmd, timeout=PREVIEW_TIMEOUT_SECONDS, check=False,
                       env=env, cwd=str(out_dir),
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return None
    pdf = out_dir / f"{src.stem}.pdf"
    if pdf.exists() and pdf.stat().st_size > 0:
        return pdf
    return None


def handle_file_preview(handler: BaseHTTPRequestHandler, file_id: str, query: str) -> None:
    """プレビュー（PDF）。キャッシュ Data/files/<id>/preview-<版>.pdf。

    変換できない場合（soffice 未導入・libreoffice-calc 欠落の xlsx 等）は
    422「プレビュー未対応」を返す。other 種はプレビュー対象外。
    """
    from urllib.parse import parse_qs
    with db.connect() as conn:
        row = require_file(conn, file_id)
    if row["kind"] not in OFFICE_KINDS:
        raise ApiError("プレビューは Office ファイルのみです。", 422)
    version = int(row["current_version"] or 0)
    raw = (parse_qs(query).get("version", [""])[0] or "").strip()
    if raw:
        try:
            version = int(raw)
        except ValueError:
            raise ApiError("version は整数で指定してください。", 400)
    with db.connect() as conn:
        vrow = conn.execute(
            "SELECT * FROM file_versions WHERE file_id = ? AND version = ? AND archived = 0",
            (file_id, version),
        ).fetchone()
    if vrow is None:
        raise ApiError("版が見つかりません。", 404)
    src = db.DATA_ROOT / vrow["storage_path"]
    if not db.contained_in(src, db.DATA_ROOT) or not src.exists():
        raise ApiError("実体が見つかりません。", 404)
    directory = file_dir(file_id)
    directory.mkdir(parents=True, exist_ok=True)
    cache = directory / f"preview-{version}.pdf"
    if not (cache.exists() and cache.stat().st_size > 0):
        # 主経路: coolwsd 変換 API（サンドボックス下でも動作）。
        # 予備: soffice 直接起動（本番サンドボックス ProcSubset=pid では失敗する）。
        pdf_bytes = convert_via_coolwsd(src)
        if pdf_bytes is None:
            with tempfile.TemporaryDirectory(prefix="ws-preview-") as tmp:
                pdf = convert_to_pdf(src, Path(tmp))
                if pdf is None:
                    raise ApiError(
                        "プレビュー未対応（変換エンジンが利用できません）。", 422)
                pdf_bytes = pdf.read_bytes()
        tmp_target = directory / f".preview-{version}.tmp-{uuid.uuid4().hex}"
        try:
            tmp_target.write_bytes(pdf_bytes)
            os.replace(tmp_target, cache)
        except OSError:
            tmp_target.unlink(missing_ok=True)
            raise ApiError("プレビューの生成に失敗しました。", 500)
    data = cache.read_bytes()
    handler.send_response(200)
    handler.send_header("Content-Type", "application/pdf")
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.send_header("Content-Length", str(len(data)))
    handler.send_header("Cache-Control", "private, max-age=3600")
    handler.end_headers()
    try:
        handler.wfile.write(data)
    except (BrokenPipeError, ConnectionResetError):
        return


# --- 編集の開始 API（Collabora discovery・Collabora エンジン と調整する値） ----------

KIND_WOE_TOKEN = {"docx": "text", "odt": "text", "xlsx": "spreadsheet", "ods": "spreadsheet",
                  "pptx": "presentation", "odp": "presentation", "odg": "draw"}


def _loopback_only(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return host in ("127.0.0.1", "::1", "localhost")


def fetch_discovery_urlsrc(kind: str) -> str | None:
    """coolwsd の discovery XML から action urlsrc を取る（loopback のみ・30 秒）。"""
    if not COOL_DISCOVERY_URL or not _loopback_only(COOL_DISCOVERY_URL):
        return None
    try:
        import urllib.request
        with urllib.request.urlopen(COOL_DISCOVERY_URL, timeout=DISCOVERY_TIMEOUT_SECONDS) as resp:
            xml_text = resp.read().decode("utf-8", errors="replace")
    except Exception:  # noqa: BLE001 - 停止中は None（編集エンジン停止中を返す）
        return None
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return None
    actions = root.findall(".//action")
    token = KIND_WOE_TOKEN.get(kind, "text")
    for action in actions:
        if (action.get("ext") or "").lower() == kind:
            return action.get("urlsrc") or None
    for action in actions:
        woe = (action.get("woe") or "").lower()
        if token in woe and woe.startswith("write"):
            return action.get("urlsrc") or None
    return actions[0].get("urlsrc") if actions else None


def public_url_from_urlsrc(urlsrc: str) -> str:
    """urlsrc をブラウザからそのまま開ける公開 URL にする。

    実測: discovery の urlsrc は **書き換え不要の公開絶対 URL**
    （http://127.0.0.1:8789/office/browser/<hash>/cool.html?）で返ることがある →
    絶対 URL はそのまま返す。相対パスの時は COOL_PUBLIC_PREFIX（/office）を前置する。
    """
    urlsrc = str(urlsrc or "").strip()
    if urlsrc.startswith("http://") or urlsrc.startswith("https://"):
        return urlsrc
    parsed = urlparse(urlsrc)
    path = parsed.path or "/"
    prefix = COOL_PUBLIC_PREFIX.rstrip("/")
    if prefix and not path.startswith(prefix + "/"):
        path = f"{prefix}{path}"
    if parsed.query:
        return f"{path}?{parsed.query}"
    return f"{path}?" if urlsrc.endswith("?") else path


def handle_edit_start(handler: BaseHTTPRequestHandler, file_id: str) -> None:
    """POST /api/v2/files/<id>/edit → {editor_url, access_token, access_token_ttl, wopisrc}。

    未設定（env なし・既定）の時は接続せず 503。discovery が取れない時も 503
    「編集エンジン停止中」。systemctl は呼ばない（起動の仕組みは Collabora エンジン側・socket 活化等）。
    """
    from . import wopi  # 循環を避けるため遅延 import
    with db.connect() as conn:
        row = require_file(conn, file_id)
    if row["kind"] not in OFFICE_KINDS:
        raise ApiError("編集できるのは Office ファイル（docx/xlsx/pptx/odt/ods/odp）のみです。", 400)
    if row["archived"]:
        raise ApiError("アーカイブ済みのファイルは編集できません。", 400)
    if not office_engine_configured():
        raise ApiError("Office 編集は未設定です（COOL_DISCOVERY_URL で有効化）。", 503)
    user = current_user(handler)
    access_token, ttl_seconds = wopi.make_token(user, file_id)
    wopisrc = f"{WORKSPACE_WOPI_SRC_BASE}/{file_id}"
    urlsrc = fetch_discovery_urlsrc(row["kind"])
    if not urlsrc:
        raise ApiError("編集エンジン停止中", 503)
    json_response(handler, 200, {
        "ok": True,
        "file_id": file_id,
        "editor_url": public_url_from_urlsrc(urlsrc),
        "wopisrc": wopisrc,
        "access_token": access_token,
        "access_token_ttl": ttl_seconds,
    })