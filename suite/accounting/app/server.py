#!/usr/bin/env python3
"""accounting-server.py — 汎用会計アプリ（MIT ライセンス・標準ライブラリのみ）

内部管理アプリを汎用化し直した小規模な複式簿記ヘルパー。
機能: 口座・分類・取引（手入力/soft delete）・証憑アップロード（OCR なし）・
現金実査・期首残高・年度締め・監査ログ・整合性検査・CSV 出力。

外部連携（OCR・银行・カード・会計 SaaS 等）は**すべて既定で無効**。
ENABLE_INTEGRATIONS を true にしても、実装された連携先は無い（拡張の枠のみ）。

起動:
    python3 app/server.py --host 127.0.0.1 --port 8790
    ACCOUNTING_DEMO_SEED=1 python3 app/server.py   # 架空のデモデータで起動

設定は下の CONFIG と環境変数 ACCOUNTING_* で行う。
"""
from __future__ import annotations

# ---------------------------------------------------------------------------
# CONFIG 節（ここの値と環境変数 ACCOUNTING_* が設定のすべて）
# ---------------------------------------------------------------------------
import os
from pathlib import Path

CONFIG = {
    "host": os.environ.get("ACCOUNTING_HOST", "127.0.0.1"),
    "port": int(os.environ.get("ACCOUNTING_PORT", "8790")),
    "data_dir": Path(os.environ.get("ACCOUNTING_DATA_DIR", Path(__file__).resolve().parents[1] / "data")),
    # 年度の開始月（4 = 4 月開始）。1〜12。
    "fiscal_start_month": int(os.environ.get("ACCOUNTING_FISCAL_START_MONTH", "4")),
    # 外部連携の有効化（既定 False）。実装された連携先は無い。
    "enable_integrations": os.environ.get("ACCOUNTING_ENABLE_INTEGRATIONS", "0") == "1",
    # 起動時に架空デモデータを投入するか（既定 False）。
    "demo_seed": os.environ.get("ACCOUNTING_DEMO_SEED", "0") == "1",
    "app_version": "1.0.0",
}

MAX_UPLOAD_BYTES = 20 * 1024 * 1024
MAX_JSON_BYTES = 2 * 1024 * 1024
ALLOWED_RECEIPT_EXT = {".jpg", ".jpeg", ".png", ".webp", ".pdf"}

import argparse
import csv
import hashlib
import io
import json
import mimetypes
import re
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from email import policy
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse

APP_ROOT = Path(__file__).resolve().parents[1]
STATIC_ROOT = APP_ROOT / "static"

DB_PATH = CONFIG["data_dir"] / "accounting.sqlite3"
RECEIPTS_ROOT = CONFIG["data_dir"] / "receipts"
CLOSINGS_ROOT = CONFIG["data_dir"] / "closings"

REQUIRED_TABLES = (
    "accounts", "categories", "transactions", "receipts",
    "cash_counts", "opening_balances", "audit_events", "annual_closings",
)


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def fiscal_year_for(date_str: str) -> int:
    """日付（YYYY-MM-DD）から年度を返す。fiscal_start_month 月開始。"""
    year = int(date_str[:4])
    month = int(date_str[5:7])
    return year if month >= CONFIG["fiscal_start_month"] else year - 1


def fiscal_year_range(fy: int) -> tuple[str, str]:
    """年度 fy の日付範囲 [start, end) を YYYY-MM-DD で返す。"""
    m = CONFIG["fiscal_start_month"]
    if m > 1:
        return (f"{fy}-{m:02d}-01", f"{fy + 1}-{m:02d}-01")
    return (f"{fy}-01-01", f"{fy + 1}-01-01")


