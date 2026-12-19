"""ページ operations（作成・タイトル・アイコン・移動・アーカイブ・お気に入り・並べ替え）。"""
from __future__ import annotations

import sqlite3
import uuid
from http.server import BaseHTTPRequestHandler
from typing import Any

from . import db
from .blocks import append_page_link, remove_page_link, save_blocks
from .http_util import (
    SYSTEM_EDIT_ERROR,
    ApiError,
    clean_text,
    json_response,
    now_iso,
    read_json,
)


def page_payload(row: sqlite3.Row) -> dict[str, Any]:
    """8 キー＋`kind`（bootstrap に含めてよい・kind で区別）。"""
    keys = set(row.keys())
    return {
        "id": row["id"],
        "parent_id": row["parent_id"],
        "icon": row["icon"],
        "title": row["title"],
        "sort_order": row["sort_order"],
        "archived_at": row["archived_at"],
        "source_url": row["source_url"],
        "revision": int(row["revision"]) if "revision" in keys and row["revision"] is not None else 0,
        "kind": row["kind"] if "kind" in keys else "page",
    }


def page_payload_v2(row: sqlite3.Row) -> dict[str, Any]:
    """/api/v2 用（page_payload ＋ favorite）。"""
    payload = page_payload(row)
    keys = set(row.keys())
    payload["favorite"] = int(row["favorite"]) if "favorite" in keys and row["favorite"] is not None else 0
    return payload


