"""全体図: system ページの書き込み口と system_notes（質問・メモ）。

DESIGN: kind=system の書き込みは /api/v2/system/* のみ。loopback 直を想定。
**既定は無効**: env WORKSPACE_SYSTEMMAP_ENABLED を設定した場合のみ有効
（無効時の /api/v2/system/* は 404）。
"""
from __future__ import annotations

import json
import os
import sqlite3
import uuid
from http.server import BaseHTTPRequestHandler
from typing import Any
from urllib.parse import parse_qs

from . import db
from .blocks import block_payload, save_blocks
from .http_util import (
    ALLOWED_BLOCK_TYPES,
    BLOCK_TEXT_MAX,
    NOTE_TEXT_MAX,
    ApiError,
    ConflictError,
    clean_text,
    json_response,
    now_iso,
    read_json,
)


def system_features_enabled() -> bool:
    """system ページ/notes 機能が有効か（env WORKSPACE_SYSTEMMAP_ENABLED）。既定は無効。"""
    return bool(os.environ.get("WORKSPACE_SYSTEMMAP_ENABLED"))


def _require_system_enabled() -> None:
    if not system_features_enabled():
        raise ApiError("system 機能は無効です（WORKSPACE_SYSTEMMAP_ENABLED で有効化）。", 404)


def handle_system_pages_post(handler: BaseHTTPRequestHandler) -> None:
    """system ページの upsert（管理ツールの書き込み口・既定は無効）。

    page_id 指定＋既存 → 更新（base_revision 必須・409 と同じ規則）。
    page_id 未指定 → uuid4().hex で新規作成。既存が system でなければ 400。
    """
    _require_system_enabled()
    payload = read_json(handler)
    page_id = clean_text(payload.get("page_id") or "", 64)
    if not page_id:
        page_id = uuid.uuid4().hex
    if not db.PAGE_ID_RE.match(page_id):
        raise ValueError("page_id の形式が不正です。")
    title = clean_text(payload.get("title") or "system", 120)
    icon = clean_text(payload.get("icon") or "🪷", 8)
    # parent_id を明示的に null にすると独立ツリーのルート（全体図のルート等）を作る
    if payload.get("parent_id") is None:
        parent_id: str | None = None
    else:
        parent_id = clean_text(payload.get("parent_id") or "workspace", 80)
    blocks = payload.get("blocks")
    if blocks is None:
        blocks = []
    if not isinstance(blocks, list):
        raise ValueError("blocks must be an array")
    for item in blocks:
        if not isinstance(item, dict):
            raise ValueError("blocks must contain only objects")
        if clean_text(item.get("type") or "text", 32) not in ALLOWED_BLOCK_TYPES:
            raise ValueError("unsupported block type")
        if len(str(item.get("text") or "")) > BLOCK_TEXT_MAX:
            raise ApiError(f"ブロックの文字数は {BLOCK_TEXT_MAX} 字以下にしてください。", 400)
    base_revision = payload.get("base_revision")
    ts = now_iso()
    with db.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        existing = conn.execute("SELECT kind, revision FROM pages WHERE id = ?", (page_id,)).fetchone()
        if existing is not None and existing["kind"] != "system":
            raise ValueError("対象ページは system ページではありません。")
        if existing is not None:
            if base_revision is None or isinstance(base_revision, bool):
                raise ApiError("base_revision が必要です。", 400)
            try:
                base_revision = int(base_revision)
            except (TypeError, ValueError):
                raise ValueError("base_revision must be an integer") from None
            if base_revision != int(existing["revision"] or 0):
                raise ConflictError(
                    "他の場所でこのページが更新されています。",
                    conflict="page_revision",
                    page_id=page_id,
                    server_revision=int(existing["revision"] or 0),
                    base_revision=base_revision,
                )
            conn.execute(
                "UPDATE pages SET title = ?, icon = ?, updated_at = ? WHERE id = ?",
                (title, icon, ts, page_id),
            )
            if blocks:
                save_blocks(conn, page_id, blocks, ts)   # 版番号進行・履歴・索引込み
            else:
                # 本文なしの更新でも版番号を進める（楽観ロックを全更新経路で効かせる）
                db.bump_page_revision(conn, page_id, ts)
        else:
            if parent_id is not None:
                parent = conn.execute("SELECT id FROM pages WHERE id = ?", (parent_id,)).fetchone()
                if parent is None:
                    raise ApiError("Page not found.", 404)
            max_order = conn.execute(
                "SELECT COALESCE(MAX(sort_order), 0) AS value FROM pages WHERE parent_id IS ?", (parent_id,)
            ).fetchone()["value"]
            conn.execute(
                "INSERT INTO pages (id, parent_id, icon, title, sort_order, created_at, updated_at, kind) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, 'system')",
                (page_id, parent_id, icon, title, int(max_order) + 10, ts, ts),
            )
            if blocks:
                save_blocks(conn, page_id, blocks, ts)
        revision = db.page_revision(conn, page_id)
    json_response(handler, 200, {"ok": True, "page_id": page_id, "revision": revision})


