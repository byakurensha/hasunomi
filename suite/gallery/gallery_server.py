#!/usr/bin/env python3
"""Photo Gallery Server — 汎用・単一ファイル版（MIT）。

写真ギャラリーの管理 API ＋ トークン URL によるギャラリー単位共有を提供する
Python 標準ライブラリのみで動く HTTP サーバ。外部連携（クラウド・通知等）は
既定で無効。データはローカルの SQLite と画像フォルダにのみ保存する。

使い方:
    python3 gallery_server.py --host 127.0.0.1 --port 8793
    python3 gallery_server.py --import-folder <画像フォルダ> --title <名称>

設定はすべてこのファイル冒頭の CONFIG 節（環境変数で上書き可）と
コマンドライン引数で行う。秘密情報はコードに書かない。
"""
from __future__ import annotations

import argparse
import html
import json
import mimetypes
import os
import re
import secrets
import shutil
import sqlite3
import subprocess
import sys
import threading
import unicodedata
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, unquote, urlparse

# ---------------------------------------------------------------------------
# CONFIG 節 — 設定はここ（環境変数で上書き可）。秘密の値は書かない。
# ---------------------------------------------------------------------------
CONFIG = {
    # データ置場（SQLite・画像・inbox・バックアップ・アクセスログ）
    "data_dir": os.environ.get("GALLERY_DATA_DIR", ""),  # 空ならスクリプト横の data/
    # 公開共有 URL の基準（空なら http://<host>:<port> を組み立てる）
    "public_base_url": os.environ.get("GALLERY_PUBLIC_BASE_URL", ""),
    # サムネイルの最大ピクセル（Pillow が無い場合は元ファイルのコピーにフォールバック）
    "thumb_max_px": int(os.environ.get("GALLERY_THUMB_MAX_PX", "720")),
    # アップロード/リクエストの上限バイト
    "max_upload_bytes": int(os.environ.get("GALLERY_MAX_UPLOAD_BYTES", str(250 * 1024 * 1024))),
    # 共有デフォルト有効期限（日）
    "share_expiry_days": int(os.environ.get("GALLERY_SHARE_EXPIRY_DAYS", "30")),
    # HEIC/HEIF の JPEG 変換に使う外部コマンド（空なら Pillow を試し、
    # それでも駄目なら原ファイルをそのまま保存）
    "heic_converter": os.environ.get("GALLERY_HEIC_CONVERTER", ""),
}

APP_ROOT = Path(__file__).resolve().parent
DATA_ROOT = Path(CONFIG["data_dir"]) if CONFIG["data_dir"] else APP_ROOT / "data"
ASSET_ROOT = DATA_ROOT / "assets"
INBOX_ROOT = DATA_ROOT / "inbox"
IMPORTED_ROOT = DATA_ROOT / "imported"
BACKUP_ROOT = DATA_ROOT / "backups"
RUN_ROOT = DATA_ROOT / "run"
STATIC_ROOT = APP_ROOT / "static"
DB_PATH = DATA_ROOT / "photo_gallery.sqlite3"
ACCESS_LOG = RUN_ROOT / "share_access.jsonl"
MAX_UPLOAD_BYTES = CONFIG["max_upload_bytes"]
SERVICE_VERSION = "1.0"
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".tif", ".tiff", ".heic", ".heif"}
SAFE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,80}$")
SAFE_FILE_RE = re.compile(r"^[\w.\- ]+$")

try:  # 任意依存（無くても動く。サムネイル/HEIC 変換のみフォールバック）
    from PIL import Image  # type: ignore
except ImportError:
    Image = None  # type: ignore


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def now_stamp() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def clean_text(value: Any, limit: int = 4000) -> str:
    text = unicodedata.normalize("NFC", str(value or ""))
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", text)
    return text.strip()[:limit]


def slugify(value: str, fallback: str = "gallery") -> str:
    value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")
    value = re.sub(r"[^a-zA-Z0-9]+", "-", value).strip("-").lower()
    value = re.sub(r"-+", "-", value)
    return value[:60] or fallback


def safe_component(value: str) -> str:
    value = clean_text(unquote(value), 200)
    if not value or "/" in value or "\\" in value or value in {".", ".."}:
        raise ValueError("invalid path component")
    if not SAFE_FILE_RE.fullmatch(value):
        raise ValueError("invalid file name")
    return value


def gallery_asset_dir(gallery_id: str) -> Path:
    if not SAFE_ID_RE.fullmatch(gallery_id):
        raise ValueError("invalid gallery id")
    return ASSET_ROOT / gallery_id