def get_page(conn: sqlite3.Connection, page_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM pages WHERE id = ?", (page_id,)).fetchone()


def require_page(conn: sqlite3.Connection, page_id: str) -> sqlite3.Row:
    page = get_page(conn, page_id)
    if page is None:
        raise ApiError("Page not found.", 404)
    return page


def require_editable(conn: sqlite3.Connection, page_id: str) -> sqlite3.Row:
    """kind=system のページは通常 API からの編集を 403。"""
    page = require_page(conn, page_id)
    if page["kind"] == "system":
        raise ApiError(SYSTEM_EDIT_ERROR, 403)
    return page


def handle_create_page(handler: BaseHTTPRequestHandler) -> None:
    payload = read_json(handler)
    page_id = uuid.uuid4().hex
    ts = now_iso()
    title = clean_text(payload.get("title") or "Page", 120)
    parent_id = clean_text(payload.get("parent_id") or "workspace", 80)
    icon = clean_text(payload.get("icon") or "📄", 8)
    with db.connect() as conn:
        parent = conn.execute("SELECT kind FROM pages WHERE id = ?", (parent_id,)).fetchone()
        if parent is None:
            raise ApiError("Page not found.", 404)
        if parent["kind"] == "system":
            raise ApiError(SYSTEM_EDIT_ERROR, 403)
        max_order = conn.execute(
            "SELECT COALESCE(MAX(sort_order), 0) AS value FROM pages WHERE parent_id = ?", (parent_id,)
        ).fetchone()["value"]
        conn.execute(
            "INSERT INTO pages (id, parent_id, icon, title, sort_order, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (page_id, parent_id, icon, title, int(max_order) + 10, ts, ts),
        )
        save_blocks(conn, page_id, [{"type": "text", "text": ""}], ts)
        append_page_link(conn, parent_id, page_id, ts)
        revision = db.page_revision(conn, page_id)
    json_response(handler, 200, {"ok": True, "page_id": page_id, "revision": revision})


def _save_metadata(handler: BaseHTTPRequestHandler, page_id: str, field: str) -> None:
    from .history import snapshot_page
    from .search import reindex_page

    payload = read_json(handler)
    if field == "title":
        value = clean_text(payload.get("title") or "Page", 120)
    else:
        value = clean_text(payload.get("icon") or "📄", 8)
    with db.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        page = require_editable(conn, page_id)
        if page["archived_at"] is not None:
            raise ApiError("Page not found.", 404)
        previous = page["revision"]
        if not isinstance(payload.get("expected"), str):
            raise ApiError("変更前の情報がありません。画面を再読み込みしてください。", 400)
        if page[field] != payload["expected"] and page[field] != value:
            raise ApiError("他の画面で変更されています。入力内容を控えて再読み込みしてください。", 409)
        if page[field] != value:
            ts = now_iso()
            # 移行されたページ等、現在の版が未記録なら変更前も残す。
            if not conn.execute("SELECT 1 FROM page_versions WHERE page_id=? AND revision=?",
                                (page_id, previous)).fetchone():
                snapshot_page(conn, page_id, ts)
            sql = "UPDATE pages SET title=? WHERE id=?" if field == "title" else "UPDATE pages SET icon=? WHERE id=?"
            conn.execute(sql, (value, page_id))
            db.bump_page_revision(conn, page_id, ts)
            snapshot_page(conn, page_id, ts)
            if field == "title":
                reindex_page(conn, page_id)
        revision = db.page_revision(conn, page_id)
    json_response(handler, 200, {"ok": True, field: value, "previous_revision": previous, "revision": revision})


def handle_title(handler: BaseHTTPRequestHandler, page_id: str) -> None:
    if page_id == "workspace" or page_id.startswith("daily-"):
        raise ValueError("This page title cannot be changed.")
    _save_metadata(handler, page_id, "title")


def handle_icon(handler: BaseHTTPRequestHandler, page_id: str) -> None:
    _save_metadata(handler, page_id, "icon")


def handle_move_page(handler: BaseHTTPRequestHandler, page_id: str) -> None:
    if page_id == "workspace" or page_id.startswith("daily-"):
        raise ValueError("This page cannot be moved.")
    payload = read_json(handler)
    parent_id = clean_text(payload.get("parent_id") or "workspace", 80)
    if parent_id == page_id or parent_id.startswith("daily-"):
        raise ValueError("Invalid move target.")
    with db.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        page = conn.execute(
            "SELECT id, parent_id, kind FROM pages WHERE id = ? AND archived_at IS NULL", (page_id,)
        ).fetchone()
        parent = conn.execute("SELECT id, kind FROM pages WHERE id = ? AND archived_at IS NULL", (parent_id,)).fetchone()
        if page is None or parent is None:
            raise ValueError("Page or target not found.")
        if page["kind"] == "system" or parent["kind"] == "system":
            raise ApiError(SYSTEM_EDIT_ERROR, 403)
        old_parent_id = page["parent_id"]
        current = parent_id
        while current:
            if current == page_id:
                raise ValueError("Cannot move a page into its own child.")
            row = conn.execute("SELECT parent_id FROM pages WHERE id = ?", (current,)).fetchone()
            current = row["parent_id"] if row else None
        max_order = conn.execute(
            "SELECT COALESCE(MAX(sort_order), 0) AS value FROM pages WHERE parent_id = ?", (parent_id,)
        ).fetchone()["value"]
        conn.execute(
            "UPDATE pages SET parent_id = ?, sort_order = ?, updated_at = ? WHERE id = ?",
            (parent_id, int(max_order) + 10, now_iso(), page_id),
        )
        if old_parent_id != parent_id:
            remove_page_link(conn, old_parent_id, page_id)
            append_page_link(conn, parent_id, page_id)
    json_response(handler, 200, {"ok": True})


def handle_archive(handler: BaseHTTPRequestHandler, page_id: str) -> None:
    with db.connect() as conn:
        page = require_editable(conn, page_id)
        archive_page(conn, page)
    json_response(handler, 200, {"ok": True})


def archive_page(conn: sqlite3.Connection, page: sqlite3.Row) -> None:
    page_id = page["id"]
    if page_id == "workspace":
        raise ValueError("Workspace root cannot be deleted.")
    if page["archived_at"] is not None:
        raise ValueError("Page not found or already archived.")
    ts = now_iso()
    remove_page_link(conn, page["parent_id"], page_id)
    conn.execute("UPDATE pages SET archived_at = ?, updated_at = ? WHERE id = ?", (ts, ts, page_id))
    # 2026-12-16: ページをアーカイブしたら中の文書もアーカイブされる
    # （アーカイブ済みページのブロックは参照として数えない）。
    from .office import sync_office_archive
    sync_office_archive(conn, ts)


def handle_restore(handler: BaseHTTPRequestHandler, page_id: str) -> None:
    with db.connect() as conn:
        page = conn.execute("SELECT * FROM pages WHERE id = ? AND archived_at IS NOT NULL", (page_id,)).fetchone()
        if page is None:
            raise ValueError("Archived page not found.")
        if page["kind"] == "system":
            raise ApiError(SYSTEM_EDIT_ERROR, 403)
        ts = now_iso()
        conn.execute("UPDATE pages SET archived_at = NULL, updated_at = ? WHERE id = ?", (ts, page_id))
        if page["parent_id"]:
            append_page_link(conn, page["parent_id"], page_id, ts)
        child_ids = conn.execute(
            "SELECT id FROM pages WHERE parent_id = ? AND archived_at IS NULL ORDER BY sort_order, title",
            (page_id,),
        ).fetchall()
        for child in child_ids:
            append_page_link(conn, page_id, child["id"], ts)
        # 2026-12-16: ページ復元で参照が復活 → 文書のアーカイブも解除。
        from .office import sync_office_archive
        sync_office_archive(conn, ts)
    json_response(handler, 200, {"ok": True})


def handle_favorite(handler: BaseHTTPRequestHandler, page_id: str) -> None:
    payload = read_json(handler)
    favorite = payload.get("favorite")
    if not isinstance(favorite, bool):
        raise ValueError("favorite は boolean で指定してください。")
    with db.connect() as conn:
        page = require_editable(conn, page_id)
        conn.execute(
            "UPDATE pages SET favorite = ?, updated_at = ? WHERE id = ?",
            (1 if favorite else 0, now_iso(), page_id),
        )
    json_response(handler, 200, {"ok": True, "page_id": page_id, "favorite": favorite})


def handle_favorites_list(handler: BaseHTTPRequestHandler) -> None:
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT * FROM pages WHERE favorite = 1 AND archived_at IS NULL ORDER BY sort_order, title"
        ).fetchall()
    json_response(handler, 200, {"ok": True, "favorites": [page_payload_v2(row) for row in rows]})


