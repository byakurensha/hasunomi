"""純粋なドメインヘルパ（ID・日付・正規化・行状態）"""
from __future__ import annotations

from __future__ import annotations

import argparse
import fcntl
import hashlib
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unicodedata
import zipfile
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse
from xml.etree import ElementTree as ET

from constants import ACTIVE_STATUS, DELETED_STATUS, DISABLED_STATUS, ROW_ID_FIELDS, STATUS_FIELDS

def now_jst_text() -> str:
    return datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S")
XML_INVALID_RE = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u2028\u2029\ud800-\udfff\ufffe\uffff]")
def xml_safe_text(value: object) -> str:
    """XML に書けない文字を除いた文字列を返す（内容は保ち、禁止文字だけ落とす）。"""
    text = XML_INVALID_RE.sub("", str(value if value is not None else ""))
    # XML パーサ（expat）は読み込み時に CRLF → LF・単独 CR → LF に正規化する（XML 仕様）。
    # 書き込み前に同じ正規化をしないと「保存後の再読値」が書き込んだ値とずれ、
    # 内容指紋（_add_content_digest）が一致しなくなる（2026-10-07）。
    return text.replace("\r\n", "\n").replace("\r", "\n")
def html_escape(value: object) -> str:
    return html.escape(str(value or ""), quote=True)
SHEET_ID_FIELDS: dict[str, list[str]] = {
    "法要履歴": ["法要ID", "法事ID", "過去帳ID"],
    "年次申込": ["年次申込ID", "代表ID"],
    "添付メタデータ": ["添付ID"],
    "現在帳明細": ["現在帳ID", "代表ID"],
    "過去帳明細": ["過去帳ID", "代表ID"],
    "代表マスター": ["代表ID"],
}
def row_primary_id(row: dict[str, str], sheet_name: str = "") -> str:
    for field in SHEET_ID_FIELDS.get(sheet_name, []) or ROW_ID_FIELDS:
        if row.get(field):
            return row[field]
    return f"row-{row.get('__odsRowNumber') or row.get('__rowIndex') or ''}"
def value_or_blank(row: dict[str, str], field_name: str) -> str:
    return str(row.get(field_name, "") or "").strip()
def parse_int_text(value: str) -> int | None:
    normalized = value.translate(str.maketrans("０１２３４５６７８９", "0123456789"))
    digits = "".join(ch for ch in normalized if ch.isdigit())
    if not digits:
        return None
    try:
        return int(digits)
    except ValueError:
        return None
def identity_name(value: object) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(value or ""))).strip()
def identity_postal(value: object) -> str:
    return re.sub(r"\D", "", unicodedata.normalize("NFKC", str(value or "")))
def identity_address(row: dict[str, str]) -> str:
    value = unicodedata.normalize("NFKC", str(row.get("代表住所1") or "") + str(row.get("代表住所2") or ""))
    return re.sub(r"[\s\-‐‑‒–—―ー－−]+", "", value)
def duplicate_group_count(groups: dict[object, list[str]]) -> int:
    return sum(1 for values in groups.values() if len(set(values)) > 1)
def normalize_mark(mark: str) -> str:
    if mark in {"maru", "◯", "○", "あり", "記載あり"}:
        return "◯"
    return "×"
class ConflictError(ValueError):
    """他の人が先に保存していた（競合）ことを表す。HTTP 409 として返す。"""

    # 2026-10-07: 画面が「どの項目のどのノート」を直すべきか分かるように対象情報を付ける。
    # 無いと画面側が全ノートのベース値を 1 つの値で上書きしてしまう。
    def __init__(self, message: str, current_value: str = "", target: dict[str, str] | None = None):
        super().__init__(message)
        self.current_value = current_value
        self.target = target or {}
