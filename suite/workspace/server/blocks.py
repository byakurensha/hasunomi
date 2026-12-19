"""ブロックの保存・page_link・本文取得（楽観ロック経路）。"""
from __future__ import annotations

import json
import sqlite3
import uuid
from http.server import BaseHTTPRequestHandler
from typing import Any

from . import db
from .http_util import (
    ALLOWED_BLOCK_TYPES,
    BLOCK_TEXT_MAX,
    MAX_BLOCKS_PER_PAGE,
    SYSTEM_EDIT_ERROR,
    ApiError,
    ConflictError,
    clean_text,
    json_response,
    now_iso,
    read_json,
    safe_link_url,
)


def block_payload(row: sqlite3.Row) -> dict[str, Any]:
    """block のキーは id, type, text, data, sort_order の 5 つだけ。"""
    try:
        data = json.loads(row["data_json"] or "{}")
    except json.JSONDecodeError:
        data = {}
    from .files import drive_folder_url  # 循環を避けるため遅延 import
    if row["type"] == "link_card" and isinstance(data, dict) and data.get("kind") == "drive_folder":
        key = str(data.get("drive_key") or "")
        if key:
            resolved = drive_folder_url(key)
            if resolved:
                data["url"] = resolved
    return {"id": row["id"], "type": row["type"], "text": row["text"], "data": data, "sort_order": row["sort_order"]}


def save_blocks(conn: sqlite3.Connection, page_id: str, blocks: list[dict[str, Any]], ts: str | None = None) -> None:
    """本文全置換（DELETE+INSERT）＋版番号進行＋履歴スナップショット＋検索索引更新。

    呼び出し側は BEGIN IMMEDIATE トランザクションの中で呼ぶ（楽観ロックの判定と一体）。
    """
    from .history import snapshot_page
    from .search import reindex_page

    ts = ts or now_iso()
    conn.execute("DELETE FROM blocks WHERE page_id = ?", (page_id,))
    for index, item in enumerate(blocks):
        data = item.get("data", {})
        if isinstance(data, dict):
            for key in ("url", "web_view_link"):
                if key in data:
                    data[key] = safe_link_url(data[key])
        conn.execute(
            "INSERT INTO blocks (id, page_id, type, text, data_json, sort_order, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                uuid.uuid4().hex,
                page_id,
                clean_text(item.get("type", "text"), 32),
                clean_text(item.get("text", "")),
                json.dumps(data, ensure_ascii=False),
                index * 10,
                ts,
                ts,
            ),
        )
    db.bump_page_revision(conn, page_id, ts)
    snapshot_page(conn, page_id, ts)
    reindex_page(conn, page_id)
    # 2026-12-16: ブロックの削除（ゴミ箱）と復元（Undo 再保存）を
    # 文書のアーカイブ状態に同期する。参照のカウントは全ページの office_file ブロック。
    from .office import sync_office_archive
    sync_office_archive(conn, ts)


def page_link_exists(conn: sqlite3.Connection, parent_id: str, page_id: str) -> bool:
    rows = conn.execute(
        "SELECT data_json FROM blocks WHERE page_id = ? AND type = 'page_link'", (parent_id,)
    ).fetchall()
    for row in rows:
        try:
            data = json.loads(row["data_json"] or "{}")
        except json.JSONDecodeError:
            data = {}
        if data.get("page_id") == page_id:
            return True
    return False


def append_page_link(conn: sqlite3.Connection, parent_id: str, page_id: str, ts: str | None = None) -> None:
    ts = ts or now_iso()
    parent = conn.execute("SELECT id FROM pages WHERE id = ? AND archived_at IS NULL", (parent_id,)).fetchone()
    page = conn.execute("SELECT id FROM pages WHERE id = ? AND archived_at IS NULL", (page_id,)).fetchone()
    if parent is None or page is None or page_link_exists(conn, parent_id, page_id):
        return
    max_order = conn.execute(
        "SELECT COALESCE(MAX(sort_order), -10) AS value FROM blocks WHERE page_id = ?", (parent_id,)
    ).fetchone()["value"]
    conn.execute(
        "INSERT INTO blocks (id, page_id, type, text, data_json, sort_order, created_at, updated_at) "
        "VALUES (?, ?, 'page_link', '', ?, ?, ?, ?)",
        (uuid.uuid4().hex, parent_id, json.dumps({"page_id": page_id}, ensure_ascii=False),
         int(max_order) + 10, ts, ts),
    )
    db.bump_page_revision(conn, parent_id, ts)