def handle_sort(handler: BaseHTTPRequestHandler, page_id: str) -> None:
    """同じ親の中の並べ替え（新装）。

    - `before_id` / `after_id`（同じ親の兄弟 id）で任意位置へ挿入。どちらも無ければ末尾。
    - `direction`（up/down）は隣接との入れ替え（従来形・残す）。
    """
    payload = read_json(handler)
    before_id = clean_text(payload.get("before_id") or "", 64) or None
    after_id = clean_text(payload.get("after_id") or "", 64) or None
    has_direction = "direction" in payload
    direction = clean_text(payload.get("direction") or "", 8)
    if has_direction and direction not in {"up", "down"}:
        raise ValueError("direction は up か down で指定してください。")
    with db.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        page = require_editable(conn, page_id)
        parent_id = page["parent_id"]
        # 同じ親の非アーカイブページを（sort_order, title）順に読む
        ordered = conn.execute(
            "SELECT id, sort_order FROM pages "
            "WHERE parent_id IS ? AND archived_at IS NULL ORDER BY sort_order, title",
            (parent_id,),
        ).fetchall()
        ids = [row["id"] for row in ordered]
        if page_id not in ids:
            raise ApiError("Page not found.", 404)
        changed = False
        if before_id or after_id:
            target_id = before_id or after_id
            if target_id == page_id:
                raise ValueError("自分自身は指定できません。")
            others = [i for i in ids if i != page_id]
            if target_id not in others:
                raise ValueError("before_id/after_id は同じ親の兄弟ページを指定してください。")
            pos = others.index(target_id) if before_id else others.index(target_id) + 1
            new_ids = others[:pos] + [page_id] + others[pos:]
            if new_ids != ids:
                for index, sibling_id in enumerate(new_ids):
                    conn.execute("UPDATE pages SET sort_order = ? WHERE id = ?", ((index + 1) * 10, sibling_id))
                changed = True
        elif has_direction:
            index = ids.index(page_id)
            target = index - 1 if direction == "up" else index + 1
            if 0 <= target < len(ids):
                neighbor_id = ids[target]
                my_order = int(page["sort_order"])
                their_order = int(ordered[target]["sort_order"])
                conn.execute("UPDATE pages SET sort_order = ? WHERE id = ?", (their_order, page_id))
                conn.execute("UPDATE pages SET sort_order = ? WHERE id = ?", (my_order, neighbor_id))
                changed = True
        else:
            # 何も指定しなければ末尾へ
            others = [i for i in ids if i != page_id]
            new_ids = others + [page_id]
            if new_ids != ids:
                for index, sibling_id in enumerate(new_ids):
                    conn.execute("UPDATE pages SET sort_order = ? WHERE id = ?", ((index + 1) * 10, sibling_id))
                changed = True
        row = conn.execute("SELECT sort_order FROM pages WHERE id = ?", (page_id,)).fetchone()
    json_response(handler, 200, {"ok": True, "page_id": page_id, "sort_order": int(row["sort_order"]), "changed": changed})