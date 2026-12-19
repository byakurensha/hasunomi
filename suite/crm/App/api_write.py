"""書き込み API のロジック（save-field/check・項目定義・添付・楽観ロック 409）"""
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

from constants import ACTIVE_STATUS, ANNUAL_ITEMS, ATTACHMENT_SHEET, DELETED_STATUS, DISABLED_STATUS, EDITABLE_FIELDS, LEGACY_TOBA_ITEMS, MAX_FIELD_DEFINITIONS_PER_SAVE, MAX_FIELD_NAME_LENGTH, PROTECTED_FIELDS, RETIRED_FIELDS
from domain import ConflictError, add_missing_columns, append_annual_row, find_row, next_id, normalize_mark, now_jst_text, row_active, row_primary_id, set_row_status
from ods_io import ensure_status_columns, is_active_row

def update_field(headers: dict[str, list[str]], sheets: dict[str, list[dict[str, str]]], body: dict[str, object]) -> dict[str, object]:
    sheet_name = str(body.get("sheetName") or "")
    row_id = str(body.get("rowId") or "")
    field_name = str(body.get("fieldName") or "")
    value = str(body.get("value") or "")
    if sheet_name not in sheets:
        raise ValueError(f"対象シートが見つかりません: {sheet_name}")
    if field_name not in headers.get(sheet_name, []):
        raise ValueError(f"対象項目が見つかりません: {field_name}")
    allowed_fields = EDITABLE_FIELDS.get(sheet_name, set())
    # 2026-09-14 修正: 旧コードは末尾が `and not field_name` で、field_name が空でない限り
    # 許可リストの判定が働かず、任意の既存列を直接保存できてしまっていた。
    if field_name in PROTECTED_FIELDS or (allowed_fields and field_name not in allowed_fields):
        raise ValueError(f"この項目は直接保存できません: {field_name}")
    for row in sheets[sheet_name]:
        if row_primary_id(row, sheet_name) == row_id:
            # 2026-10-07 修正: 対象行が既に無効・削除済み（他者が削除・統合した）場合は
            # 黙って値を書き込まない。409 で知らせ、クライアントは候補を残し再読み込みを促す。
            if not is_active_row(row):
                raise ConflictError(
                    f"対象行 {sheet_name} {row_id} は既に無効または削除済みです"
                    "（他の人が先に削除・統合した可能性があります）。画面を読み直してください。",
                    current_value=str(row.get(field_name, "") or ""),
                    target={"type": "field", "sheetName": sheet_name, "rowId": row_id, "fieldName": field_name},
                )
            old_value = str(row.get(field_name, "") or "")
            # 2026-09-14: 競合検出。画面が「この値を見ていた」と申告した値（currentValue）と
            # 実際の値が違えば、他の人が先に保存している＝上書きせずに 409 で知らせる。
            expected = body.get("currentValue")
            if isinstance(expected, str) and expected != old_value:
                raise ConflictError(
                    f"他の人が先に保存していました。{sheet_name} の「{field_name}」は現在「{old_value or '（空欄）'}」です"
                    f"（あなたが画面で見たのは「{expected or '（空欄）'}」）。画面を読み直してから保存し直してください。",
                    current_value=old_value,
                    target={"type": "field", "sheetName": sheet_name, "rowId": row_id, "fieldName": field_name},
                )
            row[field_name] = value
            return {"ok": True, "type": "field", "sheetName": sheet_name, "rowId": row_id, "fieldName": field_name, "oldValue": old_value, "newValue": value}
    raise ValueError(f"対象行が見つかりません: {sheet_name} {row_id}")