def connect() -> sqlite3.Connection:
    DATA_ROOT.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db() -> None:
    DATA_ROOT.mkdir(parents=True, exist_ok=True)
    ASSET_ROOT.mkdir(parents=True, exist_ok=True)
    INBOX_ROOT.mkdir(parents=True, exist_ok=True)
    IMPORTED_ROOT.mkdir(parents=True, exist_ok=True)
    BACKUP_ROOT.mkdir(parents=True, exist_ok=True)
    RUN_ROOT.mkdir(parents=True, exist_ok=True)
    with connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS galleries (
              id TEXT PRIMARY KEY,
              title TEXT NOT NULL,
              source_label TEXT NOT NULL DEFAULT '',
              status TEXT NOT NULL DEFAULT 'active',
              sort_order INTEGER NOT NULL DEFAULT 0,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS photos (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              gallery_id TEXT NOT NULL REFERENCES galleries(id) ON DELETE CASCADE,
              filename TEXT NOT NULL,
              original_name TEXT NOT NULL,
              thumb_name TEXT NOT NULL,
              relative_path TEXT NOT NULL DEFAULT '',
              category TEXT NOT NULL DEFAULT '',
              recommended_use TEXT NOT NULL DEFAULT '',
              visual_note TEXT NOT NULL DEFAULT '',
              priority TEXT NOT NULL DEFAULT '',
              cautions TEXT NOT NULL DEFAULT '',
              in_select TEXT NOT NULL DEFAULT '',
              unique_index TEXT NOT NULL DEFAULT '',
              sort_order INTEGER NOT NULL DEFAULT 0,
              created_at TEXT NOT NULL,
              UNIQUE(gallery_id, original_name)
            );
            CREATE TABLE IF NOT EXISTS shares (
              gallery_id TEXT PRIMARY KEY REFERENCES galleries(id) ON DELETE CASCADE,
              token TEXT NOT NULL UNIQUE,
              enabled INTEGER NOT NULL DEFAULT 0,
              expires_at TEXT NOT NULL DEFAULT '',
              note TEXT NOT NULL DEFAULT '',
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS imports (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              gallery_id TEXT NOT NULL,
              source_path TEXT NOT NULL,
              kind TEXT NOT NULL,
              imported_at TEXT NOT NULL,
              photo_count INTEGER NOT NULL,
              note TEXT NOT NULL DEFAULT ''
            );
            """
        )


def json_response(handler: BaseHTTPRequestHandler, status: int, payload: Any) -> None:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers()
    handler.wfile.write(body)


def bytes_response(handler: BaseHTTPRequestHandler, status: int, body: bytes, content_type: str, cache: str = "private, max-age=3600") -> None:
    handler.send_response(status)
    handler.send_header("Content-Type", content_type)
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", cache)
    handler.end_headers()
    handler.wfile.write(body)


def read_json(handler: BaseHTTPRequestHandler) -> dict[str, Any]:
    length = int(handler.headers.get("Content-Length", "0") or "0")
    if length <= 0:
        return {}
    if length > MAX_UPLOAD_BYTES:
        raise ValueError("request too large")
    return json.loads(handler.rfile.read(length).decode("utf-8"))


def backup_db(reason: str) -> str:
    """変更操作の直前に SQLite を複製して退避する（稼働中 DB とも安全）。"""
    if not DB_PATH.exists():
        return ""
    BACKUP_ROOT.mkdir(parents=True, exist_ok=True)
    base = f"photo_gallery.{now_stamp()}.{reason}"
    target = BACKUP_ROOT / f"{base}.sqlite3"
    suffix = 2
    while target.exists():
        target = BACKUP_ROOT / f"{base}-{suffix}.sqlite3"
        suffix += 1
    source = sqlite3.connect(DB_PATH)
    try:
        destination = sqlite3.connect(target)
        try:
            with destination:
                source.backup(destination)
        finally:
            destination.close()
    finally:
        source.close()
    return str(target)


def inbox_folder_from_value(value: str) -> Path:
    """inbox 内の個別フォルダのみ受け付ける（任意パス取り込みは拒否）。"""
    raw = clean_text(value, 1000)
    if not raw:
        raise ValueError("inbox 内のフォルダ名を指定してください。")
    candidate = Path(raw)
    if candidate.is_absolute():
        resolved = candidate.resolve()
    else:
        parts = [part for part in candidate.parts if part not in {"", "."}]
        if not parts or any(part == ".." for part in parts):
            raise ValueError("inbox 内のフォルダ名を指定してください。")
        resolved = (INBOX_ROOT / Path(*parts)).resolve()
    inbox_root = INBOX_ROOT.resolve()
    if resolved != inbox_root and inbox_root not in resolved.parents:
        raise ValueError("画像フォルダは inbox 配下だけ取り込めます。")
    if resolved == inbox_root:
        raise ValueError("inbox 直下ではなく、inbox 内の個別フォルダを指定してください。")
    if not resolved.exists() or not resolved.is_dir():
        raise ValueError("inbox 内に指定フォルダが見つかりません。")
    return resolved


def archive_imported_inbox_folder(source_path: Path, gallery_id: str) -> str:
    IMPORTED_ROOT.mkdir(parents=True, exist_ok=True)
    target = IMPORTED_ROOT / f"{gallery_id}-{now_stamp()}-{source_path.name}"
    suffix = 2
    while target.exists():
        target = IMPORTED_ROOT / f"{gallery_id}-{now_stamp()}-{source_path.name}-{suffix}"
        suffix += 1
    shutil.move(str(source_path), str(target))
    return str(target)


def inbox_image_folders() -> list[Path]:
    INBOX_ROOT.mkdir(parents=True, exist_ok=True)
    folders: list[Path] = []
    for path in sorted(INBOX_ROOT.iterdir(), key=lambda item: item.name.lower()):
        if path.is_dir() and any(child.is_file() and child.suffix.lower() in IMAGE_EXTENSIONS for child in path.iterdir()):
            folders.append(path.resolve())
    return folders


def unique_gallery_id(conn: sqlite3.Connection, title: str) -> str:
    base = slugify(title)
    candidate = base
    index = 2
    while conn.execute("SELECT 1 FROM galleries WHERE id = ?", (candidate,)).fetchone():
        candidate = f"{base}-{index}"
        index += 1
    return candidate


def new_token() -> str:
    return secrets.token_urlsafe(32)


def default_expiry(days: int | None = None) -> str:
    days = CONFIG["share_expiry_days"] if days is None else days
    return (datetime.now().astimezone() + timedelta(days=days)).isoformat(timespec="seconds")


def row_to_photo(row: sqlite3.Row) -> dict[str, Any]:
    gallery_id = row["gallery_id"]
    original = quote(row["original_name"])
    thumb = quote(row["thumb_name"])
    return {
        "id": row["id"],
        "gallery_id": gallery_id,
        "filename": row["filename"],
        "relative_path": row["relative_path"],
        "image_src": f"/api/asset/{gallery_id}/original/{original}",
        "thumb_src": f"/api/asset/{gallery_id}/thumb/{thumb}",
        "category": row["category"],
        "recommended_use": row["recommended_use"],
        "visual_note": row["visual_note"],
        "priority": row["priority"],
        "cautions": row["cautions"],
        "in_select": row["in_select"],
        "unique_index": row["unique_index"],
        "sort_order": row["sort_order"],
    }


def public_row_to_photo(row: sqlite3.Row, token: str) -> dict[str, Any]:
    original = quote(row["original_name"])
    thumb = quote(row["thumb_name"])
    return {
        "id": row["id"],
        "filename": row["filename"],
        "relative_path": row["relative_path"],
        "image_src": f"/share/{token}/asset/original/{original}",
        "thumb_src": f"/share/{token}/asset/thumb/{thumb}",
        "category": row["category"],
        "recommended_use": row["recommended_use"],
        "visual_note": row["visual_note"],
        "priority": row["priority"],
        "cautions": row["cautions"],
        "in_select": row["in_select"],
        "unique_index": row["unique_index"],
        "sort_order": row["sort_order"],
    }


def share_version(gallery_id: str, updated_at: str) -> str:
    """共有設定の更新時刻から作る照合用ハッシュ（古い画面からの更新を 409 で拒否）。"""
    import hashlib
    return hashlib.sha256(f"{gallery_id}:{updated_at}".encode()).hexdigest()


def gallery_payload(conn: sqlite3.Connection, gallery_id: str | None = None) -> dict[str, Any]:
    galleries = [dict(row) for row in conn.execute(
        """
        SELECT g.*, s.enabled AS share_enabled, s.expires_at, s.token, s.note AS share_note, s.updated_at AS share_updated,
               (SELECT count(*) FROM photos p WHERE p.gallery_id = g.id) AS photo_count
        FROM galleries g
        LEFT JOIN shares s ON s.gallery_id = g.id
        WHERE g.status = 'active'
        ORDER BY g.sort_order, g.created_at
        """
    )]
    for item in galleries:
        item["share_version"] = share_version(item["id"], item.pop("share_updated"))
    selected = gallery_id or (galleries[0]["id"] if galleries else "")
    photos: list[dict[str, Any]] = []
    if selected:
        rows = conn.execute("SELECT * FROM photos WHERE gallery_id = ? ORDER BY sort_order, id", (selected,)).fetchall()
        photos = [row_to_photo(row) for row in rows]
    return {"galleries": galleries, "selected_gallery_id": selected, "photos": photos}


def share_record(conn: sqlite3.Connection, token: str) -> tuple[sqlite3.Row, sqlite3.Row] | None:
    row = conn.execute(
        """
        SELECT s.*, g.title, g.source_label, g.status
        FROM shares s
        JOIN galleries g ON g.id = s.gallery_id
        WHERE s.token = ? AND s.enabled = 1 AND g.status = 'active'
        """,
        (token,),
    ).fetchone()
    if not row:
        return None
    expires = clean_text(row["expires_at"], 80)
    if expires:
        try:
            expires_dt = datetime.fromisoformat(expires)
            if expires_dt.tzinfo is None:
                expires_dt = expires_dt.replace(tzinfo=datetime.now().astimezone().tzinfo)
            if expires_dt < datetime.now().astimezone():
                return None
        except ValueError:
            return None
    gallery = conn.execute("SELECT * FROM galleries WHERE id = ?", (row["gallery_id"],)).fetchone()
    return row, gallery


def write_access_log(handler: BaseHTTPRequestHandler, token: str, gallery_id: str, kind: str) -> None:
    """共有アクセスログ（トークンは先頭 10 文字のみ記録。全文は残さない）。"""
    RUN_ROOT.mkdir(parents=True, exist_ok=True)
    event = {
        "ts": now_iso(),
        "token_prefix": token[:10],
        "gallery_id": gallery_id,
        "kind": kind,
        "ip": handler.client_address[0],
        "user_agent": clean_text(handler.headers.get("User-Agent"), 300),
    }
    with ACCESS_LOG.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(event, ensure_ascii=False) + "\n")


def extract_rows_from_gallery_html(path: Path) -> list[dict[str, Any]]:
    """`const rows = [ ... ];` を持つ HTML から写真メタデータ一覧を取り出す。"""
    text = path.read_text(encoding="utf-8")
    marker = "const rows = "
    start = text.find(marker)
    if start < 0:
        raise ValueError("const rows data not found")
    start += len(marker)
    end = text.find("];", start)
    if end < 0:
        raise ValueError("rows data end not found")
    return json.loads(text[start:end + 1])


def convert_heic(source: Path, target: Path) -> bool:
    """HEIC/HEIF を JPEG へ変換。成功したら True。外部コンバーダ→Pillow の順で試し、
    どちらも駄目なら False（呼び出し側が原ファイルをコピーする）。"""
    if CONFIG["heic_converter"]:
        try:
            cmd = CONFIG["heic_converter"].replace("{src}", str(source)).replace("{dst}", str(target))
            subprocess.run(cmd, shell=True, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return target.exists()
        except Exception:
            pass
    if Image is not None:
        try:
            with Image.open(source) as im:
                im.convert("RGB").save(target, "JPEG", quality=90)
            return True
        except Exception:
            pass
    return False


def copy_or_convert_image(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    if source.suffix.lower() in {".heic", ".heif"}:
        if not convert_heic(source, target):
            shutil.copy2(source, target)
    else:
        shutil.copy2(source, target)


def create_thumb(source: Path, target: Path, max_px: int | None = None) -> None:
    """サムネイル生成。Pillow があれば縮小、無ければ元のファイルをコピーにフォールバック。"""
    target.parent.mkdir(parents=True, exist_ok=True)
    max_px = CONFIG["thumb_max_px"] if max_px is None else max_px
    if Image is not None and source.suffix.lower() not in {".gif"}:
        try:
            with Image.open(source) as im:
                im.thumbnail((max_px, max_px))
                if im.mode not in {"RGB", "L"}:
                    im.convert("RGB").save(target)
                else:
                    im.save(target)
            if target.exists() and target.stat().st_size > 0:
                return
        except Exception:
            pass
    shutil.copy2(source, target)


def import_gallery_html(source_path: Path, title: str, source_label: str = "") -> dict[str, Any]:
    rows = extract_rows_from_gallery_html(source_path)
    source_root = source_path.parent.resolve()
    gallery_title = title or source_path.parent.parent.name
    prepared: list[dict[str, Any]] = []
    missing: list[str] = []
    for index, row in enumerate(rows, start=1):
        image_src = clean_text(row.get("image_src"), 500)
        thumb_src = clean_text(row.get("thumb_src"), 500)
        if not image_src:
            missing.append(f"row {index}: image_src empty")
            continue
        original_source = (source_root / image_src).resolve()
        if source_root not in original_source.parents:
            raise ValueError(f"image_src は元フォルダ内にありません: {image_src}")
        if original_source.suffix.lower() not in IMAGE_EXTENSIONS:
            raise ValueError(f"image_src が画像ファイルではありません: {image_src}")
        if not original_source.exists() or not original_source.is_file():
            missing.append(f"row {index}: {image_src} not found")
            continue
        thumb_source = None
        if thumb_src:
            thumb_candidate = (source_root / thumb_src).resolve()
            if source_root not in thumb_candidate.parents:
                raise ValueError(f"thumb_src は元フォルダ内にありません: {thumb_src}")
            if thumb_candidate.exists() and thumb_candidate.is_file():
                thumb_source = thumb_candidate
        prepared.append({"row": row, "image_src": image_src, "thumb_source": thumb_source})
    seen_original: set[str] = set()
    seen_thumb: set[str] = set()
    for index, item in enumerate(prepared, start=1):
        original_name = Path(item["image_src"]).name
        thumb_name = Path(item["thumb_source"].name).name if item["thumb_source"] is not None else original_name
        if original_name in seen_original:
            original_name = f"{index:04d}_{original_name}"
        while original_name in seen_original:
            original_name = f"x_{original_name}"
        seen_original.add(original_name)
        if thumb_name in seen_thumb:
            thumb_name = f"{index:04d}_{thumb_name}"
        while thumb_name in seen_thumb:
            thumb_name = f"x_{thumb_name}"
        seen_thumb.add(thumb_name)
        item["original_name"] = original_name
        item["thumb_name"] = thumb_name
    with connect() as conn:
        backup = backup_db("before-import-html")
        gallery_id = unique_gallery_id(conn, gallery_title)
        now = now_iso()
        order = conn.execute("SELECT COALESCE(MAX(sort_order), 0) + 10 FROM galleries").fetchone()[0]
        conn.execute(
            "INSERT INTO galleries(id, title, source_label, sort_order, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
            (gallery_id, gallery_title, source_label or str(source_path), order, now, now),
        )
        conn.execute(
            "INSERT INTO shares(gallery_id, token, enabled, expires_at, created_at, updated_at) VALUES (?, ?, 0, ?, ?, ?)",
            (gallery_id, new_token(), default_expiry(), now, now),
        )
        original_dir = gallery_asset_dir(gallery_id) / "original"
        thumb_dir = gallery_asset_dir(gallery_id) / "thumb"
        original_dir.mkdir(parents=True, exist_ok=True)
        thumb_dir.mkdir(parents=True, exist_ok=True)
        for index, item in enumerate(prepared, start=1):
            row = item["row"]
            original_source = (source_root / item["image_src"]).resolve()
            thumb_source = item["thumb_source"]
            copy_or_convert_image(original_source, original_dir / item["original_name"])
            if thumb_source is not None:
                shutil.copy2(thumb_source, thumb_dir / item["thumb_name"])
            else:
                create_thumb(original_source, thumb_dir / item["thumb_name"])
            conn.execute(
                """
                INSERT INTO photos(
                  gallery_id, filename, original_name, thumb_name, relative_path,
                  category, recommended_use, visual_note, priority, cautions,
                  in_select, unique_index, sort_order, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    gallery_id,
                    clean_text(row.get("filename"), 300) or item["original_name"],
                    item["original_name"],
                    item["thumb_name"],
                    clean_text(row.get("relative_path"), 500),
                    clean_text(row.get("category"), 300),
                    clean_text(row.get("recommended_use"), 500),
                    clean_text(row.get("visual_note"), 2000),
                    clean_text(row.get("priority"), 80),
                    clean_text(row.get("cautions"), 1000),
                    clean_text(row.get("in_select"), 80),
                    clean_text(row.get("unique_index"), 80),
                    index,
                    now,
                ),
            )
        count = conn.execute("SELECT count(*) FROM photos WHERE gallery_id = ?", (gallery_id,)).fetchone()[0]
        conn.execute(
            "INSERT INTO imports(gallery_id, source_path, kind, imported_at, photo_count, note) VALUES (?, ?, 'gallery-html', ?, ?, ?)",
            (gallery_id, str(source_path), now, count, backup),
        )
        return {"gallery_id": gallery_id, "photo_count": count, "backup": backup, "missing": missing}


def import_image_folder(source_path: Path, title: str, source_label: str = "") -> dict[str, Any]:
    files = sorted(path for path in source_path.iterdir() if path.is_file() and path.suffix.lower() in IMAGE_EXTENSIONS)
    if not files:
        raise ValueError("image files not found")
    gallery_title = title or source_path.name
    with connect() as conn:
        backup = backup_db("before-import-folder")
        gallery_id = unique_gallery_id(conn, gallery_title)
        now = now_iso()
        order = conn.execute("SELECT COALESCE(MAX(sort_order), 0) + 10 FROM galleries").fetchone()[0]
        conn.execute(
            "INSERT INTO galleries(id, title, source_label, sort_order, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
            (gallery_id, gallery_title, source_label or str(source_path), order, now, now),
        )
        conn.execute(
            "INSERT INTO shares(gallery_id, token, enabled, expires_at, created_at, updated_at) VALUES (?, ?, 0, ?, ?, ?)",
            (gallery_id, new_token(), default_expiry(), now, now),
        )
        original_dir = gallery_asset_dir(gallery_id) / "original"
        thumb_dir = gallery_asset_dir(gallery_id) / "thumb"
        original_dir.mkdir(parents=True, exist_ok=True)
        thumb_dir.mkdir(parents=True, exist_ok=True)
        # JPEG 原本の名前を先に予約し、変換後の重複と既存ファイルを避ける。
        reserved = {p.name.casefold() for p in files if p.suffix.lower() not in {".heic", ".heif"}}
        used = {p.name.casefold() for p in original_dir.iterdir()}
        for index, source in enumerate(files, start=1):
            original_name = source.name
            if source.suffix.lower() in {".heic", ".heif"}:
                original_name = f"{source.stem}.jpg"
            unavailable = used | reserved if source.suffix.lower() in {".heic", ".heif"} else used
            candidate = Path(original_name)
            serial = 2
            while original_name.casefold() in unavailable:
                original_name = f"{candidate.stem}_{serial}{candidate.suffix}"
                serial += 1
            used.add(original_name.casefold())
            thumb_name = f"{index:04d}_{Path(original_name).stem}.jpg"
            copy_or_convert_image(source, original_dir / original_name)
            create_thumb(original_dir / original_name, thumb_dir / thumb_name)
            conn.execute(
                """
                INSERT INTO photos(
                  gallery_id, filename, original_name, thumb_name, relative_path,
                  sort_order, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (gallery_id, source.name, original_name, thumb_name, source.name, index, now),
            )
        archive_path = archive_imported_inbox_folder(source_path, gallery_id)
        conn.execute(
            "INSERT INTO imports(gallery_id, source_path, kind, imported_at, photo_count, note) VALUES (?, ?, 'image-folder', ?, ?, ?)",
            (gallery_id, str(source_path), now, len(files), f"{backup}; moved_to={archive_path}"),
        )
        return {"gallery_id": gallery_id, "photo_count": len(files), "backup": backup, "moved_to": archive_path}


def import_inbox_folders() -> dict[str, Any]:
    folders = inbox_image_folders()
    if not folders:
        raise ValueError("inbox 内に取り込める画像フォルダがありません。")
    imported: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    for source_path in folders:
        try:
            source_label = f"inbox/{source_path.relative_to(INBOX_ROOT.resolve())}"
            result = import_image_folder(source_path, "", source_label)
            imported.append({"folder": source_path.name, **result})
        except Exception as exc:
            errors.append({"folder": source_path.name, "error": str(exc)})
    if not imported:
        message = errors[0]["error"] if errors else "inbox 内の画像フォルダを取り込めませんでした。"
        raise ValueError(message)
    return {
        "gallery_id": imported[-1]["gallery_id"],
        "gallery_count": len(imported),
        "photo_count": sum(int(item["photo_count"]) for item in imported),
        "imports": imported,
        "errors": errors,
    }


def asset_path(gallery_id: str, kind: str, filename: str) -> Path:
    if kind not in {"original", "thumb"}:
        raise ValueError("invalid asset kind")
    name = safe_component(filename)
    root = gallery_asset_dir(gallery_id) / kind
    path = (root / name).resolve()
    if root.resolve() not in path.parents:
        raise ValueError("invalid asset path")
    if not path.exists() or not path.is_file():
        raise FileNotFoundError("asset not found")
    return path


def serve_asset(handler: BaseHTTPRequestHandler, gallery_id: str, kind: str, filename: str, cache: str = "private, max-age=3600") -> None:
    path = asset_path(gallery_id, kind, filename)
    content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    bytes_response(handler, 200, path.read_bytes(), content_type, cache)


def public_share_html(token: str) -> str:
    safe_token = html.escape(token, quote=True)
    return f"""<!doctype html>
<html lang="ja">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Photo Gallery</title>
  <link rel="stylesheet" href="/share.css">
</head>
<body data-share-token="{safe_token}">
  <header>
    <h1 id="galleryTitle">Photo Gallery</h1>
    <div id="meta" class="meta"></div>
    <div class="filters">
      <input id="q" type="search" placeholder="検索: ファイル名・用途・メモ">
      <select id="category"><option value="">カテゴリすべて</option></select>
      <select id="use"><option value="">用途すべて</option></select>
      <select id="priority"><option value="">優先度すべて</option><option>A</option><option>B</option><option>C</option></select>
      <select id="select"><option value="">選定すべて</option><option value="yes">選定のみ</option><option value="no">非選定のみ</option></select>
    </div>
  </header>
  <main>
    <div id="summary" class="summary"></div>
    <section id="grid" class="grid" aria-live="polite"></section>
  </main>
  <dialog id="viewer">
    <div class="modal-head">
      <strong id="viewerTitle"></strong>
      <button id="closeViewer">閉じる</button>
    </div>
    <img id="viewerImage" class="modal-img" alt="">
  </dialog>
  <script src="/share.js"></script>
</body>
</html>
"""


class Handler(BaseHTTPRequestHandler):
    # ソケット読取の上限（接続だけしてリクエストを送らないクライアントへの対策）
    timeout = 30

    def log_message(self, fmt: str, *args: Any) -> None:
        return  # リクエストログは出さない（アクセスログは共有側のみ）

    def do_GET(self) -> None:
        init_db()
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            if path == "/api/health":
                with connect() as conn:
                    count = conn.execute("SELECT count(*) FROM galleries").fetchone()[0]
                json_response(self, 200, {
                    "ok": True,
                    "service": "gallery",
                    "version": SERVICE_VERSION,
                    "galleries": count,
                })
                return
            if path == "/api/state":
                gallery_id = clean_text(parse_qs(parsed.query).get("gallery", [""])[0], 100)
                with connect() as conn:
                    json_response(self, 200, {"ok": True, **gallery_payload(conn, gallery_id or None)})
                return
            if path.startswith("/api/asset/"):
                _, _, _, gallery_id, kind, filename = path.split("/", 5)
                serve_asset(self, gallery_id, kind, filename)
                return
            if path in ("/", "/index.html"):
                self._serve_static("index.html", "text/html; charset=utf-8")
                return
            if path == "/app.js":
                self._serve_static("app.js", "application/javascript; charset=utf-8")
                return
            if path == "/style.css":
                self._serve_static("style.css", "text/css; charset=utf-8")
                return
            if path == "/share.css":
                self._serve_static("share.css", "text/css; charset=utf-8")
                return
            if path == "/share.js":
                self._serve_static("share.js", "application/javascript; charset=utf-8")
                return
            if path.startswith("/share/"):
                parts = path.strip("/").split("/")
                if len(parts) == 2:
                    token = parts[1]
                    with connect() as conn:
                        record = share_record(conn, token)
                        if not record:
                            bytes_response(self, 404, b"Share link is disabled or expired.", "text/plain; charset=utf-8", "no-store")
                            return
                        share, gallery = record
                        write_access_log(self, token, gallery["id"], "page")
                    bytes_response(self, 200, public_share_html(token).encode("utf-8"), "text/html; charset=utf-8", "no-store")
                    return
                if len(parts) == 3 and parts[2] == "data":
                    token = parts[1]
                    with connect() as conn:
                        record = share_record(conn, token)
                        if not record:
                            json_response(self, 404, {"ok": False, "error": "この共有リンクは無効か期限切れです。"})
                            return
                        share, gallery = record
                        rows = conn.execute("SELECT * FROM photos WHERE gallery_id = ? ORDER BY sort_order, id", (gallery["id"],)).fetchall()
                        write_access_log(self, token, gallery["id"], "data")
                        json_response(self, 200, {
                            "ok": True,
                            "gallery": dict(gallery),
                            "share": {"expires_at": share["expires_at"]},
                            "photos": [public_row_to_photo(row, token) for row in rows],
                        })
                    return
                if len(parts) == 5 and parts[2] == "asset":
                    token, kind, filename = parts[1], parts[3], parts[4]
                    with connect() as conn:
                        record = share_record(conn, token)
                        if not record:
                            bytes_response(self, 404, b"Share link is disabled or expired.", "text/plain; charset=utf-8", "no-store")
                            return
                        _share, gallery = record
                        write_access_log(self, token, gallery["id"], f"asset-{kind}")
                        serve_asset(self, gallery["id"], kind, filename, "private, max-age=3600")
                    return
            json_response(self, 404, {"ok": False, "error": "見つかりません。"})
        except (ValueError, FileNotFoundError):
            json_response(self, 404, {"ok": False, "error": "見つかりません。"})
        except Exception as exc:
            print(f"[gallery] internal error: {type(exc).__name__}", file=sys.stderr)
            json_response(self, 500, {"ok": False, "error": "内部エラーが発生しました。時間をおいて再試行してください。"})

    def _serve_static(self, name: str, content_type: str) -> None:
        path = (STATIC_ROOT / name).resolve()
        if STATIC_ROOT.resolve() not in path.parents or not path.is_file():
            json_response(self, 404, {"ok": False, "error": "見つかりません。"})
            return
        bytes_response(self, 200, path.read_bytes(), content_type, "public, max-age=300")

    def do_POST(self) -> None:
        init_db()
        parsed = urlparse(self.path)
        try:
            payload = read_json(self)
            if parsed.path == "/api/import-html":
                source_path = Path(clean_text(payload.get("source_path"), 1000))
                if not source_path.exists() or source_path.name != "index.html":
                    raise ValueError("gallery index.html not found")
                result = import_gallery_html(source_path, clean_text(payload.get("title"), 200), clean_text(payload.get("source_label"), 500))
                json_response(self, 200, {"ok": True, **result})
                return
            if parsed.path == "/api/import-folder":
                if payload.get("inbox_folder") or payload.get("source_path"):
                    source_path = inbox_folder_from_value(clean_text(payload.get("inbox_folder") or payload.get("source_path"), 1000))
                    source_label = f"inbox/{source_path.relative_to(INBOX_ROOT.resolve())}"
                    result = import_image_folder(source_path, clean_text(payload.get("title"), 200), source_label)
                else:
                    result = import_inbox_folders()
                json_response(self, 200, {"ok": True, **result})
                return
            if parsed.path == "/api/share-update":
                gallery_id = clean_text(payload.get("gallery_id"), 100)
                if not SAFE_ID_RE.fullmatch(gallery_id):
                    raise ValueError("invalid gallery id")
                if type(payload.get("enabled")) is not bool:
                    raise ValueError("共有の有効・無効を指定してください。")
                enabled = int(payload["enabled"])
                expires_at = clean_text(payload.get("expires_at"), 100)
                if not expires_at and enabled:
                    expires_at = default_expiry()
                note = clean_text(payload.get("note"), 500)
                regenerate = bool(payload.get("regenerate"))
                with connect() as conn:
                    if not conn.in_transaction:
                        conn.execute("BEGIN IMMEDIATE")
                    row = conn.execute("SELECT * FROM shares WHERE gallery_id = ?", (gallery_id,)).fetchone()
                    if not row:
                        conn.rollback()
                        raise ValueError("share row not found")
                    # 照合: 共有設定が画面表示後に変わっていければ 409（二重保存防止）
                    if payload.get("share_version") != share_version(gallery_id, row["updated_at"]):
                        conn.rollback()
                        json_response(self, 409, {"ok": False, "error": "共有設定が変わりました。画面を再読み込みして確認してください。"})
                        return
                    token = new_token() if regenerate else row["token"]
                    backup = backup_db("before-share-update")
                    conn.execute(
                        "UPDATE shares SET token = ?, enabled = ?, expires_at = ?, note = ?, updated_at = ? WHERE gallery_id = ?",
                        (token, enabled, expires_at, note, datetime.now().astimezone().isoformat(timespec="microseconds"), gallery_id),
                    )
                    conn.commit()
                    share_url = share_url_for(token)
                    json_response(self, 200, {"ok": True, "backup": backup, "share_url": share_url, **gallery_payload(conn, gallery_id)})
                return
            if parsed.path == "/api/gallery-update":
                gallery_id = clean_text(payload.get("gallery_id"), 100)
                title = clean_text(payload.get("title"), 200)
                if not SAFE_ID_RE.fullmatch(gallery_id) or not title:
                    raise ValueError("ギャラリーIDとタイトルは必須です。")
                with connect() as conn:
                    if not conn.in_transaction:
                        conn.execute("BEGIN IMMEDIATE")
                    backup = backup_db("before-gallery-update")
                    conn.execute("UPDATE galleries SET title = ?, updated_at = ? WHERE id = ?", (title, now_iso(), gallery_id))
                    conn.commit()
                    json_response(self, 200, {"ok": True, "backup": backup, **gallery_payload(conn, gallery_id)})
                return
            json_response(self, 404, {"ok": False, "error": "見つかりません。"})
        except ValueError as exc:
            json_response(self, 400, {"ok": False, "error": str(exc)})
        except Exception as exc:
            print(f"[gallery] internal error: {type(exc).__name__}", file=sys.stderr)
            json_response(self, 500, {"ok": False, "error": "内部エラーが発生しました。時間をおいて再試行してください。"})

    def do_PUT(self) -> None:
        self.do_POST()


def share_url_for(token: str) -> str:
    base = CONFIG["public_base_url"].rstrip("/")
    if not base:
        base = f"http://127.0.0.1:{SERVER_PORT}"
    return f"{base}/share/{token}/"


SERVER_PORT = 8793


def main() -> int:
    global SERVER_PORT
    parser = argparse.ArgumentParser(description="汎用写真ギャラリーサーバ（MIT）")
    parser.add_argument("--host", default=os.environ.get("GALLERY_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("GALLERY_PORT", "8793")))
    parser.add_argument("--import-folder", default="", help="inbox 内のフォルダを 1 つ取り込んで終了")
    parser.add_argument("--title", default="")
    args = parser.parse_args()
    SERVER_PORT = args.port
    init_db()
    if args.import_folder:
        source_path = inbox_folder_from_value(args.import_folder)
        result = import_image_folder(source_path, args.title, args.import_folder)
        print(json.dumps(result, ensure_ascii=False), flush=True)
        return 0
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"Photo Gallery listening on {args.host}:{args.port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())