def handle_system_pages_list(handler: BaseHTTPRequestHandler) -> None:
    _require_system_enabled()
    from .pages import page_payload_v2
    with db.connect() as conn:
        rows = conn.execute("SELECT * FROM pages WHERE kind = 'system' ORDER BY sort_order, title").fetchall()
    json_response(handler, 200, {"ok": True, "pages": [page_payload_v2(row) for row in rows]})


def note_payload(row: sqlite3.Row) -> dict[str, Any]:
    keys = row.keys()
    payload: dict[str, Any] = {
        "id": row["id"], "page_id": row["page_id"], "body": row["body"],
        "created_at": row["created_at"], "answer": row["answer"], "answered_at": row["answered_at"],
    }
    if "ai_answer" in keys:
        payload["ai_answer"] = row["ai_answer"]
        payload["ai_answered_at"] = row["ai_answered_at"]
    return payload


def handle_note_create(handler: BaseHTTPRequestHandler) -> None:
    _require_system_enabled()
    """質問・メモの投稿（外から可）。"""
    payload = read_json(handler)
    body = clean_text(payload.get("body") or "", NOTE_TEXT_MAX)
    if not body.strip():
        raise ValueError("本文を書いてください。")
    if len(str(payload.get("body") or "")) > NOTE_TEXT_MAX:
        raise ApiError(f"本文は {NOTE_TEXT_MAX} 字以内で指定してください。", 400)
    page_id = clean_text(payload.get("page_id") or "", 64) or None
    ts = now_iso()
    note_id = uuid.uuid4().hex
    with db.connect() as conn:
        if page_id is not None:
            page = conn.execute("SELECT id FROM pages WHERE id = ?", (page_id,)).fetchone()
            if page is None:
                raise ApiError("Page not found.", 404)
        conn.execute(
            "INSERT INTO system_notes (id, page_id, body, created_at) VALUES (?, ?, ?, ?)",
            (note_id, page_id, body, ts),
        )
        row = conn.execute("SELECT * FROM system_notes WHERE id = ?", (note_id,)).fetchone()
    # AI 回答案は非同期で後から ai_answer に入る（失敗しても投稿自体は成功させる）
    from .ai import spawn_ai_answer
    spawn_ai_answer(note_id)
    json_response(handler, 200, {"ok": True, "note": note_payload(row)})


def handle_note_list(handler: BaseHTTPRequestHandler, raw_query: str) -> None:
    _require_system_enabled()
    qs = parse_qs(raw_query)
    page_id = (qs.get("page_id", [""])[0] or "").strip() or None
    try:
        limit = int((qs.get("limit", ["50"])[0] or "50"))
    except ValueError:
        raise ValueError("limit は整数で指定してください。") from None
    if limit < 1 or limit > 200:
        raise ValueError("limit は 1〜200 で指定してください。")
    with db.connect() as conn:
        if page_id is not None:
            rows = conn.execute(
                "SELECT * FROM system_notes WHERE page_id = ? ORDER BY created_at, rowid LIMIT ?",
                (page_id, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM system_notes ORDER BY created_at, rowid LIMIT ?", (limit,)
            ).fetchall()
    json_response(handler, 200, {"ok": True, "notes": [note_payload(row) for row in rows]})


def handle_note_delete(handler: BaseHTTPRequestHandler, note_id: str) -> None:
    _require_system_enabled()
    """検証・E2E メモの片付け口。loopback 直のみ。

    公開経路（X-Workspace-Public: 1）は app.py の do_DELETE で先に 403 を返す（多層防御の 1 層目）。
    nginx は DELETE を通すため、公開経路での削除はサーバ側のこのガードで止める。
    """
    with db.connect() as conn:
        row = conn.execute("SELECT id FROM system_notes WHERE id = ?", (note_id,)).fetchone()
        if row is None:
            raise ApiError("Note not found.", 404)
        conn.execute("DELETE FROM system_notes WHERE id = ?", (note_id,))
    json_response(handler, 200, {"ok": True, "deleted": note_id})


def handle_note_answer(handler: BaseHTTPRequestHandler, note_id: str) -> None:
    _require_system_enabled()
    """回答（管理側で確認して返す）。"""
    payload = read_json(handler)
    answer = clean_text(payload.get("answer") or "", NOTE_TEXT_MAX)
    if not answer.strip():
        raise ValueError("回答を書いてください。")
    if len(str(payload.get("answer") or "")) > NOTE_TEXT_MAX:
        raise ApiError(f"回答は {NOTE_TEXT_MAX} 字以内で指定してください。", 400)
    ts = now_iso()
    with db.connect() as conn:
        row = conn.execute("SELECT * FROM system_notes WHERE id = ?", (note_id,)).fetchone()
        if row is None:
            raise ApiError("Note not found.", 404)
        conn.execute(
            "UPDATE system_notes SET answer = ?, answered_at = ? WHERE id = ?", (answer, ts, note_id)
        )
        row = conn.execute("SELECT * FROM system_notes WHERE id = ?", (note_id,)).fetchone()
    json_response(handler, 200, {"ok": True, "note": note_payload(row)})