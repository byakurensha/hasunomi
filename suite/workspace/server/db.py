"""接続・スキーマ・移行番号・共通ヘルパ（DESIGN「データ」）。"""
from __future__ import annotations

import os
import re
import sqlite3
from pathlib import Path
from typing import Any

from .http_util import now_iso

# 2026-12-15: schema_version 2 = files / file_versions / wopi_locks 追加
# 2026-12-16: schema_version 3 = files.archived_at / file_versions.pruned_at /
# purge_audit 追加（ゴミ箱方式。既存データは不変・追加上のみ）。
# 2026-12-16: schema_version 4 = files.ext（種類 other の実体拡張子）と
# files/attachments の Drive 保管記録 4 列追加（「作業は Workspace、保管は Drive」方針。追加上のみ）。
SCHEMA_VERSION = 4
# 添付ディレクトリと URL が依存する page_id の形（URL 由来の値をそのままパスに使わない）
PAGE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

DB_PATH: Path = Path()
DATA_ROOT: Path = Path()
ATTACHMENT_ROOT: Path = Path()
FILES_ROOT: Path = Path()
WEB_ROOT: Path = Path()

# 起動時の軽い健全性検査で見るテーブルと必須列
REQUIRED_TABLES = ("pages", "blocks", "attachments", "page_versions", "system_notes",
                   "files", "file_versions", "wopi_locks", "purge_audit")
