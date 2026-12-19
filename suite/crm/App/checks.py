"""整合性・関係性検査（health・画面用データ再生成で使用）"""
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

from constants import ANNUAL_ITEMS, ATTACHMENT_SHEET, MEMORIAL_ITEMS
from domain import duplicate_group_count, identity_address, identity_name, identity_postal

def sheet_meta(headers: dict[str, list[str]], sheets: dict[str, list[dict[str, str]]]) -> list[dict[str, object]]:
    rows = []
    for sheet, sheet_headers in headers.items():
        items = sheets.get(sheet, [])
        data_nonempty = sum(1 for row in items for header in sheet_headers if row.get(header))
        rows.append({
            "sheet": sheet,
            "headers": len(sheet_headers),
            "rows": len(items),
            "nonEmptyCellsIncludingHeader": data_nonempty + len([header for header in sheet_headers if header]),
            "nonEmptyCellsData": data_nonempty,
        })
    return rows
def relationship_checks(sheets: dict[str, list[dict[str, str]]]) -> list[dict[str, object]]:
    reps = {row.get("代表ID", "") for row in sheets.get("代表マスター", [])}
    past_ids = {row.get("過去帳ID", "") for row in sheets.get("過去帳明細", [])}
    checks = []
    for sheet in ["現在帳明細", "過去帳明細", "法要履歴", "年次申込"]:
        missing = [row for row in sheets.get(sheet, []) if row.get("代表ID") not in reps]
        checks.append({
            "sheet": sheet,
            "check": "代表ID exists in 代表マスター",
            "missing": len(missing),
            "status": "OK" if not missing else "NG",
            "sampleRows": [row.get("__odsRowNumber") for row in missing[:5]],
        })
    missing_past = [row for row in sheets.get("法要履歴", []) if row.get("過去帳ID") not in past_ids]
    checks.append({
        "sheet": "法要履歴",
        "check": "過去帳ID exists in 過去帳明細",
        "missing": len(missing_past),
        "status": "OK" if not missing_past else "NG",
        "sampleRows": [row.get("__odsRowNumber") for row in missing_past[:5]],
    })
    missing_attachments = [
        row
        for row in sheets.get(ATTACHMENT_SHEET, [])
        if row.get("対象シート") == "過去帳明細" and row.get("対象ID") not in past_ids
    ]
    checks.append({
        "sheet": ATTACHMENT_SHEET,
        "check": "対象ID exists in 過去帳明細",
        "missing": len(missing_attachments),
        "status": "OK" if not missing_attachments else "NG",
        "sampleRows": [row.get("__odsRowNumber") for row in missing_attachments[:5]],
    })
    return checks
def integrity_checks(sheets: dict[str, list[dict[str, str]]]) -> list[dict[str, object]]:
    reps = [row for row in sheets.get("代表マスター", []) if row.get("代表ID")]
    rep_ids = {row.get("代表ID", "") for row in reps}
    past = [row for row in sheets.get("過去帳明細", []) if row.get("過去帳ID")]
    past_ids = {row.get("過去帳ID", "") for row in past}

    duplicate_names: dict[str, list[str]] = defaultdict(list)
    duplicate_addresses: dict[tuple[str, str], list[str]] = defaultdict(list)
    for row in reps:
        rep_id = row.get("代表ID", "")
        name = identity_name(row.get("代表者名", ""))
        postal = identity_postal(row.get("郵便番号", ""))
        address = identity_address(row)
        if name and name not in {"名称未確認", "代表者未登録", "不明"}:
            duplicate_names[name].append(rep_id)
        if postal and address:
            duplicate_addresses[(postal, address)].append(rep_id)

    annual_keys = Counter(
        (row.get("代表ID", ""), row.get("年次項目", ""))
        for row in sheets.get("年次申込", [])
        if row.get("代表ID") in rep_ids and row.get("年次項目") in ANNUAL_ITEMS
    )
    expected_annual = len(rep_ids) * len(ANNUAL_ITEMS)
    actual_annual = sum(1 for rep_id in rep_ids for item in ANNUAL_ITEMS if annual_keys[(rep_id, item)] == 1)

    history_keys = Counter(
        (row.get("過去帳ID", ""), row.get("法事項目", ""))
        for row in sheets.get("法要履歴", [])
        if row.get("過去帳ID") in past_ids and row.get("法事項目") in MEMORIAL_ITEMS
    )
    expected_history = len(past_ids) * len(MEMORIAL_ITEMS)
    actual_history = sum(1 for past_id in past_ids for item in MEMORIAL_ITEMS if history_keys[(past_id, item)] == 1)

    id_specs = {
        "代表マスター": "代表ID",
        "現在帳明細": "現在帳ID",
        "過去帳明細": "過去帳ID",
        "法要履歴": "法要ID",
        "年次申込": "年次申込ID",
        ATTACHMENT_SHEET: "添付ID",
    }
    duplicate_ids = 0
    for sheet_name, field in id_specs.items():
        values = [row.get(field, "") for row in sheets.get(sheet_name, []) if row.get(field)]
        duplicate_ids += len(values) - len(set(values))

    empty_reps = sum(1 for row in reps if not identity_name(row.get("代表者名", "")))
    checks = [
        ("代表マスター", 0, duplicate_group_count(duplicate_names)),
        ("代表住所", 0, duplicate_group_count(duplicate_addresses)),
        ("主キー重複", 0, duplicate_ids),
        ("代表者名空欄", 0, empty_reps),
        ("年次申込4項目", expected_annual, actual_annual),
        ("法要履歴10項目", expected_history, actual_history),
    ]
    return [
        {
            "sheet": sheet,
            "expected": expected,
            "actual": actual,
            "status": "OK" if expected == actual else "NG",
        }
        for sheet, expected, actual in checks
    ]
