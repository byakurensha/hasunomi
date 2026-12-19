"""ページの履歴（page_versions・保存ごとのスナップショット・50 版上限）。"""
from __future__ import annotations

import json
import sqlite3
import uuid
from http.server import BaseHTTPRequestHandler
from typing import Any

from . import db
from .blocks import block_payload, save_blocks
from .http_util import (
    ApiError,
    ConflictError,
    json_response,
    now_iso,
    read_json,
)

VERSION_LIMIT = 50


def snapshot_page(conn: sqlite3.Connection, page_id: str, ts: str | None = None) -> None:
    """保存のたびにページ全体のスナップショットを残す（古い方から 50 版まで保持）。

    save_blocks（本文全置換）と復元経路から呼ばれる。日次追記（外部append）は
    「保存」ではなく追記なのでスナップショット対象にしない。
    """
    ts = ts or now_iso()
    page = conn.execute("SELECT title, icon, revision FROM pages WHERE id = ?", (page_id,)).fetchone()
    if page is None:
        return
    rows = conn.execute(
        "SELECT type, text, data_json FROM blocks WHERE page_id = ? ORDER BY sort_order", (page_id,)
    ).fetchall()
    blocks = []
    for row in rows:
        try:
            data = json.loads(row["data_json"] or "{}")
        except json.JSONDecodeError:
            data = {}
        blocks.append({"type": row["type"], "text": row["text"], "data": data})
    conn.execute(
        "INSERT INTO page_versions (id, page_id, revision, title, icon, blocks_json, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (uuid.uuid4().hex, page_id, int(page["revision"]), page["title"], page["icon"],
         json.dumps(blocks, ensure_ascii=False), ts),
    )
    conn.execute(
        """
        DELETE FROM page_versions
        WHERE page_id = ? AND id NOT IN (
            SELECT id FROM page_versions WHERE page_id = ? ORDER BY rowid DESC LIMIT ?
        )
        """,
        (page_id, page_id, VERSION_LIMIT),
    )


def handle_versions_list(handler: BaseHTTPRequestHandler, page_id: str) -> None:
    with db.connect() as conn:
        page = conn.execute("SELECT revision FROM pages WHERE id = ?", (page_id,)).fetchone()
        if page is None:
            raise ApiError("Page not found.", 404)
        rows = conn.execute(
            "SELECT id, revision, created_at, title, icon, blocks_json FROM page_versions "
            "WHERE page_id = ? ORDER BY revision DESC, rowid DESC",
            (page_id,),
        ).fetchall()
    versions = []
    for row in rows:
        try:
            count = len(json.loads(row["blocks_json"] or "[]"))
        except json.JSONDecodeError:
            count = 0
        versions.append({"id": row["id"], "revision": row["revision"],
                         "created_at": row["created_at"], "title": row["title"], "icon": row["icon"], "block_count": count})
    json_response(handler, 200, {"ok": True, "page_id": page_id, "revision": int(page["revision"]),
                                 "versions": versions})


def handle_version_get(handler: BaseHTTPRequestHandler, page_id: str, version_id: str) -> None:
    with db.connect() as conn:
        page = conn.execute("SELECT * FROM pages WHERE id = ?", (page_id,)).fetchone()
        if page is None:
            raise ApiError("Page not found.", 404)
        row = conn.execute(
            "SELECT * FROM page_versions WHERE id = ? AND page_id = ?", (version_id, page_id)
        ).fetchone()
        if row is None:
            raise ApiError("Version not found.", 404)
    try:
        blocks = json.loads(row["blocks_json"] or "[]")
    except json.JSONDecodeError:
        blocks = []
    from .pages import page_payload_v2
    json_response(handler, 200, {
        "ok": True,
        "version": {"id": row["id"], "revision": row["revision"], "created_at": row["created_at"]},
        "page": {"title": row["title"], "icon": row["icon"]},
        "blocks": blocks,
    })


def handle_version_restore(handler: BaseHTTPRequestHandler, page_id: str, version_id: str) -> None:
    """過去版を現在の本文として復元する（楽観ロックと同じ規則）。"""
    payload = read_json(handler)
    base_revision = payload.get("base_revision")
    if base_revision is None or isinstance(base_revision, bool):
        raise ApiError("base_revision が必要です。ページを再読み込みしてから操作してください。", 400)
    try:
        base_revision = int(base_revision)
    except (TypeError, ValueError):
        raise ValueError("base_revision must be an integer") from None
    with db.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        page = conn.execute("SELECT revision, kind, archived_at FROM pages WHERE id = ?", (page_id,)).fetchone()
        if page is None:
            raise ApiError("Page not found.", 404)
        if page["kind"] == "system" or page["archived_at"] is not None:
            raise ApiError("このページは復元できません。", 403)
        row = conn.execute(
            "SELECT blocks_json FROM page_versions WHERE id = ? AND page_id = ?", (version_id, page_id)
        ).fetchone()
        if row is None:
            raise ApiError("Version not found.", 404)
        current = int(page["revision"] or 0)
        if base_revision != current:
            raise ConflictError(
                "他の場所でこのページが更新されています。",
                conflict="page_revision",
                page_id=page_id,
                server_revision=current,
                base_revision=base_revision,
            )
        try:
            blocks = json.loads(row["blocks_json"])
        except (json.JSONDecodeError, TypeError):
            raise ApiError("保存済み版のデータが不正です。", 400) from None
        if not isinstance(blocks, list) or not all(isinstance(b, dict) for b in blocks):
            raise ApiError("保存済み版のデータが不正です。", 400)
        save_blocks(conn, page_id, blocks)   # 版番号進行・新版スナップショット・索引更新込み
        new_revision = db.page_revision(conn, page_id)
        saved_blocks = [
            block_payload(r)
            for r in conn.execute("SELECT * FROM blocks WHERE page_id = ? ORDER BY sort_order", (page_id,))
        ]
    json_response(handler, 200, {"ok": True, "revision": new_revision, "blocks": saved_blocks})