# ---------------------------------------------------------------------------
# DB
# ---------------------------------------------------------------------------
_SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL UNIQUE,
  type TEXT NOT NULL DEFAULT 'cash',
  status TEXT NOT NULL DEFAULT 'active',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS categories (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL UNIQUE,
  type TEXT NOT NULL CHECK (type IN ('income', 'expense', 'both')),
  memo TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'active',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS transactions (
  id INTEGER PRIMARY KEY,
  account_id INTEGER NOT NULL REFERENCES accounts(id),
  transacted_on TEXT NOT NULL,
  direction TEXT NOT NULL CHECK (direction IN ('income', 'expense')),
  amount INTEGER NOT NULL CHECK (amount >= 0),
  description TEXT NOT NULL DEFAULT '',
  category_id INTEGER REFERENCES categories(id),
  status TEXT NOT NULL DEFAULT 'classified'
    CHECK (status IN ('unclassified', 'classified', 'outside', 'transfer')),
  memo TEXT NOT NULL DEFAULT '',
  deleted INTEGER NOT NULL DEFAULT 0 CHECK (deleted IN (0, 1)),
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tx_date ON transactions(transacted_on);
CREATE TABLE IF NOT EXISTS receipts (
  id INTEGER PRIMARY KEY,
  receipt_id TEXT NOT NULL UNIQUE,
  fiscal_year INTEGER NOT NULL,
  stored_filename TEXT NOT NULL,
  original_filename TEXT NOT NULL,
  mime_type TEXT NOT NULL,
  size INTEGER NOT NULL,
  sha256 TEXT NOT NULL,
  payment_method TEXT NOT NULL DEFAULT 'unknown'
    CHECK (payment_method IN ('unknown', 'cash', 'card')),
  document_date TEXT NOT NULL DEFAULT '',
  memo TEXT NOT NULL DEFAULT '',
  registered_transaction_id INTEGER,
  uploaded_at TEXT NOT NULL,
  archived INTEGER NOT NULL DEFAULT 0,
  deleted INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_receipts_sha256 ON receipts(sha256);
CREATE TABLE IF NOT EXISTS cash_counts (
  id INTEGER PRIMARY KEY,
  fiscal_year INTEGER NOT NULL UNIQUE,
  counted_on TEXT NOT NULL,
  count_amount INTEGER NOT NULL CHECK (count_amount >= 0),
  memo TEXT NOT NULL DEFAULT '',
  recorded_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS opening_balances (
  account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
  fiscal_year INTEGER NOT NULL,
  amount INTEGER NOT NULL,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (account_id, fiscal_year)
);
CREATE TABLE IF NOT EXISTS audit_events (
  id INTEGER PRIMARY KEY,
  transaction_id INTEGER,
  event_type TEXT NOT NULL,
  body_json TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS annual_closings (
  id INTEGER PRIMARY KEY,
  fiscal_year INTEGER NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('closed', 'reopened')),
  snapshot_json TEXT NOT NULL,
  generated_at TEXT NOT NULL,
  reopen_reason TEXT NOT NULL DEFAULT ''
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_closings_closed_year
  ON annual_closings(fiscal_year) WHERE status = 'closed';
"""


def connect() -> sqlite3.Connection:
    CONFIG["data_dir"].mkdir(parents=True, exist_ok=True)
    RECEIPTS_ROOT.mkdir(parents=True, exist_ok=True)
    CLOSINGS_ROOT.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


_READY = False
_READY_LOCK = threading.Lock()


def ensure_ready() -> None:
    global _READY
    if _READY:
        return
    with _READY_LOCK:
        if _READY:
            return
        with connect() as conn:
            conn.executescript(_SCHEMA)
            conn.commit()
        if CONFIG["demo_seed"]:
            seed_demo()
        _READY = True


def audit(conn: sqlite3.Connection, event_type: str, body: dict[str, Any],
          transaction_id: int | None = None) -> None:
    conn.execute(
        "INSERT INTO audit_events(transaction_id, event_type, body_json, created_at)"
        " VALUES (?, ?, ?, ?)",
        (transaction_id, event_type, json.dumps(body, ensure_ascii=False), now_iso()),
    )


# ---------------------------------------------------------------------------
# デモシード（架空のデータのみ。実データは含めない）
# ---------------------------------------------------------------------------
def seed_demo() -> None:
    with connect() as conn:
        if conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0] > 0:
            return
        ts = now_iso()
        fy = fiscal_year_for(ts[:10])
        conn.execute("INSERT INTO accounts(name, type, created_at, updated_at)"
                     " VALUES (?, ?, ?, ?)", ("現金", "cash", ts, ts))
        conn.execute("INSERT INTO accounts(name, type, created_at, updated_at)"
                     " VALUES (?, ?, ?, ?)", ("普通預金", "bank", ts, ts))
        for name, ctype in (("消耗品費", "expense"), ("旅費交通費", "expense"),
                            ("売上", "income"), ("雑収入", "income")):
            conn.execute("INSERT INTO categories(name, type, created_at, updated_at)"
                         " VALUES (?, ?, ?, ?)", (name, ctype, ts, ts))
        cat = {str(r["name"]): int(r["id"]) for r in conn.execute("SELECT id, name FROM categories")}
        acct = {str(r["name"]): int(r["id"]) for r in conn.execute("SELECT id, name FROM accounts")}
        demo = [
            ("現金", "income", 50000, "demo: 初期入金", "雑収入"),
            ("現金", "expense", 1200, "demo: 文具購入", "消耗品費"),
            ("普通預金", "expense", 3400, "demo: 交通代", "旅費交通費"),
            ("普通預金", "income", 20000, "demo: 売上入金", "売上"),
        ]
        for i, (acct_name, direction, amount, desc, cat_name) in enumerate(demo):
            day = f"{ts[:7]}-{10 + i:02d}"
            conn.execute(
                "INSERT INTO transactions(account_id, transacted_on, direction, amount,"
                " description, category_id, memo, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (acct[acct_name], day, direction, amount, desc,
                 cat.get(cat_name), "demo seed", ts, ts),
            )
        conn.execute("INSERT INTO opening_balances(account_id, fiscal_year, amount, updated_at)"
                     " VALUES (?, ?, ?, ?)", (acct["現金"], fy, 50000, ts))
        audit(conn, "demo_seed", {"note": "架空のデモデータを投入"})
        conn.commit()


# ---------------------------------------------------------------------------
# 監査付きの書き込みヘルパー
# ---------------------------------------------------------------------------
def assert_year_open(conn: sqlite3.Connection, fiscal_year: int) -> None:
    """締め済み年度への取引変更を拒否する。"""
    row = conn.execute(
        "SELECT 1 FROM annual_closings WHERE fiscal_year = ? AND status = 'closed'",
        (fiscal_year,),
    ).fetchone()
    if row:
        raise ApiError(409, f"fiscal year {fiscal_year} is closed")


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def require_int(value: Any, field: str) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        raise ApiError(400, f"{field} must be an integer") from None


def require_date(value: Any, field: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ApiError(400, f"{field} must be YYYY-MM-DD")
    try:
        datetime.strptime(value, "%Y-%m-%d")
    except ValueError:
        raise ApiError(400, f"{field} is not a real date") from None
    return value


# ---------------------------------------------------------------------------
# API 実装
# ---------------------------------------------------------------------------
def api_state(conn: sqlite3.Connection) -> dict[str, Any]:
    def rows(sql: str, *params: Any) -> list[dict[str, Any]]:
        return [dict(r) for r in conn.execute(sql, params)]

    tx = rows(
        "SELECT t.*, a.name AS account_name, c.name AS category_name"
        " FROM transactions t JOIN accounts a ON a.id = t.account_id"
        " LEFT JOIN categories c ON c.id = t.category_id"
        " WHERE t.deleted = 0 ORDER BY t.transacted_on DESC, t.id DESC"
    )
    balances: dict[str, int] = {}
    for r in tx:
        fy = fiscal_year_for(r["transacted_on"])
        key = f"{r['account_id']}:{fy}"
        sign = 1 if r["direction"] == "income" else -1
        balances[key] = balances.get(key, 0) + sign * r["amount"]
    opening = {f"{r['account_id']}:{r['fiscal_year']}": r["amount"]
               for r in conn.execute("SELECT * FROM opening_balances")}
    for key, amount in opening.items():
        balances[key] = balances.get(key, 0) + amount
    return {
        "accounts": rows("SELECT * FROM accounts WHERE status = 'active' ORDER BY id"),
        "categories": rows("SELECT * FROM categories WHERE status = 'active' ORDER BY id"),
        "transactions": tx,
        "receipts": rows("SELECT * FROM receipts WHERE deleted = 0 AND archived = 0"
                         " ORDER BY uploaded_at DESC"),
        "cash_counts": rows("SELECT * FROM cash_counts ORDER BY fiscal_year DESC"),
        "opening_balances": rows("SELECT * FROM opening_balances"),
        "balances": balances,
        "closings": rows("SELECT id, fiscal_year, status, generated_at, reopen_reason"
                         " FROM annual_closings ORDER BY fiscal_year DESC, id DESC"),
        "audit": rows("SELECT * FROM audit_events ORDER BY id DESC LIMIT 100"),
    }


def api_create_transaction(conn: sqlite3.Connection, body: dict[str, Any]) -> dict[str, Any]:
    account_id = require_int(body.get("account_id"), "account_id")
    date = require_date(body.get("transacted_on"), "transacted_on")
    direction = body.get("direction")
    if direction not in ("income", "expense"):
        raise ApiError(400, "direction must be income|expense")
    amount = require_int(body.get("amount"), "amount")
    if amount < 0:
        raise ApiError(400, "amount must be >= 0")
    assert_year_open(conn, fiscal_year_for(date))
    ts = now_iso()
    cur = conn.execute(
        "INSERT INTO transactions(account_id, transacted_on, direction, amount,"
        " description, category_id, status, memo, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (account_id, date, direction, amount,
         str(body.get("description", "")), body.get("category_id"),
         body.get("status", "classified"), str(body.get("memo", "")), ts, ts),
    )
    audit(conn, "transaction_create", {"id": cur.lastrowid, "amount": amount,
                                       "direction": direction, "date": date}, cur.lastrowid)
    return {"id": cur.lastrowid}


def api_update_transaction(conn: sqlite3.Connection, tx_id: int, body: dict[str, Any]) -> None:
    row = conn.execute("SELECT * FROM transactions WHERE id = ?", (tx_id,)).fetchone()
    if row is None or row["deleted"]:
        raise ApiError(404, "transaction not found")
    assert_year_open(conn, fiscal_year_for(row["transacted_on"]))
    fields: list[str] = []
    params: list[Any] = []
    for key in ("description", "memo"):
        if key in body:
            fields.append(f"{key} = ?")
            params.append(str(body[key]))
    if "category_id" in body:
        fields.append("category_id = ?")
        params.append(body["category_id"])
    if "status" in body:
        if body["status"] not in ("unclassified", "classified", "outside", "transfer"):
            raise ApiError(400, "invalid status")
        fields.append("status = ?")
        params.append(body["status"])
    if not fields:
        raise ApiError(400, "nothing to update")
    fields.append("updated_at = ?")
    params.extend([now_iso(), tx_id])
    conn.execute(f"UPDATE transactions SET {', '.join(fields)} WHERE id = ?", params)
    audit(conn, "transaction_update", {"id": tx_id, "fields": sorted(body)}, tx_id)


def api_delete_transaction(conn: sqlite3.Connection, tx_id: int) -> None:
    """soft delete（行と監査は残す）。"""
    row = conn.execute("SELECT * FROM transactions WHERE id = ?", (tx_id,)).fetchone()
    if row is None or row["deleted"]:
        raise ApiError(404, "transaction not found")
    assert_year_open(conn, fiscal_year_for(row["transacted_on"]))
    conn.execute("UPDATE transactions SET deleted = 1, updated_at = ? WHERE id = ?",
                 (now_iso(), tx_id))
    audit(conn, "transaction_delete", {"id": tx_id}, tx_id)


def api_upload_receipt(conn: sqlite3.Connection, filename: str, content: bytes,
                       mime: str, body: dict[str, Any]) -> dict[str, Any]:
    if not content:
        raise ApiError(400, "empty file")
    if len(content) > MAX_UPLOAD_BYTES:
        raise ApiError(413, "file too large")
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_RECEIPT_EXT:
        raise ApiError(400, f"extension not allowed: {ext}")
    sha = hashlib.sha256(content).hexdigest()
    if conn.execute("SELECT 1 FROM receipts WHERE sha256 = ?", (sha,)).fetchone():
        raise ApiError(409, "identical file already uploaded")
    doc_date = body.get("document_date") or ""
    if doc_date:
        doc_date = require_date(doc_date, "document_date")
    payment = body.get("payment_method", "unknown")
    if payment not in ("unknown", "cash", "card"):
        raise ApiError(400, "invalid payment_method")
    ts = now_iso()
    receipt_id = uuid.uuid4().hex
    stored = f"{receipt_id}{ext}"
    (RECEIPTS_ROOT / stored).write_bytes(content)
    cur = conn.execute(
        "INSERT INTO receipts(receipt_id, fiscal_year, stored_filename, original_filename,"
        " mime_type, size, sha256, payment_method, document_date, memo, uploaded_at,"
        " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (receipt_id, fiscal_year_for(doc_date or ts[:10]), stored, filename,
         mime or (mimetypes.guess_type(filename)[0] or "application/octet-stream"),
         len(content), sha, payment, doc_date, str(body.get("memo", "")), ts, ts, ts),
    )
    audit(conn, "receipt_upload", {"id": cur.lastrowid, "sha256": sha})
    return {"id": cur.lastrowid, "sha256": sha}


def api_register_receipt_transaction(conn: sqlite3.Connection, receipt_id: int,
                                     body: dict[str, Any]) -> dict[str, Any]:
    """現金決済の証憑のみ取引登録できる（カード決済は参考資料）。"""
    row = conn.execute("SELECT * FROM receipts WHERE id = ? AND deleted = 0",
                       (receipt_id,)).fetchone()
    if row is None:
        raise ApiError(404, "receipt not found")
    if row["registered_transaction_id"]:
        raise ApiError(409, "receipt already registered")
    if row["payment_method"] != "cash":
        raise ApiError(409, "only cash receipts can be registered as transactions")
    amount = require_int(body.get("amount"), "amount")
    if amount <= 0:
        raise ApiError(400, "amount must be > 0")
    date = require_date(body.get("transacted_on") or row["document_date"] or now_iso()[:10],
                        "transacted_on")
    account_id = require_int(body.get("account_id"), "account_id")
    assert_year_open(conn, fiscal_year_for(date))
    ts = now_iso()
    cur = conn.execute(
        "INSERT INTO transactions(account_id, transacted_on, direction, amount,"
        " description, category_id, status, memo, created_at, updated_at)"
        " VALUES (?, ?, 'expense', ?, ?, ?, 'classified', ?, ?, ?)",
        (account_id, date, amount, f"receipt #{receipt_id}",
         body.get("category_id"), f"from receipt {row['receipt_id']}", ts, ts),
    )
    conn.execute("UPDATE receipts SET registered_transaction_id = ?, updated_at = ? WHERE id = ?",
                 (cur.lastrowid, ts, receipt_id))
    audit(conn, "receipt_register_transaction",
          {"receipt_id": receipt_id, "transaction_id": cur.lastrowid, "amount": amount},
          cur.lastrowid)
    return {"transaction_id": cur.lastrowid}


def api_set_cash_count(conn: sqlite3.Connection, body: dict[str, Any]) -> None:
    fy = require_int(body.get("fiscal_year"), "fiscal_year")
    counted_on = require_date(body.get("counted_on"), "counted_on")
    amount = require_int(body.get("count_amount"), "count_amount")
    if amount < 0:
        raise ApiError(400, "count_amount must be >= 0")
    conn.execute(
        "INSERT INTO cash_counts(fiscal_year, counted_on, count_amount, memo, recorded_at)"
        " VALUES (?, ?, ?, ?, ?)"
        " ON CONFLICT(fiscal_year) DO UPDATE SET counted_on = excluded.counted_on,"
        " count_amount = excluded.count_amount, memo = excluded.memo,"
        " recorded_at = excluded.recorded_at",
        (fy, counted_on, amount, str(body.get("memo", "")), now_iso()),
    )
    audit(conn, "cash_count_set", {"fiscal_year": fy, "count_amount": amount})


def api_set_opening_balance(conn: sqlite3.Connection, body: dict[str, Any]) -> None:
    """期首残高は照合ガード付き: 整数の account_id / fiscal_year / amount が必須。"""
    account_id = require_int(body.get("account_id"), "account_id")
    fy = require_int(body.get("fiscal_year"), "fiscal_year")
    amount = require_int(body.get("amount"), "amount")
    conn.execute(
        "INSERT INTO opening_balances(account_id, fiscal_year, amount, updated_at)"
        " VALUES (?, ?, ?, ?)"
        " ON CONFLICT(account_id, fiscal_year) DO UPDATE SET"
        " amount = excluded.amount, updated_at = excluded.updated_at",
        (account_id, fy, amount, now_iso()),
    )
    audit(conn, "opening_balance_set",
          {"account_id": account_id, "fiscal_year": fy, "amount": amount})


def api_generate_closing(conn: sqlite3.Connection, body: dict[str, Any]) -> dict[str, Any]:
    fy = require_int(body.get("fiscal_year"), "fiscal_year")
    existing = conn.execute(
        "SELECT 1 FROM annual_closings WHERE fiscal_year = ? AND status = 'closed'", (fy,)
    ).fetchone()
    if existing:
        raise ApiError(409, f"fiscal year {fy} already closed")
    start, end = fiscal_year_range(fy)
    snapshot = {
        "transactions": [dict(r) for r in conn.execute(
            "SELECT * FROM transactions WHERE deleted = 0"
            " AND transacted_on >= ? AND transacted_on < ?", (start, end))],
        "opening_balances": [dict(r) for r in conn.execute(
            "SELECT * FROM opening_balances WHERE fiscal_year = ?", (fy,))],
        "cash_counts": [dict(r) for r in conn.execute(
            "SELECT * FROM cash_counts WHERE fiscal_year = ?", (fy,))],
        "generated_at": now_iso(),
    }
    cur = conn.execute(
        "INSERT INTO annual_closings(fiscal_year, status, snapshot_json, generated_at)"
        " VALUES (?, 'closed', ?, ?)", (fy, json.dumps(snapshot, ensure_ascii=False), now_iso()),
    )
    (CLOSINGS_ROOT / f"closing-{fy}.json").write_text(
        json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
    audit(conn, "closing_generate", {"fiscal_year": fy, "closing_id": cur.lastrowid})
    return {"closing_id": cur.lastrowid, "fiscal_year": fy}


def api_reopen_closing(conn: sqlite3.Connection, body: dict[str, Any]) -> None:
    fy = require_int(body.get("fiscal_year"), "fiscal_year")
    reason = str(body.get("reason", ""))
    if not reason:
        raise ApiError(400, "reopen requires a reason")
    row = conn.execute(
        "SELECT id FROM annual_closings WHERE fiscal_year = ? AND status = 'closed'", (fy,)
    ).fetchone()
    if row is None:
        raise ApiError(404, "no closed closing for that year")
    conn.execute("UPDATE annual_closings SET status = 'reopened', reopen_reason = ? WHERE id = ?",
                 (reason, row["id"]))
    audit(conn, "closing_reopen", {"fiscal_year": fy, "reason": reason})


def api_export_csv(conn: sqlite3.Connection) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["id", "transacted_on", "direction", "amount", "account",
                     "category", "description", "memo", "deleted"])
    for r in conn.execute(
        "SELECT t.*, a.name AS account_name, c.name AS category_name"
        " FROM transactions t JOIN accounts a ON a.id = t.account_id"
        " LEFT JOIN categories c ON c.id = t.category_id ORDER BY t.id"
    ):
        writer.writerow([r["id"], r["transacted_on"], r["direction"], r["amount"],
                         r["account_name"], r["category_name"] or "", r["description"],
                         r["memo"], r["deleted"]])
    return buf.getvalue()


def api_integrity(conn: sqlite3.Connection) -> dict[str, Any]:
    """整合性検査。すべてのチェックが 0 なら ok。"""
    checks: dict[str, int] = {}
    checks["negative_amounts"] = conn.execute(
        "SELECT COUNT(*) FROM transactions WHERE amount < 0").fetchone()[0]
    checks["orphan_account"] = conn.execute(
        "SELECT COUNT(*) FROM transactions t LEFT JOIN accounts a ON a.id = t.account_id"
        " WHERE a.id IS NULL").fetchone()[0]
    checks["orphan_category"] = conn.execute(
        "SELECT COUNT(*) FROM transactions t LEFT JOIN categories c ON c.id = t.category_id"
        " WHERE t.category_id IS NOT NULL AND c.id IS NULL").fetchone()[0]
    checks["receipt_missing_file"] = 0
    for r in conn.execute("SELECT stored_filename FROM receipts WHERE deleted = 0"):
        if not (RECEIPTS_ROOT / r["stored_filename"]).is_file():
            checks["receipt_missing_file"] += 1
    checks["receipt_orphan_transaction"] = conn.execute(
        "SELECT COUNT(*) FROM receipts r LEFT JOIN transactions t"
        " ON t.id = r.registered_transaction_id"
        " WHERE r.registered_transaction_id IS NOT NULL AND t.id IS NULL").fetchone()[0]
    checks["opening_orphan_account"] = conn.execute(
        "SELECT COUNT(*) FROM opening_balances o LEFT JOIN accounts a ON a.id = o.account_id"
        " WHERE a.id IS NULL").fetchone()[0]
    checks["closed_year_modified"] = 0
    for r in conn.execute(
        "SELECT fiscal_year, generated_at FROM annual_closings WHERE status = 'closed'"
    ):
        n = conn.execute(
            "SELECT COUNT(*) FROM transactions WHERE deleted = 0 AND updated_at > ?",
            (r["generated_at"],)).fetchone()[0]
        checks["closed_year_modified"] += n
    checks["missing_tables"] = 0
    present = {str(row[0]) for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table'")}
    checks["missing_tables"] = len(set(REQUIRED_TABLES) - present)
    ok = all(v == 0 for v in checks.values())
    return {"ok": ok, "checks": checks}


def health_report() -> dict[str, Any]:
    result: dict[str, Any] = {
        "ok": True,
        "app": "accounting",
        "service": "accounting",
        "version": CONFIG["app_version"],
        "db": str(DB_PATH),
        "now": now_iso(),
        "integrations_enabled": CONFIG["enable_integrations"],
        "databases": {},
    }
    if DB_PATH.is_file():
        try:
            with sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True) as ro:
                present = {str(r[0]) for r in ro.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'")}
                missing = sorted(set(REQUIRED_TABLES) - present)
                result["databases"]["main"] = {
                    "exists": True, "missing_tables": missing, "ok": not missing,
                    "row_count": {t: int(ro.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0])
                                  for t in REQUIRED_TABLES if t in present},
                }
        except sqlite3.Error as exc:
            result["ok"] = False
            result["databases"]["main"] = {"exists": True, "ok": False,
                                           "error": type(exc).__name__}
    else:
        result["ok"] = False
        result["databases"]["main"] = {"exists": False, "missing_tables": list(REQUIRED_TABLES)}
    return result


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    server_version = "AccountingGeneric/" + CONFIG["app_version"]

    def log_message(self, fmt: str, *args: Any) -> None:  # 標準出力は抑える
        pass

    # -- helpers ------------------------------------------------------------
    def _send(self, status: int, body: bytes, ctype: str = "application/json") -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, status: int, obj: Any) -> None:
        self._send(status, json.dumps(obj, ensure_ascii=False).encode("utf-8"))

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_JSON_BYTES:
            raise ApiError(413, "body too large")
        if length == 0:
            return {}
        try:
            obj = json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise ApiError(400, "invalid JSON") from None
        if not isinstance(obj, dict):
            raise ApiError(400, "body must be a JSON object")
        return obj

    def _read_multipart(self) -> tuple[dict[str, bytes], dict[str, str]]:
        ctype = self.headers.get("Content-Type", "")
        if "multipart/form-data" not in ctype:
            raise ApiError(400, "expected multipart/form-data")
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_UPLOAD_BYTES + 1024 * 1024:
            raise ApiError(413, "body too large")
        raw = self.rfile.read(length)
        parser = BytesParser(policy=policy.default)
        msg = parser.parsebytes(b"Content-Type: " + ctype.encode() + b"\r\n\r\n" + raw)
        files: dict[str, bytes] = {}
        fields: dict[str, str] = {}
        for part in msg.iter_parts():
            name = part.get_param("name", header="content-disposition") or ""
            filename = part.get_filename()
            if filename:
                files[name] = part.get_payload(decode=True) or b""
            else:
                try:
                    fields[name] = part.get_content()
                except Exception:
                    fields[name] = (part.get_payload(decode=True) or b"").decode("utf-8", "replace")
        return files, fields

    # -- routing ------------------------------------------------------------
    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            ensure_ready()
            if path in ("/", "/index.html"):
                self._serve_static("index.html")
            elif path.startswith("/static/"):
                self._serve_static(path[len("/static/"):])
            elif path == "/api/health":
                self._send_json(200, health_report())
            elif path == "/api/state":
                with connect() as conn:
                    self._send_json(200, api_state(conn))
            elif path == "/api/integrity":
                with connect() as conn:
                    self._send_json(200, api_integrity(conn))
            elif path == "/api/audit":
                with connect() as conn:
                    rows = [dict(r) for r in conn.execute(
                        "SELECT * FROM audit_events ORDER BY id DESC LIMIT 200")]
                    self._send_json(200, {"events": rows})
            elif path == "/api/export.csv":
                with connect() as conn:
                    body = api_export_csv(conn).encode("utf-8-sig")
                self._send(200, body, "text/csv; charset=utf-8")
            else:
                self._send_json(404, {"error": "not found"})
        except ApiError as exc:
            self._send_json(exc.status, {"error": exc.message})
        except Exception as exc:  # 500 を隠さないが内部情報を漏らさない
            self._send_json(500, {"error": type(exc).__name__})

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)
        try:
            ensure_ready()
            with connect() as conn:
                if path == "/api/transaction":
                    self._send_json(201, api_create_transaction(conn, self._read_json()))
                elif re.fullmatch(r"/api/transaction/(\d+)/delete", path):
                    api_delete_transaction(conn, int(qs_id(path, 1)))
                    self._send_json(200, {"ok": True})
                elif path == "/api/receipts/upload":
                    files, fields = self._read_multipart()
                    if "file" not in files:
                        raise ApiError(400, "no file part")
                    filename = fields.get("filename") or "upload.bin"
                    result = api_upload_receipt(conn, filename, files["file"],
                                                self.headers.get("Content-Type", ""), fields)
                    self._send_json(201, result)
                elif re.fullmatch(r"/api/receipts/(\d+)/register-transaction", path):
                    rid = int(re.fullmatch(r"/api/receipts/(\d+)/register-transaction", path).group(1))
                    self._send_json(201, api_register_receipt_transaction(
                        conn, rid, self._read_json()))
                elif path == "/api/cash-count":
                    api_set_cash_count(conn, self._read_json())
                    self._send_json(200, {"ok": True})
                elif path == "/api/opening-balances":
                    api_set_opening_balance(conn, self._read_json())
                    self._send_json(200, {"ok": True})
                elif path == "/api/annual-closing/generate":
                    self._send_json(201, api_generate_closing(conn, self._read_json()))
                elif path == "/api/annual-closing/reopen":
                    api_reopen_closing(conn, self._read_json())
                    self._send_json(200, {"ok": True})
                elif path == "/api/category":
                    self._send_json(201, self._create_named(conn, "categories", self._read_json()))
                elif path == "/api/account":
                    self._send_json(201, self._create_named(conn, "accounts", self._read_json()))
                else:
                    self._send_json(404, {"error": "not found"})
                conn.commit()
        except ApiError as exc:
            self._send_json(exc.status, {"error": exc.message})
        except Exception:
            self._send_json(500, {"error": "internal"})

    def do_PATCH(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            ensure_ready()
            with connect() as conn:
                m = re.fullmatch(r"/api/transaction/(\d+)", path)
                if m:
                    api_update_transaction(conn, int(m.group(1)), self._read_json())
                    conn.commit()
                    self._send_json(200, {"ok": True})
                else:
                    self._send_json(404, {"error": "not found"})
        except ApiError as exc:
            self._send_json(exc.status, {"error": exc.message})
        except Exception:
            self._send_json(500, {"error": "internal"})

    # -- misc ---------------------------------------------------------------
    def _create_named(self, conn: sqlite3.Connection, table: str,
                      body: dict[str, Any]) -> dict[str, Any]:
        name = str(body.get("name", "")).strip()
        if not name:
            raise ApiError(400, "name is required")
        ts = now_iso()
        if table == "categories":
            ctype = body.get("type", "expense")
            if ctype not in ("income", "expense", "both"):
                raise ApiError(400, "invalid type")
            cur = conn.execute(
                "INSERT INTO categories(name, type, memo, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (name, ctype, str(body.get("memo", "")), ts, ts))
            audit(conn, "category_create", {"id": cur.lastrowid, "name": name})
        else:
            atype = body.get("type", "cash")
            if atype not in ("cash", "bank", "other"):
                raise ApiError(400, "invalid type")
            cur = conn.execute(
                "INSERT INTO accounts(name, type, created_at, updated_at)"
                " VALUES (?, ?, ?, ?)", (name, atype, ts, ts))
            audit(conn, "account_create", {"id": cur.lastrowid, "name": name})
        return {"id": cur.lastrowid}

    def _serve_static(self, rel: str) -> None:
        target = (STATIC_ROOT / rel).resolve()
        if not str(target).startswith(str(STATIC_ROOT.resolve())) or not target.is_file():
            self._send_json(404, {"error": "not found"})
            return
        ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        self._send(200, target.read_bytes(), ctype)


def qs_id(path: str, group: int) -> str:
    m = re.search(r"/(\d+)", path)
    return m.group(1) if m else "0"


def main() -> int:
    parser = argparse.ArgumentParser(description="generic accounting server (stdlib only)")
    parser.add_argument("--host", default=CONFIG["host"])
    parser.add_argument("--port", type=int, default=CONFIG["port"])
    parser.add_argument("--data-dir", default=str(CONFIG["data_dir"]))
    parser.add_argument("--demo-seed", action="store_true", default=CONFIG["demo_seed"])
    args = parser.parse_args()
    CONFIG["data_dir"] = Path(args.data_dir)
    CONFIG["demo_seed"] = args.demo_seed or CONFIG["demo_seed"]
    global DB_PATH, RECEIPTS_ROOT, CLOSINGS_ROOT
    DB_PATH = CONFIG["data_dir"] / "accounting.sqlite3"
    RECEIPTS_ROOT = CONFIG["data_dir"] / "receipts"
    CLOSINGS_ROOT = CONFIG["data_dir"] / "closings"
    ensure_ready()
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"accounting (generic): http://{args.host}:{args.port}/  "
          f"data-dir={CONFIG['data_dir']}  integrations=off(default)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
