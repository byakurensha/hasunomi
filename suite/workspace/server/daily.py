"""デイリーノート（取得・ 秘書プロトコル追記）。"""
from __future__ import annotations

import json
import re
import sqlite3
import uuid
from datetime import datetime
from http.server import BaseHTTPRequestHandler
from typing import Any

from . import db
from .blocks import block_payload, save_blocks
from .http_util import (
    BLOCK_TEXT_MAX,
    MAX_BLOCKS_PER_PAGE,
    ApiError,
    clean_text,
    json_response,
    now_iso,
    read_json,
)

DAILY_TYPES = {"heading", "text", "bold_text", "link_card", "table", "divider"}


def validate_daily_date(value: Any) -> str:
    text = clean_text(value or datetime.now().strftime("%Y-%m-%d"), 10)
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        raise ValueError("date must be YYYY-MM-DD")
    datetime.strptime(text, "%Y-%m-%d")
    return text


def daily_page_id(note_date: str) -> str:
    return f"daily-{note_date}"


def ensure_daily_note(conn: sqlite3.Connection, note_date: str) -> str:
    """ページを確保する（無ければ作成・冒頭に heading「今日のノート」+ 空 text）。"""
    page_id = daily_page_id(note_date)
    existing = conn.execute("SELECT id FROM pages WHERE id = ?", (page_id,)).fetchone()
    if existing is not None:
        conn.execute("UPDATE pages SET title = ? WHERE id = ? AND title != ?", (note_date, page_id, note_date))
        return page_id
    ts = now_iso()
    conn.execute(
        "INSERT INTO pages (id, parent_id, icon, title, sort_order, created_at, updated_at, kind) "
        "VALUES (?, NULL, ?, ?, ?, ?, ?, 'daily')",
        (page_id, "📓", note_date, int(note_date.replace("-", "")), ts, ts),
    )
    save_blocks(
        conn, page_id,
        [{"type": "heading", "text": "今日のノート", "data": {"level": 1}}, {"type": "text", "text": ""}],
        ts,
    )
    return page_id


def daily_note_payload(conn: sqlite3.Connection, page_id: str, note_date: str) -> dict[str, Any]:
    page = conn.execute("SELECT * FROM pages WHERE id = ?", (page_id,)).fetchone()
    if page is None:
        raise ValueError("daily note not found")
    blocks = [
        block_payload(row)
        for row in conn.execute("SELECT * FROM blocks WHERE page_id = ? ORDER BY sort_order", (page_id,))
    ]
    return {"ok": True, "date": note_date, "page": pages_payload(page), "blocks": blocks, "updated_at": page["updated_at"]}


def pages_payload(page: sqlite3.Row) -> dict[str, Any]:
    from .pages import page_payload
    return page_payload(page)


def secretary_blocks_from_payload(payload: dict[str, Any], ts: str) -> tuple[list[dict[str, Any]], str, str | None]:
    """入力 JSON → 秘書メタデータ付きブロック列。上限超過は黙切り詰めではなく拒否。"""
    source = clean_text(payload.get("source") or "secretary-app", 40)
    source_event_id = clean_text(payload.get("source_event_id") or payload.get("external_id") or "", 160)
    source_type = clean_text(payload.get("source_type") or "legacy_calendar_memo", 80)
    source_calendar_id = clean_text(payload.get("source_calendar_id") or "", 180)
    source_updated_at = clean_text(payload.get("source_updated_at") or "", 80)
    source_date = clean_text(payload.get("source_date") or "", 10)
    title = clean_text(payload.get("title") or "", 300)
    items = payload.get("blocks")
    if items is None:
        raw_text = str(payload.get("text") or "")
        if len(raw_text) > BLOCK_TEXT_MAX:
            raise ValueError(f"text は {BLOCK_TEXT_MAX} 文字以内で指定してください。")
        text = clean_text(raw_text)
        if not text.strip() and not title.strip():
            raise ValueError("text, title, or blocks required")
        items = []
        if title.strip():
            items.append({"type": "heading", "text": title, "data": {"level": 2}})
        if text.strip():
            items.append({"type": "text", "text": text, "data": {}})
    if not isinstance(items, list):
        raise ValueError("blocks must be an array")
    if len(items) > 80:
        raise ValueError("blocks は 80 ブロック以内で指定してください。")
    result: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        if len(str(item.get("text") or "")) > BLOCK_TEXT_MAX:
            raise ValueError(f"blocks は 1 ブロックあたり {BLOCK_TEXT_MAX} 文字以内で指定してください。")
        block_type = clean_text(item.get("type") or "text", 32)
        if block_type not in DAILY_TYPES:
            block_type = "text"
        data = item.get("data") if isinstance(item.get("data"), dict) else {}
        data = {
            **data,
            "source": source,
            "source_type": source_type,
            "source_event_id": source_event_id,
            "source_calendar_id": source_calendar_id,
            "source_updated_at": source_updated_at,
            "source_date": source_date,
            "imported_at": ts,
        }
        result.append({"type": block_type, "text": clean_text(item.get("text") or ""), "data": data})
    if not result:
        raise ValueError("no valid blocks to append")
    return result, source_event_id, clean_text(payload.get("base_updated_at") or "", 80) or None