def update_check(headers: dict[str, list[str]], sheets: dict[str, list[dict[str, str]]], body: dict[str, object]) -> dict[str, object]:
    kind = str(body.get("kind") or "")
    rep_id = str(body.get("repId") or "")
    item_name = str(body.get("itemName") or "")
    subject_id = str(body.get("subjectId") or "")
    value = normalize_mark(str(body.get("mark") or ""))
    if kind == "annual":
        # 2026-10-07 修正: 対象の代表が既に無効・削除済み（他者が削除・統合した）場合、
        # 孤立した年次申込行への ◯/× 書き込み・孤立行の新規追加を黙って成功にしない。
        # 409 で知らせ、クライアントは候補を保持する。
        rep_row = next((r for r in sheets.get("代表マスター", []) if r.get("代表ID") == rep_id), None)
        if rep_row is None or not is_active_row(rep_row):
            raise ConflictError(
                f"対象の代表「{rep_id}」は既に無効または削除済みです"
                "（他者が削除・統合した可能性があります）。画面を読み直してください。",
                current_value="",
                target={"type": "check", "kind": kind, "repId": rep_id, "itemName": item_name, "subjectId": ""},
            )
        for row in sheets.get("年次申込", []):
            if row.get("代表ID") == rep_id and row.get("年次項目") == item_name and is_active_row(row):
                old_value = str(row.get("申込状態", "") or "")
                base = body.get("baseValue")
                if isinstance(base, str) and normalize_mark(base) != normalize_mark(old_value):
                    raise ConflictError(
                        f"他の人が先に保存していました。年次申込「{item_name}」は現在「{normalize_mark(old_value)}」です。"
                        "画面を読み直してから保存し直してください。",
                        current_value=normalize_mark(old_value),
                        target={"type": "check", "kind": kind, "repId": rep_id, "itemName": item_name, "subjectId": ""},
                    )
                row["申込状態"] = value
                return {"ok": True, "type": "check", "kind": kind, "repId": rep_id, "itemName": item_name, "oldValue": old_value, "newValue": value}
        if item_name in ANNUAL_ITEMS:
            row = append_annual_row(headers, sheets, rep_id, item_name, value, "申込状態の初回保存")
            return {"ok": True, "type": "check", "kind": kind, "repId": rep_id, "itemName": item_name, "oldValue": "", "newValue": row["申込状態"]}
        raise ValueError(f"各種申込の対象行が見つかりません: {rep_id} {item_name}")
    if kind == "memorial":
        for row in sheets.get("法要履歴", []):
            if row.get("代表ID") == rep_id and row.get("過去帳ID") == subject_id and row.get("法事項目") == item_name:
                # 2026-10-07 修正: 対象の法要履歴行が無効・削除済み（過去帳の統合で無効化された等）
                # の場合は黙って ◯/× を書き込まない。409 で知らせる。
                if not is_active_row(row):
                    raise ConflictError(
                        f"対象の法要「{item_name}」の履歴行は既に無効または削除済みです"
                        "（関連する過去帳が他者により統合された可能性があります）。画面を読み直してください。",
                        current_value=normalize_mark(str(row.get("実施状態", "") or "")),
                        target={"type": "check", "kind": kind, "repId": rep_id, "itemName": item_name, "subjectId": subject_id},
                    )
                old_value = str(row.get("実施状態", "") or "")
                base = body.get("baseValue")
                if isinstance(base, str) and normalize_mark(base) != normalize_mark(old_value):
                    raise ConflictError(
                        f"他の人が先に保存していました。法要「{item_name}」は現在「{normalize_mark(old_value)}」です"
                        f"（あなたが画面で見たのは「{normalize_mark(base)}」）。画面を読み直してから保存し直してください。",
                        current_value=normalize_mark(old_value),
                        target={"type": "check", "kind": kind, "repId": rep_id, "itemName": item_name, "subjectId": subject_id},
                    )
                row["実施状態"] = value
                return {"ok": True, "type": "check", "kind": kind, "repId": rep_id, "subjectId": subject_id, "itemName": item_name, "oldValue": old_value, "newValue": value}
        raise ValueError(f"法要履歴の対象行が見つかりません: {rep_id} {subject_id} {item_name}")
    raise ValueError(f"未対応の確認種別です: {kind}")
def migrate_annual_toba(headers: dict[str, list[str]], sheets: dict[str, list[dict[str, str]]]) -> dict[str, object]:
    ensure_status_columns(headers, sheets)
    active_rep_ids = [
        row.get("代表ID", "")
        for row in sheets.get("代表マスター", [])
        if row.get("代表ID") and is_active_row(row)
    ]
    created = 0
    updated = 0
    disabled = 0
    for rep_id in active_rep_ids:
        active_rows = [
            row for row in sheets.get("年次申込", [])
            if row.get("代表ID") == rep_id and is_active_row(row)
        ]
        unified_rows = [row for row in active_rows if row.get("年次項目") == "塔婆申込"]
        legacy_rows = [row for row in active_rows if row.get("年次項目") in LEGACY_TOBA_ITEMS]
        aggregate = "◯" if any(normalize_mark(row.get("申込状態", "")) == "◯" for row in [*unified_rows, *legacy_rows]) else "×"
        if unified_rows:
            target = unified_rows[0]
            if target.get("申込状態") != aggregate:
                target["申込状態"] = aggregate
                target["状態更新日時"] = now_jst_text()
                target["状態更新理由"] = "旧塔婆3区分から統合"
                updated += 1
            for duplicate in unified_rows[1:]:
                set_row_status(duplicate, DISABLED_STATUS, "塔婆申込の重複行を統合")
                disabled += 1
        else:
            append_annual_row(headers, sheets, rep_id, "塔婆申込", aggregate, "旧塔婆3区分から統合")
            created += 1
        for legacy in legacy_rows:
            set_row_status(legacy, DISABLED_STATUS, "塔婆申込へ統合")
            disabled += 1
    for row in sheets.get("年次申込", []):
        if row.get("年次項目") in LEGACY_TOBA_ITEMS and is_active_row(row):
            set_row_status(row, DISABLED_STATUS, "塔婆申込へ統合")
            disabled += 1
    return {
        "ok": True,
        "type": "annual-toba-migration",
        "representatives": len(active_rep_ids),
        "created": created,
        "updated": updated,
        "disabledLegacyRows": disabled,
    }