def next_id(rows: list[dict[str, str]], field: str, prefix: str, width: int) -> str:
    max_number = 0
    for row in rows:
        value = str(row.get(field, ""))
        if value.startswith(prefix):
            try:
                max_number = max(max_number, int(value[len(prefix):]))
            except ValueError:
                continue
    return f"{prefix}{max_number + 1:0{width}d}"
def append_annual_row(
    headers: dict[str, list[str]],
    sheets: dict[str, list[dict[str, str]]],
    rep_id: str,
    item_name: str,
    value: str = "×",
    reason: str = "アプリで代表者追加",
) -> dict[str, str]:
    if "年次申込" not in headers:
        # 年度は 2026-09-14 に廃止（ユーザー判断: 過去の申込は CRM で見ない）。
        headers["年次申込"] = ["年次申込ID", "代表ID", "年次項目", "申込状態", "元データ内容", "備考", *STATUS_FIELDS]
        sheets["年次申込"] = []
    add_missing_columns(headers, sheets, "年次申込", STATUS_FIELDS)
    row = {header: "" for header in headers["年次申込"]}
    row["年次申込ID"] = next_id(sheets.get("年次申込", []), "年次申込ID", "Y", 6)
    row["代表ID"] = rep_id
    row["年次項目"] = item_name
    row["申込状態"] = normalize_mark(value)
    row["状態"] = ACTIVE_STATUS
    row["状態更新日時"] = now_jst_text()
    row["状態更新理由"] = reason
    sheets["年次申込"].append(row)
    return row
def normalize_note_items(notes: object) -> list[dict[str, object]]:
    if isinstance(notes, dict):
        return [dict(value, __noteKey=key) for key, value in notes.items() if isinstance(value, dict)]
    if isinstance(notes, list):
        return [value for value in notes if isinstance(value, dict)]
    return []
def find_row(rows: list[dict[str, str]], row_id: str) -> dict[str, str] | None:
    for row in rows:
        if row_primary_id(row) == row_id:
            return row
    return None
def normalize_search_text(value: str) -> str:
    return str(value or "").translate(str.maketrans("０１２３４５６７８９ー－‐", "0123456789---")).lower().strip()
def row_active(row: dict[str, str]) -> bool:
    return str(row.get("状態", "") or ACTIVE_STATUS) not in {DELETED_STATUS, DISABLED_STATUS}
def representative_label(row: dict[str, str]) -> str:
    return value_or_blank(row, "代表者名") or value_or_blank(row, "代表ID") or "（名前なし）"
def set_row_status(row: dict[str, str], status: str, reason: str) -> None:
    row["状態"] = status
    row["状態更新日時"] = now_jst_text()
    row["状態更新理由"] = reason
def add_missing_columns(headers: dict[str, list[str]], sheets: dict[str, list[dict[str, str]]], sheet_name: str, fields: list[str]) -> None:
    if sheet_name not in headers:
        return
    for field in fields:
        if not field:
            continue
        # ヘッダも書き込み時に xml_safe_text で変換される。名前が変換されると
        # **列が黙って改名される**（例: 「\u0000__x」→「__x」は読み込みで
        # 内部行番号に上書きされ、値が消える）。変換される名前は何でも拒否する
        # （2026-10-07）。
        if xml_safe_text(field) != field:
            raise ValueError(f"項目名に XML に書けない文字が含まれています: {sheet_name} / {field!r}")
        # 「__」接頭辞はアプリ内部キー（__sentAt / __rowIndex 等）の予約プレフィックスで、
        # ODS 書き込み時に値が除去される。列を作らせると**値だけが黙って失われる**ため、
        # 項目定義・追加候補のどちらからも拒否する（2026-10-07）。
        if field.startswith("__"):
            raise ValueError(f"項目名は「__」ではじまれません（内部予約プレフィックスです）: {sheet_name} / {field}")
        if field not in headers[sheet_name]:
            headers[sheet_name].append(field)
            for row in sheets.get(sheet_name, []):
                row.setdefault(field, "")