REQUIRED_COLUMNS = {
    "pages": ("id", "parent_id", "icon", "title", "sort_order", "created_at", "updated_at",
              "archived_at", "revision", "kind", "favorite"),
    "blocks": ("id", "page_id", "type", "text", "data_json", "sort_order", "created_at", "updated_at"),
    "attachments": ("id", "page_id", "filename", "original_name", "mime_type", "size",
                    "storage_path", "created_at",
                    "drive_saved_at", "drive_saved_key", "drive_saved_name", "drive_saved_url"),
    "files": ("id", "page_id", "name", "kind", "current_version", "created_by",
              "import_source", "archived", "archived_at", "created_at", "updated_at", "ext",
              "drive_saved_at", "drive_saved_key", "drive_saved_name", "drive_saved_url"),
    "file_versions": ("file_id", "version", "sha256", "size", "saved_by", "source",
                      "storage_path", "archived", "pruned_at", "created_at"),
    "wopi_locks": ("file_id", "lock_value", "locked_by", "created_at", "expires_at"),
}

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS pages (
    id TEXT PRIMARY KEY,
    parent_id TEXT REFERENCES pages(id),
    icon TEXT NOT NULL DEFAULT '📄',
    title TEXT NOT NULL,
    sort_order INTEGER NOT NULL DEFAULT 0,
    archived_at TEXT,
    source_url TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 0,
    kind TEXT NOT NULL DEFAULT 'page',
    favorite INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS blocks (
    id TEXT PRIMARY KEY,
    page_id TEXT NOT NULL REFERENCES pages(id) ON DELETE CASCADE,
    type TEXT NOT NULL,
    text TEXT NOT NULL DEFAULT '',
    data_json TEXT NOT NULL DEFAULT '{}',
    sort_order INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS attachments (
    id TEXT PRIMARY KEY,
    page_id TEXT REFERENCES pages(id) ON DELETE SET NULL,
    block_id TEXT REFERENCES blocks(id) ON DELETE SET NULL,
    filename TEXT NOT NULL,
    original_name TEXT NOT NULL,
    mime_type TEXT NOT NULL,
    size INTEGER NOT NULL,
    storage_path TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'workspace',
    source_url TEXT,
    created_at TEXT NOT NULL,
    drive_saved_at TEXT,
    drive_saved_key TEXT,
    drive_saved_name TEXT,
    drive_saved_url TEXT
);
CREATE TABLE IF NOT EXISTS page_versions (
    id TEXT PRIMARY KEY,
    page_id TEXT NOT NULL REFERENCES pages(id) ON DELETE CASCADE,
    revision INTEGER NOT NULL,
    title TEXT NOT NULL,
    icon TEXT NOT NULL,
    blocks_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS system_notes (
    id TEXT PRIMARY KEY,
    page_id TEXT,
    body TEXT NOT NULL,
    created_at TEXT NOT NULL,
    answer TEXT,
    answered_at TEXT,
    ai_answer TEXT,
    ai_answered_at TEXT
);
-- Office ファイルの正本と版。
-- 実体は Data/files/<file_id>/<版>.<拡張子>。削除はしない（退避のみ）。
CREATE TABLE IF NOT EXISTS files (
    id TEXT PRIMARY KEY,
    page_id TEXT REFERENCES pages(id) ON DELETE SET NULL,
    name TEXT NOT NULL,
    kind TEXT NOT NULL,
    current_version INTEGER NOT NULL DEFAULT 0,
    created_by TEXT NOT NULL DEFAULT '',
    import_source TEXT,
    archived INTEGER NOT NULL DEFAULT 0,
    archived_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    ext TEXT NOT NULL DEFAULT '',
    drive_saved_at TEXT,
    drive_saved_key TEXT,
    drive_saved_name TEXT,
    drive_saved_url TEXT
);
CREATE TABLE IF NOT EXISTS file_versions (
    file_id TEXT NOT NULL REFERENCES files(id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    size INTEGER NOT NULL,
    saved_by TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'upload',
    storage_path TEXT NOT NULL,
    archived INTEGER NOT NULL DEFAULT 0,
    pruned_at TEXT,
    created_at TEXT NOT NULL,
    PRIMARY KEY (file_id, version)
);
CREATE TABLE IF NOT EXISTS purge_audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    file_id TEXT NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT '',
    versions INTEGER NOT NULL DEFAULT 0,
    size INTEGER NOT NULL DEFAULT 0,
    archived_at TEXT,
    purged_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS wopi_locks (
    file_id TEXT PRIMARY KEY REFERENCES files(id) ON DELETE CASCADE,
    lock_value TEXT NOT NULL,
    locked_by TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);
CREATE VIRTUAL TABLE IF NOT EXISTS search_fts USING fts5(
    page_id, block_id, type, title, body, tokenize='trigram'
);
"""


class ClosingConnection(sqlite3.Connection):
    """with connect() を抜けたら接続も閉じる（旧実装と同じ）。"""

    def __exit__(self, exc_type, exc_value, traceback):  # type: ignore[no-untyped-def]
        try:
            return super().__exit__(exc_type, exc_value, traceback)
        finally:
            self.close()


def configure(db_path: str | os.PathLike, data_root: str | os.PathLike, web_root: str | os.PathLike | None = None) -> None:
    """実行時のパスを設定する（main() とテストから呼ぶ）。"""
    global DB_PATH, DATA_ROOT, ATTACHMENT_ROOT, FILES_ROOT, WEB_ROOT
    DATA_ROOT = Path(data_root).resolve()
    DB_PATH = Path(db_path)
    attachment_root = DATA_ROOT / "attachments"
    if attachment_root.is_symlink():
        raise RuntimeError(
            f"添付ルートがシンボリックリンクです（{attachment_root}）。封じ込めを保証できないため起動しません。"
        )
    resolved = attachment_root.resolve()
    if resolved != DATA_ROOT / "attachments" and DATA_ROOT not in resolved.parents:
        raise RuntimeError(f"添付ルートがデータルートの外を指しています（{resolved}）。")
    ATTACHMENT_ROOT = attachment_root
    files_root = DATA_ROOT / "files"
    if files_root.is_symlink():
        raise RuntimeError(
            f"ファイルルートがシンボリックリンクです（{files_root}）。封じ込めを保証できないため起動しません。"
        )
    files_resolved = files_root.resolve()
    if files_resolved != DATA_ROOT / "files" and DATA_ROOT not in files_resolved.parents:
        raise RuntimeError(f"ファイルルートがデータルートの外を指しています（{files_resolved}）。")
    FILES_ROOT = files_root
    WEB_ROOT = Path(web_root).resolve() if web_root else Path()


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=10, factory=ClosingConnection)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


def setup_db() -> None:
    """スキーマ作成（冪等）＋後方互換の上げ＋空 DB ならルートページを作る。"""
    DATA_ROOT.mkdir(parents=True, exist_ok=True)
    ATTACHMENT_ROOT.mkdir(parents=True, exist_ok=True)
    FILES_ROOT.mkdir(parents=True, exist_ok=True)
    with connect() as conn:
        tables = {str(row[0]) for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        conn.executescript(SCHEMA_SQL)
        if "pages" in tables:
            upgrade_existing(conn)
        from .search import ensure_search_index
        ensure_search_index(conn)
        # 2026-12-16: 起動時にゴミ箱状態を同期する
        # （参照のない文書をアーカイブ・Undo 相当の再保存で参照が戻った文書を解除）。
        from .office import sync_office_archive
        sync_office_archive(conn)
        version = int(conn.execute("PRAGMA user_version").fetchone()[0] or 0)
        if version < SCHEMA_VERSION:
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        count = conn.execute("SELECT COUNT(*) FROM pages").fetchone()[0]
        if not count:
            seed_at = now_iso()
            conn.execute(
                "INSERT OR IGNORE INTO pages (id, parent_id, icon, title, sort_order, created_at, updated_at) "
                "VALUES ('workspace', NULL, ?, 'Workspace', 0, ?, ?)",
                ("🏠", seed_at, seed_at),
            )


def upgrade_existing(conn: sqlite3.Connection) -> None:
    """旧形式（v1）DB をその場で新形式へ上げる（破壊的変更なし・追加上のみ）。

    deploy/migrate_v1_to_v2.py は「別 DB へ検証付きで作り直す」経路。これは既存 DB
    （本番の複製など）をサーバが開いたときに欠落列を補うための後方互換。
    """
    columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(pages)").fetchall()}
    if "kind" not in columns:
        conn.execute("ALTER TABLE pages ADD COLUMN kind TEXT NOT NULL DEFAULT 'page'")
    # 2026-12-16: files.archived_at / file_versions.pruned_at（後方互換・追加上のみ）
    file_columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(files)").fetchall()}
    if file_columns and "archived_at" not in file_columns:
        conn.execute("ALTER TABLE files ADD COLUMN archived_at TEXT")
    version_columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(file_versions)").fetchall()}
    if version_columns and "pruned_at" not in version_columns:
        conn.execute("ALTER TABLE file_versions ADD COLUMN pruned_at TEXT")
    # 2026-12-16: files.ext と Drive 保管記録（追加上のみ・後方互換）
    if file_columns and "ext" not in file_columns:
        conn.execute("ALTER TABLE files ADD COLUMN ext TEXT NOT NULL DEFAULT ''")
    for column in ("drive_saved_at", "drive_saved_key", "drive_saved_name", "drive_saved_url"):
        if file_columns and column not in file_columns:
            conn.execute(f"ALTER TABLE files ADD COLUMN {column} TEXT")
    attachment_columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(attachments)").fetchall()}
    if attachment_columns:
        for column in ("drive_saved_at", "drive_saved_key", "drive_saved_name", "drive_saved_url"):
            if column not in attachment_columns:
                conn.execute(f"ALTER TABLE attachments ADD COLUMN {column} TEXT")
    if "favorite" not in columns:
        conn.execute("ALTER TABLE pages ADD COLUMN favorite INTEGER NOT NULL DEFAULT 0")
    note_columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(system_notes)").fetchall()}
    if "ai_answer" not in note_columns:
        conn.execute("ALTER TABLE system_notes ADD COLUMN ai_answer TEXT")
    if "ai_answered_at" not in note_columns:
        conn.execute("ALTER TABLE system_notes ADD COLUMN ai_answered_at TEXT")
    # ALTER で追加された行も含めて daily-* に kind を付ける（冪等）
    conn.execute("UPDATE pages SET kind = 'daily' WHERE kind = 'page' AND id LIKE 'daily-%'")


def page_revision(conn: sqlite3.Connection, page_id: str) -> int:
    """ページの現在の版番号を読む（存在しないページは 0）。"""
    row = conn.execute("SELECT revision FROM pages WHERE id = ?", (page_id,)).fetchone()
    if row is None:
        return 0
    return int(row["revision"] or 0)


def bump_page_revision(conn: sqlite3.Connection, page_id: str, ts: str | None = None) -> None:
    """本文・リンクを変更したページの版番号を進める（前提・全経路がここを通る）。"""
    conn.execute(
        "UPDATE pages SET revision = revision + 1, updated_at = ? WHERE id = ?",
        (ts or now_iso(), page_id),
    )


def contained_in(path: Path, root: Path) -> bool:
    try:
        resolved = path.resolve()
        base = root.resolve()
    except OSError:
        return False
    return resolved == base or base in resolved.parents


def database_health(deep: bool = False) -> dict[str, Any]:
    """readiness を返す（。既定は軽い検査）。"""
    info: dict[str, Any] = {"ok": False}
    try:
        with connect() as conn:
            tables = {str(row[0]) for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            missing = [name for name in REQUIRED_TABLES if name not in tables]
            info["tables_ok"] = not missing
            info["missing_tables"] = missing
            if deep:
                missing_columns = {}
                for table, columns in REQUIRED_COLUMNS.items():
                    if table not in tables:
                        continue
                    present = {str(row[1]) for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
                    absent = [name for name in columns if name not in present]
                    if absent:
                        missing_columns[table] = absent
                info["missing_columns"] = missing_columns
                integrity = str(conn.execute("PRAGMA integrity_check").fetchone()[0])
                violations = len(conn.execute("PRAGMA foreign_key_check").fetchall())
                info["integrity"] = integrity
                info["foreign_key_violations"] = violations
                info["ok"] = not missing and not missing_columns and integrity == "ok" and violations == 0
            else:
                conn.execute("SELECT count(*) FROM pages").fetchone()
                info["ok"] = not missing
    except Exception as exc:  # noqa: BLE001 - readiness は例外を握って ok=false を返す
        info["ok"] = False
        info["error"] = type(exc).__name__
    info["deep"] = deep
    return info