def apply_field_definitions(headers: dict[str, list[str]], sheets: dict[str, list[dict[str, str]]], definitions_by_sheet: object, removed_field_keys: object = None) -> int:
    if not isinstance(definitions_by_sheet, dict) or "項目定義" not in headers:
        return 0
    # 2026-10-07: 定義数・項目名の上限。1 定義は ODS の全行に新列（空セル）を足すため、
    # 上限が無いと巨大ペイロードで ODS が数万〜数百万セルに膨張し保存がOOM/タイムアウトする。
    total_definitions = sum(len(definitions) for definitions in definitions_by_sheet.values() if isinstance(definitions, list))
    if total_definitions > MAX_FIELD_DEFINITIONS_PER_SAVE:
        raise ValueError(f"項目定義が多すぎます（{total_definitions} 件 > 上限 {MAX_FIELD_DEFINITIONS_PER_SAVE} 件）。保存を分割するか画面の項目設定を確認してください。")
    ensure_status_columns(headers, sheets)
    current = sheets.get("項目定義", [])
    existing_by_key = {(row.get("対象シート", ""), row.get("項目名", "")): row for row in current}
    next_number = 0
    for row in current:
        value = str(row.get("定義ID", ""))
        if value.startswith("FD"):
            try:
                next_number = max(next_number, int(value[2:]))
            except ValueError:
                pass
    touched = 0
    for sheet_name, definitions in definitions_by_sheet.items():
        if not isinstance(definitions, list) or sheet_name not in headers:
            continue
        active_names = set()
        for index, definition in enumerate(definitions, start=1):
            if not isinstance(definition, dict):
                continue
            field_name = str(definition.get("fieldName") or "").strip()
            if not field_name:
                continue
            if (str(sheet_name), field_name) in RETIRED_FIELDS:
                # 廃止済み項目は定義受け入れず、列を作らない（2026-12-08 防御）。
                continue
            if len(field_name) > MAX_FIELD_NAME_LENGTH:
                raise ValueError(f"項目名が長すぎます（{len(field_name)} 文字 > 上限 {MAX_FIELD_NAME_LENGTH} 文字）: {sheet_name}")
            active_names.add(field_name)
            add_missing_columns(headers, sheets, str(sheet_name), [field_name])
            key = (str(sheet_name), field_name)
            row = existing_by_key.get(key)
            if row is None:
                next_number += 1
                row = {
                    "定義ID": f"FD{next_number:04d}",
                    "対象シート": str(sheet_name),
                    "項目名": field_name,
                    "ODS列": "追加列" if definition.get("custom") else "既存列",
                }
                current.append(row)
                existing_by_key[key] = row
            row["順番"] = str(definition.get("order") or index)
            row["表示"] = "表示" if definition.get("visible", True) else "非表示"
            row["修正入力"] = "不可" if field_name in PROTECTED_FIELDS or definition.get("editable") is False else "可"
            row["必須"] = "必須" if definition.get("required") else ""
            row["入力形式"] = {
                "text": "テキスト",
                "date": "日付",
                "phone": "電話",
                "address": "住所",
                "select": "選択",
                "memo": "メモ",
            }.get(str(definition.get("type") or ""), str(definition.get("type") or "テキスト"))
            row["説明"] = str(definition.get("description") or "")
            row["状態"] = DISABLED_STATUS if definition.get("status") == DISABLED_STATUS else ACTIVE_STATUS
            row.setdefault("状態更新日時", now_jst_text() if row["状態"] == DISABLED_STATUS else "")
            row.setdefault("状態更新理由", "アプリで項目削除" if row["状態"] == DISABLED_STATUS else "")
            touched += 1
        # 2026-10-07: クライアントが明示した削除キーだけ無効にする。
        # 旧クライアント（removedFieldKeys 無し）は従来どおり「リストに無い行は無効」を維持。
        if isinstance(removed_field_keys, dict):
            removed_names = {str(name) for name in removed_field_keys.get(sheet_name, []) if str(name)}
            for row in current:
                if row.get("対象シート") == sheet_name and row.get("項目名") in removed_names and row.get("状態") != DISABLED_STATUS:
                    set_row_status(row, DISABLED_STATUS, "アプリで項目削除")
                    touched += 1
        else:
            for row in current:
                if row.get("対象シート") == sheet_name and row.get("項目名") not in active_names and row.get("状態") != DISABLED_STATUS:
                    set_row_status(row, DISABLED_STATUS, "アプリで項目削除")
                    touched += 1
    sheets["項目定義"] = current
    return touched
