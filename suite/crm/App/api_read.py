"""読み取り API のロジック（health・search・detail・memorial-pdf）"""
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

from constants import PDF_FONT_FAMILY, SERVICE_VERSION
from domain import find_row, html_escape, normalize_search_text, parse_int_text, representative_label, row_active, value_or_blank
from ods_io import active_view, app_data_ods_hash, ensure_status_columns, read_ods, sha256

def era_year_text(year: int, month: int, day: int) -> str | None:
    eras = [
        ("令和", 2019, 5, 1),
        ("平成", 1989, 1, 8),
        ("昭和", 1926, 12, 25),
        ("大正", 1912, 7, 30),
        ("明治", 1868, 1, 25),
    ]
    for name, start_year, start_month, start_day in eras:
        if (year, month, day) >= (start_year, start_month, start_day):
            era_year = year - start_year + 1
            return f"{name}{'元' if era_year == 1 else era_year}年"
    return None
def death_date_text(row: dict[str, str]) -> str:
    year_text = value_or_blank(row, "命日年")
    month_text = value_or_blank(row, "命日月")
    day_text = value_or_blank(row, "命日日")
    if not any([year_text, month_text, day_text]):
        return ""
    year = parse_int_text(year_text)
    month = parse_int_text(month_text)
    day = parse_int_text(day_text)
    if year and month and day:
        era = era_year_text(year, month, day)
        if era:
            return f"{era}{month}月{day}日"
    parts = [year_text, month_text, day_text]
    labels = ["年", "月", "日"]
    return "".join(f"{part}{label}" for part, label in zip(parts, labels) if part)
def pdf_file_name(row: dict[str, str]) -> str:
    name = value_or_blank(row, "俗名") or value_or_blank(row, "戒名") or value_or_blank(row, "過去帳ID") or "deceased"
    safe_name = "".join(ch for ch in name if ch not in '\\/:*?"<>|').strip() or "deceased"
    return f"houji-{safe_name}.pdf"
def libreoffice_command() -> str:
    for candidate in [
        "libreoffice",
        "soffice",
        "/Applications/LibreOffice.app/Contents/MacOS/soffice",
    ]:
        if candidate.startswith("/") and Path(candidate).exists():
            return candidate
        resolved = shutil.which(candidate)
        if resolved:
            return resolved
    raise RuntimeError("LibreOfficeが見つかりません")