def remove_page_link(conn: sqlite3.Connection, parent_id: str | None, page_id: str) -> None:
    if not parent_id:
        return
    rows = conn.execute(
        "SELECT id, data_json FROM blocks WHERE page_id = ? AND type = 'page_link'", (parent_id,)
    ).fetchall()
    ids: list[str] = []
    for row in rows:
        try:
            data = json.loads(row["data_json"] or "{}")
        except json.JSONDecodeError:
            data = {}
        if data.get("page_id") == page_id:
            ids.append(row["id"])
    if ids:
        conn.executemany("DELETE FROM blocks WHERE id = ?", [(block_id,) for block_id in ids])
        db.bump_page_revision(conn, parent_id)


def handle_blocks_get(handler: BaseHTTPRequestHandler, page_id: str) -> None:
    """本文と版番号を同一スナップショットで返す。GET は作成・改名をしない。"""
    with db.connect() as conn:
        conn.execute("BEGIN")
        page = conn.execute("SELECT id FROM pages WHERE id = ?", (page_id,)).fetchone()
        if page is None:
            raise ApiError("Page not found.", 404)
        blocks = [
            block_payload(row)
            for row in conn.execute("SELECT * FROM blocks WHERE page_id = ? ORDER BY sort_order", (page_id,))
        ]
        revision = db.page_revision(conn, page_id)
    json_response(handler, 200, {"ok": True, "page_id": page_id, "revision": revision, "blocks": blocks})


def handle_save_blocks(handler: BaseHTTPRequestHandler, page_id: str) -> None:
    """本文全置換保存（base_revision 必須・409・BEGIN IMMEDIATE で直列化）。"""
    payload = read_json(handler)
    blocks = payload.get("blocks")
    if not isinstance(blocks, list):
        raise ValueError("blocks must be an array")
    if len(blocks) > MAX_BLOCKS_PER_PAGE:
        raise ValueError("A page cannot contain more than 1000 blocks.")
    for item in blocks:
        if not isinstance(item, dict):
            raise ValueError("blocks must contain only objects")
        if clean_text(item.get("type") or "text", 32) not in ALLOWED_BLOCK_TYPES:
            raise ValueError("unsupported block type")
        if len(str(item.get("text") or "")) > BLOCK_TEXT_MAX:
            raise ApiError(f"ブロックの文字数は {BLOCK_TEXT_MAX} 字以下にしてください。", 400)
    base_revision = payload.get("base_revision")
    if base_revision is None or isinstance(base_revision, bool):
        raise ApiError("base_revision が必要です。ページを再読み込みしてから保存してください。", 400)
    try:
        base_revision = int(base_revision)
    except (TypeError, ValueError):
        raise ValueError("base_revision must be an integer") from None
    with db.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        page = conn.execute("SELECT revision, kind FROM pages WHERE id = ?", (page_id,)).fetchone()
        if page is None:
            raise ApiError("Page not found.", 404)
        if page["kind"] == "system":
            raise ApiError(SYSTEM_EDIT_ERROR, 403)
        current = int(page["revision"] or 0)
        if base_revision != current:
            raise ConflictError(
                "他の場所でこのページが更新されています。",
                conflict="page_revision",
                page_id=page_id,
                server_revision=current,
                base_revision=base_revision,
            )
        save_blocks(conn, page_id, blocks)
        new_revision = db.page_revision(conn, page_id)
        saved_blocks = [
            block_payload(row)
            for row in conn.execute("SELECT * FROM blocks WHERE page_id = ? ORDER BY sort_order", (page_id,))
        ]
    json_response(handler, 200, {"ok": True, "revision": new_revision, "blocks": saved_blocks})