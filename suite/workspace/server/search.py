"""全文検索（FTS5 trigram・保存時に索引更新）。"""
from __future__ import annotations

import sqlite3
from http.server import BaseHTTPRequestHandler
from typing import Any
from urllib.parse import parse_qs

from . import db
from .http_util import ApiError, json_response

SEARCH_MIN_LEN = 2
SEARCH_MAX_PAGES = 50
SEARCH_MAX_MATCHES = 10
EXCERPT_LEN = 200


def reindex_page(conn: sqlite3.Connection, page_id: str) -> None:
    """ページの検索索引を作り直す（ブロック保存・タイトル変更のたびに呼ぶ）。"""
    page = conn.execute("SELECT title FROM pages WHERE id = ?", (page_id,)).fetchone()
    if page is None:
        conn.execute("DELETE FROM search_fts WHERE page_id = ?", (page_id,))
        return
    title = page["title"]
    conn.execute("DELETE FROM search_fts WHERE page_id = ?", (page_id,))
    rows = conn.execute(
        "SELECT id, type, text FROM blocks WHERE page_id = ? ORDER BY sort_order", (page_id,)
    ).fetchall()
    conn.executemany(
        "INSERT INTO search_fts (page_id, block_id, type, title, body) VALUES (?, ?, ?, ?, ?)",
        [(page_id, row["id"], row["type"], title, row["text"]) for row in rows],
    )


def ensure_search_index(conn: sqlite3.Connection) -> None:
    """索引が空でブロックがあるとき全ページを作り直す（移行直後・アップグレード直後の初回検索用）。

    保存ごとの索引更新（reindex_page）とは別経路。空索引のまま検索すると何も出ないため、
    起動時と移行時に必ず通して「索引が空＝検索不可」の状態を作らない。
    """
    fts_count = conn.execute("SELECT COUNT(*) FROM search_fts").fetchone()[0]
    if fts_count:
        return
    block_count = conn.execute("SELECT COUNT(*) FROM blocks").fetchone()[0]
    if not block_count:
        return
    page_ids = [row["id"] for row in conn.execute("SELECT id FROM pages")]
    for page_id in page_ids:
        reindex_page(conn, page_id)


def query_search(conn: sqlite3.Connection, query: str) -> list[dict[str, Any]]:
    """trigram phrase 照会。アーカイブ済みページは結果に出ない。"""
    pattern = '"' + query.replace('"', '""') + '"'
    if len(query) == 2:
        rows = conn.execute(
            """SELECT p.id AS page_id, b.id AS block_id, b.type, p.title, b.text AS body
               FROM pages p LEFT JOIN blocks b ON b.page_id = p.id
               WHERE p.archived_at IS NULL AND (instr(lower(p.title), lower(?)) OR instr(lower(b.text), lower(?)))
               ORDER BY p.updated_at DESC, p.id, b.sort_order""", (query, query))
    else:
        rows = conn.execute(
            """
            SELECT f.page_id, f.block_id, f.type, f.title, f.body, f.rank
            FROM search_fts f
            JOIN pages p ON p.id = f.page_id
            WHERE search_fts MATCH ? AND p.archived_at IS NULL
            ORDER BY f.rank, f.page_id, f.rowid
            """,
            (pattern,),
        ).fetchall()
    results: dict[str, dict[str, Any]] = {}
    for row in rows:
        page_id = row["page_id"]
        if page_id not in results:
            results[page_id] = {
                "page_id": page_id, "title": row["title"], "icon": _icon(conn, page_id), "matches": [],
            }
        entry = results[page_id]
        if len(entry["matches"]) >= SEARCH_MAX_MATCHES:
            continue
        text = row["body"] or ""
        if len(text) > EXCERPT_LEN:
            text = text[:EXCERPT_LEN]
        entry["matches"].append({"block_id": row["block_id"], "type": row["type"], "text": text})
        if len(results) >= SEARCH_MAX_PAGES:
            break
    return list(results.values())


def _icon(conn: sqlite3.Connection, page_id: str) -> str:
    row = conn.execute("SELECT icon FROM pages WHERE id = ?", (page_id,)).fetchone()
    return row["icon"] if row else "📄"


def handle_search(handler: BaseHTTPRequestHandler, raw_query: str) -> None:
    qs = parse_qs(raw_query)
    query = (qs.get("q", [""])[0] or "").strip()
    if len(query) < SEARCH_MIN_LEN:
        raise ApiError(f"検索は {SEARCH_MIN_LEN} 文字以上で指定してください。", 400)
    if len(query) > 200:
        raise ApiError("検索語が長すぎます（200 文字以内）。", 400)
    with db.connect() as conn:
        conn.execute("BEGIN")
        results = query_search(conn, query)
    json_response(handler, 200, {"ok": True, "query": query, "results": results})