def parse_source_timestamp(value: str) -> datetime | None:
    """source_updated_at を寛容に解析する。解析不能なら None（比較しない）。"""
    text = (value or "").strip()
    if not text:
        return None
    candidate = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
    try:
        return datetime.fromisoformat(candidate)
    except ValueError:
        pass
    for fmt in ("%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def handle_daily_note_get(handler: BaseHTTPRequestHandler, date_text: str) -> None:
    """GET はページが無ければ作成する（統合側の dry-run はこの GET を避ける）。"""
    note_date = validate_daily_date(date_text)
    with db.connect() as conn:
        page_id = ensure_daily_note(conn, note_date)
        payload = daily_note_payload(conn, page_id, note_date)
    json_response(handler, 200, payload)


def handle_daily_note_ensure(handler: BaseHTTPRequestHandler) -> None:
    payload = read_json(handler)
    note_date = validate_daily_date(payload.get("date"))
    with db.connect() as conn:
        page_id = ensure_daily_note(conn, note_date)
        revision = db.page_revision(conn, page_id)
    json_response(handler, 200, {"ok": True, "page_id": page_id, "date": note_date, "revision": revision})


def handle_daily_note_append(handler: BaseHTTPRequestHandler, date_text: str) -> None:
    """外部追記（base_updated_at による楽観ロック・base_revision は受け付けない）。"""
    note_date = validate_daily_date(date_text)
    payload = read_json(handler)
    ts = now_iso()
    appended, source_event_id, base_updated_at = secretary_blocks_from_payload(payload, ts)
    with db.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        page_id = ensure_daily_note(conn, note_date)
        page = conn.execute("SELECT updated_at FROM pages WHERE id = ?", (page_id,)).fetchone()
        if base_updated_at and page and page["updated_at"] != base_updated_at:
            json_response(handler, 409, {
                "ok": False, "error": "conflict",
                "updated_at": page["updated_at"], "page_id": page_id,
            })
            return
        incoming_source_ts = clean_text(payload.get("source_updated_at") or "", 80)
        if source_event_id:
            stored_rows = conn.execute(
                """
                SELECT json_extract(data_json, '$.source_updated_at') AS value
                FROM blocks
                WHERE page_id = ?
                  AND (json_extract(data_json, '$.source_event_id') = ?
                    OR json_extract(data_json, '$.external_id') = ?)
                """,
                (page_id, source_event_id, source_event_id),
            ).fetchall()
            if stored_rows:
                incoming_dt = parse_source_timestamp(incoming_source_ts) if incoming_source_ts else None
                stored_dts = [parse_source_timestamp(row["value"] or "") for row in stored_rows]
                comparable = (
                    incoming_dt is not None
                    and stored_dts
                    and all(dt is not None for dt in stored_dts)
                    and all((dt.tzinfo is None) == (incoming_dt.tzinfo is None) for dt in stored_dts)
                )
                if comparable and incoming_dt < max(stored_dts):
                    result = daily_note_payload(conn, page_id, note_date)
                    result["stale_update_skipped"] = True
                    json_response(handler, 200, result)
                    return
                if not comparable:
                    result = daily_note_payload(conn, page_id, note_date)
                    result["stale_update_skipped"] = True
                    result["stale_update_detail"] = (
                        "比較不能（source_updated_at が無い/解析不能、または naive/aware が混在）— "
                        "既存の内容を保持しました（新しいタイムスタンプで再送可能）"
                    )
                    json_response(handler, 200, result)
                    return
        if source_event_id:
            conn.execute(
                """
                DELETE FROM blocks
                WHERE page_id = ?
                  AND (json_extract(data_json, '$.source_event_id') = ?
                    OR json_extract(data_json, '$.external_id') = ?)
                """,
                (page_id, source_event_id, source_event_id),
            )
        max_order = conn.execute(
            "SELECT COALESCE(MAX(sort_order), 0) AS value FROM blocks WHERE page_id = ?", (page_id,)
        ).fetchone()["value"]
        remaining = conn.execute(
            "SELECT COUNT(*) AS value FROM blocks WHERE page_id = ?", (page_id,)
        ).fetchone()["value"]
        if remaining + len(appended) > MAX_BLOCKS_PER_PAGE:
            raise ApiError(f"このページのブロック上限（{MAX_BLOCKS_PER_PAGE}）を超えます。", 400)
        for index, item in enumerate(appended):
            conn.execute(
                "INSERT INTO blocks (id, page_id, type, text, data_json, sort_order, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    uuid.uuid4().hex, page_id,
                    clean_text(item.get("type", "text"), 32),
                    clean_text(item.get("text", "")),
                    json.dumps(item.get("data", {}), ensure_ascii=False),
                    int(max_order) + 10 + index * 10,
                    ts, ts,
                ),
            )
        db.bump_page_revision(conn, page_id, ts)
        result = daily_note_payload(conn, page_id, note_date)
    json_response(handler, 200, result)