def memorial_pdf_html(past: dict[str, str], rep: dict[str, str] | None) -> str:
    death_date = death_date_text(past)
    zokumyo = value_or_blank(past, "俗名")
    zokumyo_kana = value_or_blank(past, "俗名ふりがな")
    kaimyo = value_or_blank(past, "戒名")
    kaimyo_kana = value_or_blank(past, "戒名ふりがな")
    age = value_or_blank(past, "行年")
    note = value_or_blank(past, "備考")
    rep_name = value_or_blank(rep or {}, "代表者名")
    zokumyo_display = f"{zokumyo}（{zokumyo_kana}）" if zokumyo and zokumyo_kana else zokumyo or zokumyo_kana
    kaimyo_display = f"{kaimyo}（{kaimyo_kana}）" if kaimyo and kaimyo_kana else kaimyo or kaimyo_kana
    rows = [
        ("命日", death_date),
        ("俗名（ふりがな）", zokumyo_display),
        ("戒名（ふりがな）", kaimyo_display),
        ("行年", age),
        ("備考", note),
    ]
    detail_rows = "\n".join(
        f"<tr><th>{html_escape(label)}</th><td>{html_escape(value) or '&nbsp;'}</td></tr>"
        for label, value in rows
    )
    subtitle = f"施主・代表者: {rep_name}" if rep_name else "施主・代表者: 未登録"
    generated = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M")
    return f"""<!doctype html>
<html lang="ja">
<head>
  <meta charset="utf-8">
  <style>
    @page {{ size: A4; margin: 14mm; }}
    * {{
      box-sizing: border-box;
      font-family: "{PDF_FONT_FAMILY}", sans-serif !important;
    }}
    body {{
      font-family: "{PDF_FONT_FAMILY}", sans-serif;
      color: #1f2528;
      line-height: 1.45;
      font-size: 10.5pt;
    }}
    .meta {{ color: #667277; font-size: 9pt; font-weight: 300; }}
    h1 {{ font-family: "{PDF_FONT_FAMILY}", sans-serif !important; font-size: 20pt; margin: 0 0 3mm; font-weight: 700; }}
    h2 {{ font-family: "{PDF_FONT_FAMILY}", sans-serif !important; font-size: 12pt; margin: 7mm 0 2mm; font-weight: 700; border-bottom: 1px solid #cfd7d8; padding-bottom: 1mm; }}
    table {{ width: 100%; border-collapse: collapse; margin-top: 5mm; }}
    th, td {{ border-bottom: 1px solid #d7ddde; padding: 2mm; text-align: left; vertical-align: top; }}
    th {{ width: 32%; color: #4c5a5f; font-weight: 300; }}
    td {{ font-size: 12pt; font-weight: 700; }}
    .kana {{ font-weight: 300; }}
    .footer {{ margin-top: 5mm; font-size: 8pt; color: #7a8589; font-weight: 300; }}
  </style>
</head>
<body>
  <div class="meta">{html_escape(generated)} 作成</div>
  <h1>法事持参資料</h1>
  <div class="meta">{html_escape(subtitle)}</div>

  <h2>故人情報</h2>
  <table>{detail_rows}</table>

  <div class="footer">寺院顧客管理</div>
</body>
</html>
"""
def render_memorial_pdf(ods_path: Path, past_id: str) -> tuple[bytes, str]:
    headers, sheets = read_ods(ods_path)
    ensure_status_columns(headers, sheets)
    _, visible_sheets = active_view(headers, sheets)
    past = find_row(visible_sheets.get("過去帳明細", []), past_id)
    if past is None:
        raise ValueError(f"PDF作成対象が見つかりません: {past_id}")
    rep = find_row(visible_sheets.get("代表マスター", []), past.get("代表ID", ""))
    source_html = memorial_pdf_html(past, rep)
    with tempfile.TemporaryDirectory(prefix="customer-admin-pdf-") as tmp:
        tmp_path = Path(tmp)
        html_path = tmp_path / "memorial.html"
        pdf_path = tmp_path / "memorial.pdf"
        profile_path = tmp_path / "lo-profile"
        html_path.write_text(source_html, encoding="utf-8")
        result = subprocess.run(
            [
                libreoffice_command(),
                "--headless",
                f"-env:UserInstallation=file://{profile_path}",
                "--convert-to",
                "pdf",
                "--outdir",
                str(tmp_path),
                str(html_path),
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=30,
            check=False,
        )
        if result.returncode != 0 or not pdf_path.exists():
            raise RuntimeError(f"PDF作成に失敗しました: {result.stderr.strip() or result.stdout.strip()}")
        return pdf_path.read_bytes(), pdf_file_name(past)
def public_customer_summary(rep: dict[str, str]) -> dict[str, str]:
    return {
        "id": value_or_blank(rep, "代表ID"),
        "display_name": representative_label(rep),
        "name": value_or_blank(rep, "代表者名"),
        "kana": value_or_blank(rep, "ふりがな"),
        "address": " ".join(part for part in [value_or_blank(rep, "代表住所1"), value_or_blank(rep, "代表住所2")] if part),
        "phone": value_or_blank(rep, "代表電話番号"),
        "email": value_or_blank(rep, "メールアドレス"),
        "note": value_or_blank(rep, "備考"),
    }
def representative_search_blob(rep: dict[str, str], current_rows: list[dict[str, str]]) -> str:
    values = [
        value_or_blank(rep, "代表ID"),
        value_or_blank(rep, "代表者名"),
        value_or_blank(rep, "ふりがな"),
        value_or_blank(rep, "郵便番号"),
        value_or_blank(rep, "代表住所1"),
        value_or_blank(rep, "代表住所2"),
        value_or_blank(rep, "代表電話番号"),
        value_or_blank(rep, "メールアドレス"),
        value_or_blank(rep, "備考"),
    ]
    for row in current_rows:
        values.extend(
            [
                value_or_blank(row, "氏名"),
                value_or_blank(row, "ふりがな"),
                value_or_blank(row, "住所"),
                value_or_blank(row, "電話番号"),
                value_or_blank(row, "備考"),
            ]
        )
    return normalize_search_text(" ".join(values))
def customer_search_payload(ods_path: Path, body: dict[str, object]) -> dict[str, object]:
    query = normalize_search_text(str(body.get("query") or ""))
    if not query:
        raise ValueError("検索語がありません")
    try:
        limit = min(max(int(body.get("limit") or 10), 1), 10)
    except (TypeError, ValueError):
        limit = 10
    headers, sheets = read_ods(ods_path)
    del headers
    reps = [row for row in sheets.get("代表マスター", []) if row_active(row)]
    current_by_rep: dict[str, list[dict[str, str]]] = {}
    for row in sheets.get("現在帳明細", []):
        if row_active(row):
            current_by_rep.setdefault(value_or_blank(row, "代表ID"), []).append(row)
    matches: list[dict[str, str]] = []
    for rep in reps:
        rep_id = value_or_blank(rep, "代表ID")
        blob = representative_search_blob(rep, current_by_rep.get(rep_id, []))
        if query in blob:
            matches.append(public_customer_summary(rep))
            if len(matches) >= limit:
                break
    return {"ok": True, "results": matches, "count": len(matches), "limit": limit}
def public_current_member(row: dict[str, str]) -> dict[str, str]:
    return {
        "id": value_or_blank(row, "現在帳ID"),
        "name": value_or_blank(row, "氏名"),
        "kana": value_or_blank(row, "ふりがな"),
        "relationship": value_or_blank(row, "代表者との関係"),
        "address": value_or_blank(row, "住所"),
        "phone": value_or_blank(row, "電話番号"),
        "note": value_or_blank(row, "備考"),
    }
def customer_detail_payload(ods_path: Path, body: dict[str, object]) -> dict[str, object]:
    customer_id = str(body.get("id") or body.get("customer_id") or "").strip()
    if not customer_id:
        raise ValueError("顧客IDがありません")
    headers, sheets = read_ods(ods_path)
    del headers
    rep = None
    for row in sheets.get("代表マスター", []):
        if row_active(row) and value_or_blank(row, "代表ID") == customer_id:
            rep = row
            break
    if rep is None:
        raise ValueError("対象顧客が見つかりません")
    current_rows = [
        public_current_member(row)
        for row in sheets.get("現在帳明細", [])
        if row_active(row) and value_or_blank(row, "代表ID") == customer_id
    ]
    customer = public_customer_summary(rep)
    customer["members_count"] = str(len(current_rows))
    return {"ok": True, "customer": customer, "members": current_rows[:10]}
def health_payload(app_state: "AppState") -> dict[str, object]:
    """「本当に使えるか」を返す。

    単に ok:true を返すだけでは**台帳が壊れていても何も変わらない**。
    ここでは台帳が読めるか・画面用データが台帳と一致しているかまで見る。
    """
    checks: dict[str, object] = {}
    ods_ok = False
    row_count = 0
    detail = ""
    try:
        headers, sheets = read_ods(app_state.ods_path)
        row_count = sum(len(rows) for rows in sheets.values())
        ods_ok = True
    except Exception as exc:
        detail = f"{type(exc).__name__}: {str(exc)[:200]}"
    checks["odsReadable"] = ods_ok
    checks["appDataExists"] = app_state.app_data_path.is_file()
    checks["reportExists"] = app_state.report_path.is_file()

    current_hash = sha256(app_state.ods_path) if ods_ok else ""
    embedded_hash = app_data_ods_hash(app_state.app_data_path)
    checks["appDataMatchesOds"] = bool(current_hash and embedded_hash and current_hash == embedded_hash)

    ready = bool(ods_ok and checks["appDataExists"])
    payload: dict[str, object] = {
        "ok": ods_ok,
        # service/version は標準形。既存キー（ok/ready/checks/odsPath/appDataPath/
        # rowCount/lastSaveAt）は外部の監視・運用ツールが読むため互換用に残す。
        "service": "crm",
        "version": SERVICE_VERSION,
        "ready": ready,
        "checks": checks,
        "odsPath": str(app_state.ods_path),
        "appDataPath": str(app_state.app_data_path),
        "rowCount": row_count,
        "lastSaveAt": app_state.last_save_at,
    }
    if detail:
        payload["error"] = detail
    return payload