def clean_attachment_value(value: object, limit: int = 2000) -> str:
    text = str(value or "").replace("\r", " ").replace("\n", " ").strip()
    return text[:limit]
def save_attachment(headers: dict[str, list[str]], sheets: dict[str, list[dict[str, str]]], body: dict[str, object]) -> dict[str, object]:
    ensure_status_columns(headers, sheets)
    target_sheet = clean_attachment_value(body.get("targetSheet") or "過去帳明細", 80)
    target_id = clean_attachment_value(body.get("targetId"), 80)
    if target_sheet != "過去帳明細":
        raise ValueError(f"添付対象シートは未対応です: {target_sheet}")
    if not target_id:
        raise ValueError("添付対象IDがありません")
    target = find_row(sheets.get(target_sheet, []), target_id)
    if target is None or not is_active_row(target):
        raise ValueError(f"添付対象の過去帳明細が見つかりません: {target_id}")
    display_name = clean_attachment_value(body.get("display_name") or body.get("filename"), 255)
    web_view_link = clean_attachment_value(body.get("web_view_link"), 2000)
    file_id = clean_attachment_value(body.get("file_id"), 255)
    if not display_name:
        raise ValueError("添付ファイル名がありません")
    if not web_view_link:
        raise ValueError("外部保存先のリンクがありません")
    row = {header: "" for header in headers[ATTACHMENT_SHEET]}
    row["添付ID"] = next_id(sheets.get(ATTACHMENT_SHEET, []), "添付ID", "A", 6)
    row["対象シート"] = target_sheet
    row["対象ID"] = target_id
    row["file_id"] = file_id
    row["web_view_link"] = web_view_link
    row["display_name"] = display_name
    row["mime_type"] = clean_attachment_value(body.get("mime_type"), 255)
    row["size"] = clean_attachment_value(body.get("size"), 40)
    row["uploaded_at"] = clean_attachment_value(body.get("uploaded_at") or now_jst_text(), 40)
    row["source"] = clean_attachment_value(body.get("source") or "crm_obituary", 80)
    row["状態"] = ACTIVE_STATUS
    row["状態更新日時"] = now_jst_text()
    row["状態更新理由"] = "過去帳明細へ添付"
    sheets[ATTACHMENT_SHEET].append(row)
    return {"ok": True, "type": "attachment", "attachmentId": row["添付ID"], "targetSheet": target_sheet, "targetId": target_id}
def cascade_attachment_status(sheets: dict[str, list[dict[str, str]]], targets: list[tuple[str, str]]) -> list[dict[str, str]]:
    """削除された行に紐づく添付メタデータを無効化する（孤児を残さない）。

    添付メタデータは 代表ID ではなく **対象シート＋対象ID** で対象を持つ（実データの列で確認）。
    """
    wanted = {(str(sheet), str(identifier)) for sheet, identifier in targets if identifier}
    if not wanted:
        return []
    deleted: list[dict[str, str]] = []
    for attachment in sheets.get(ATTACHMENT_SHEET, []):
        key = (str(attachment.get("対象シート", "")), str(attachment.get("対象ID", "")))
        if key in wanted and row_active(attachment):
            set_row_status(attachment, DELETED_STATUS, "対象の削除に伴う削除")
            deleted.append({"sheetName": ATTACHMENT_SHEET, "rowId": row_primary_id(attachment, ATTACHMENT_SHEET)})
    return deleted
