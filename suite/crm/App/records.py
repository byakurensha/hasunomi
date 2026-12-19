"""追加・論理削除・save-batch のロジック（batchId 重複排除）"""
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

from api_write import apply_field_definitions, cascade_attachment_status, update_check, update_field
from constants import ACTIVE_STATUS, ANNUAL_ITEMS, ATTACHMENT_SHEET, DELETED_STATUS, MAX_ADD_VALUES_PER_NOTE, MEMORIAL_ITEMS, STATUS_FIELDS
from domain import ConflictError, add_missing_columns, append_annual_row, find_row, identity_address, identity_name, identity_postal, next_id, normalize_note_items, now_jst_text, row_active, row_primary_id, set_row_status, xml_safe_text
from ods_io import ensure_status_columns, is_active_row, field_definition_version

def add_record(headers: dict[str, list[str]], sheets: dict[str, list[dict[str, str]]], note: dict[str, object]) -> dict[str, object]:
    sheet_name = str(note.get("sheetName") or "")
    values = dict(note.get("values") or {})
    if sheet_name not in {"現在帳明細", "過去帳明細"}:
        raise ValueError(f"この明細追加は未対応です: {sheet_name}")
    # 2026-10-07: 値キーの上限。各キーは ODS の全行に新列を足すため（項目定義と同じ増幅）。
    if len(values) > MAX_ADD_VALUES_PER_NOTE:
        raise ValueError(f"追加候補の項目が多すぎます（{len(values)} 件 > 上限 {MAX_ADD_VALUES_PER_NOTE} 件）")
    add_missing_columns(headers, sheets, sheet_name, [str(field) for field in values.keys()])
    row = {header: str(values.get(header, "")) for header in headers[sheet_name]}
    row["代表ID"] = str(values.get("代表ID") or note.get("targetId") or "")
    if not row["代表ID"]:
        raise ValueError("明細追加に代表IDがありません")
    # 2026-10-07 修正: 既に無効・削除済み（他者が削除・統合した）代表への明細追加は、
    # 孤立した明細行（過去帳なら法要履歴まで）の作成を黙って成功にしない。
    # 409 で知らせ、クライアントは候補を保持する（不明 target 型は安全に警告＋リロード）。
    rep_row = next((r for r in sheets.get("代表マスター", []) if r.get("代表ID") == row["代表ID"]), None)
    if rep_row is None or not is_active_row(rep_row):
        raise ConflictError(
            f"対象の代表「{row['代表ID']}」は既に無効または削除済みです"
            "（他者が削除・統合した可能性があります）。画面を読み直してください。",
            current_value="",
            target={"type": "add", "sheetName": sheet_name, "repId": row["代表ID"], "rowId": ""},
        )
    row["取込元"] = row.get("取込元") or "アプリ入力"
    # 2026-10-07: 候補固有キーを「取込元行」に書く（UI では非表示・保護列）。
    # 再送時に「この行がこの候補の適用で作られたか」を指紋とは独立に検証する。
    # 指紋だけでは、書き込み失敗後に別候補が同行ID＋同値を取得した場合に
    # 別候補の行を「適用済み」と誤認して候補が**黙って消える**。
    note_key = str(note.get("__noteKey") or "")
    if note_key:
        row["取込元行"] = note_key
    row["状態"] = ACTIVE_STATUS
    row["状態更新日時"] = now_jst_text()
    row["状態更新理由"] = "アプリで明細追加"
    if sheet_name == "現在帳明細":
        row["現在帳ID"] = next_id(sheets.get(sheet_name, []), "現在帳ID", "C", 4)
    if sheet_name == "過去帳明細":
        row["過去帳ID"] = next_id(sheets.get(sheet_name, []), "過去帳ID", "D", 4)
    sheets[sheet_name].append(row)
    # 2026-10-07: applied-adds 記録に「最終行の値」の内容指紋を付ける。
    # 行IDのみの検証では、書き込み失敗後にその行IDが別候補へ割り当てられたとき
    # 別行を「適用済み」と誤認し、この候補を黙って落とす（静かなデータ喪失）。
    value_keys = sorted(str(k) for k in values.keys())
    added = {
        "sheetName": sheet_name,
        "rowId": row_primary_id(row, sheet_name),
        "valueKeys": value_keys,
        "valuesDigest": _add_content_digest(row, value_keys),
        "noteKey": note_key,
    }
    if sheet_name == "過去帳明細" and "法要履歴" in headers:
        add_missing_columns(headers, sheets, "法要履歴", STATUS_FIELDS)
        for item_name in MEMORIAL_ITEMS:
            memorial = {header: "" for header in headers["法要履歴"]}
            memorial["法要ID"] = next_id(sheets.get("法要履歴", []), "法要ID", "H", 6)
            memorial["代表ID"] = row["代表ID"]
            memorial["過去帳ID"] = row["過去帳ID"]
            memorial["法事項目"] = item_name
            memorial["実施状態"] = "×"
            memorial["状態"] = ACTIVE_STATUS
            memorial["状態更新日時"] = now_jst_text()
            memorial["状態更新理由"] = "過去帳追加に伴う初期作成"
            sheets["法要履歴"].append(memorial)
    return added
def add_representative(headers: dict[str, list[str]], sheets: dict[str, list[dict[str, str]]], note: dict[str, object]) -> dict[str, object]:
    sheet_name = "代表マスター"
    values = dict(note.get("values") or {})
    # 2026-10-07: 値キーの上限（add_record と同じ。各キーは ODS の全行に新列を足す増幅）。
    if len(values) > MAX_ADD_VALUES_PER_NOTE:
        raise ValueError(f"追加候補の項目が多すぎます（{len(values)} 件 > 上限 {MAX_ADD_VALUES_PER_NOTE} 件）")
    rep_name = str(values.get("代表者名") or "").strip()
    if not rep_name:
        raise ValueError("代表者名がありません")
    identity_name = re.sub(r"\s+", "", unicodedata.normalize("NFKC", rep_name))
    identity_postal = re.sub(r"\D", "", unicodedata.normalize("NFKC", str(values.get("郵便番号") or "")))
    identity_address = re.sub(
        r"[\s\-‐‑‒–—―ー－−]+",
        "",
        unicodedata.normalize(
            "NFKC",
            str(values.get("代表住所1") or "") + str(values.get("代表住所2") or ""),
        ),
    )
    identity_phone = re.sub(r"\D", "", unicodedata.normalize("NFKC", str(values.get("代表電話番号") or "")))
    for existing in sheets.get(sheet_name, []):
        if not is_active_row(existing):
            continue
        existing_name = re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(existing.get("代表者名") or "")))
        existing_postal = re.sub(r"\D", "", unicodedata.normalize("NFKC", str(existing.get("郵便番号") or "")))
        existing_address = re.sub(
            r"[\s\-‐‑‒–—―ー－−]+",
            "",
            unicodedata.normalize(
                "NFKC",
                str(existing.get("代表住所1") or "") + str(existing.get("代表住所2") or ""),
            ),
        )
        existing_phone = re.sub(r"\D", "", unicodedata.normalize("NFKC", str(existing.get("代表電話番号") or "")))
        same_address = bool(identity_postal and identity_address) and (
            identity_postal == existing_postal and identity_address == existing_address
        )
        same_named_contact = identity_name == existing_name and (
            bool(identity_postal and identity_postal == existing_postal)
            or bool(identity_phone and identity_phone == existing_phone)
        )
        if same_address or same_named_contact:
            raise ValueError("同じ世帯の代表者が既に登録されています。既存代表者の現在帳明細へ追加してください")
    add_missing_columns(headers, sheets, sheet_name, [str(field) for field in values.keys()])
    row = {header: str(values.get(header, "")) for header in headers[sheet_name]}
    row["代表ID"] = next_id(sheets.get(sheet_name, []), "代表ID", "R", 4)
    row["代表者名"] = rep_name
    row["取込元"] = row.get("取込元") or "アプリ入力"
    # 2026-10-07: 候補固有キーを「取込元行」に書く（UI では非表示・保護列）。
    note_key = str(note.get("__noteKey") or "")
    if note_key:
        row["取込元行"] = note_key
    row["状態"] = ACTIVE_STATUS
    row["状態更新日時"] = now_jst_text()
    row["状態更新理由"] = "アプリで代表者追加"
    sheets[sheet_name].append(row)
    for item_name in ANNUAL_ITEMS:
        append_annual_row(headers, sheets, row["代表ID"], item_name)
    value_keys = sorted(str(k) for k in values.keys())
    return {
        "sheetName": sheet_name,
        "rowId": row["代表ID"],
        "valueKeys": value_keys,
        "valuesDigest": _add_content_digest(row, value_keys),
        "noteKey": note_key,
    }
def _memorial_digest(sheets: dict[str, list[dict[str, str]]], past_ids: set[str]) -> str:
    """指定した過去帳ID 群に紐づく有効な法要履歴行の指紋（法要ID 順）。

    削除候補の競合検出用。クライアント（Static/app.js の memorialDigestForPastId /
    memorialDigestForRepId）と文字列が完全に一致することを保証する。
    """
    if not past_ids:
        return ""
    linked = [m for m in sheets.get("法要履歴", []) if str(m.get("過去帳ID") or "") in past_ids and row_active(m)]
    linked.sort(key=lambda m: str(m.get("法要ID") or ""))
    return "|".join(f"{m.get('法要ID') or ''}:{m.get('法事項目') or ''}:{m.get('実施状態') or ''}" for m in linked)
def _add_content_digest(row: dict[str, str], value_keys: list[str]) -> str:
    """候補の値フィールドに対して **最終行の値** で作る内容指紋（key 順）。

    記録時・再検証時の両方で「ODS 行の最終値」を基準にする（add_missing_columns や
    代表ID・状態系の上書き後の値）。同一の行なら同一文字列になる。

    2026-10-07:
    - 指紋化前に xml_safe_text で XML に書けない文字を落とす＝ **ODS に実際に
      保存される値** と一致させる（U+2028 等を値が含むと、保存後の行で再計算した
      指紋が一致せず、再送が「未適用」と誤認され重複行になる）。
    - 値の連結は JSON（sort_keys）で列挙化し、値に「|」や「=」が混ざっても
      別候補の組み合わせが同じ指紋にならない（構造の曖昧さを除去）。
    """
    payload = json.dumps(
        {str(key): xml_safe_text(row.get(key, "")) for key in value_keys},
        ensure_ascii=False, sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
def _cascade_attachment_count(sheets: dict[str, list[dict[str, str]]], targets: list[tuple[str, str]]) -> int:
    """指定 (対象シート, 対象ID) 群に紐づく **有効な** 添付メタデータ行数。

    cascade_attachment_status と同じ規則（無効化対象になりうる行の数を数える）。
    """
    wanted = {(str(sheet), str(identifier)) for sheet, identifier in targets if identifier}
    if not wanted:
        return 0
    return sum(
        1
        for attachment in sheets.get(ATTACHMENT_SHEET, [])
        if (str(attachment.get("対象シート", "")), str(attachment.get("対象ID", ""))) in wanted and row_active(attachment)
    )
def _rep_cascade_targets(sheets: dict[str, list[dict[str, str]]], rep_id: str) -> list[tuple[str, str]]:
    """代表マスター削除の連鎖対象 (シート, 行ID) 集合（代表＋有効な明細行）。"""
    targets: list[tuple[str, str]] = [("代表マスター", rep_id)]
    for child_sheet in ["現在帳明細", "過去帳明細", "年次申込"]:
        for child in sheets.get(child_sheet, []):
            if str(child.get("代表ID") or "") == rep_id and row_active(child):
                targets.append((child_sheet, row_primary_id(child, child_sheet)))
    return targets
def _delete_pre_image(sheets: dict[str, list[dict[str, str]]], note: dict[str, object]) -> dict[str, object] | None:
    """削除候補の競合チェック基準＝ **このバッチを適用する前** のシート状態。

    2026-10-07: クライアントのスナップショットも「このバッチ送る前」
    に読んだ行から取っているため、「変更後」の状態と照合すると、同じバッチ内の
    追加・法要チェック（例: 同じ代表に明細を追加してからその代表を削除する）が
    誤って競合になり、バッチ全体が永久に 409 ループする。適用前の状態に照合する。
    """
    sheet_name = str(note.get("sheetName") or "")
    row_id = str(note.get("targetId") or "")
    if not sheet_name or not row_id:
        return None
    row = find_row(sheets.get(sheet_name, []), row_id)
    if row is None:
        return None
    image: dict[str, object] = {"status": str(row.get("状態", "") or ACTIVE_STATUS)}
    if sheet_name == "代表マスター":
        rep_id = str(row.get("代表ID") or "")
        image["childCount"] = sum(
            1
            for child_sheet in ["現在帳明細", "過去帳明細", "年次申込"]
            for child in sheets.get(child_sheet, [])
            if str(child.get("代表ID") or "") == rep_id and row_active(child)
        )
        past_ids = {str(p.get("過去帳ID") or "") for p in sheets.get("過去帳明細", []) if str(p.get("代表ID") or "") == rep_id and row_active(p)}
        past_ids.discard("")
        image["memorialDigest"] = _memorial_digest(sheets, past_ids)
        image["attachmentCount"] = _cascade_attachment_count(sheets, _rep_cascade_targets(sheets, rep_id))
    elif sheet_name == "過去帳明細":
        image["memorialDigest"] = _memorial_digest(sheets, {row_id})
        image["attachmentCount"] = _cascade_attachment_count(sheets, [("過去帳明細", row_id)])
    return image
def apply_logical_delete(headers: dict[str, list[str]], sheets: dict[str, list[dict[str, str]]], note: dict[str, object], pre_image: dict[str, object] | None = None) -> dict[str, object]:
    sheet_name = str(note.get("sheetName") or "")
    row_id = str(note.get("targetId") or "")
    row = find_row(sheets.get(sheet_name, []), row_id)
    if row is None:
        raise ValueError(f"削除対象行が見つかりません: {sheet_name} {row_id}")
    # 2026-10-07: 削除候補の競合チェック。クライアントは送信時点の「対象の状態」と
    # 「関連行の指紋」を付ける。ここで一致しないとき（＝候補作成後に他のタブが
    # 追加・編集した）は 409 で弾き、旧候補が他人の新規データを連鎖削除するのを防ぐ。
    # フィールドが無い旧クライアントは従来どおり検査なしで適用する（段階導入に安全）。
    # 2026-10-07: 照合基準は「バッチ適用前」の状態（pre_image）。pre_image なし
    # （直叩き・旧経路）は従来どおり実状態をその場で計算する。
    img = pre_image if isinstance(pre_image, dict) else _delete_pre_image(sheets, note)
    img = img or {}
    rep_id = str(row.get("代表ID") or "")
    past_id = str(row.get("過去帳ID") or "")
    base_status = note.get("baseStatus")
    if base_status is not None:
        current_status = str(img.get("status") or str(row.get("状態", "") or ACTIVE_STATUS))
        if current_status != str(base_status):
            raise ConflictError(
                f"削除候補の保存後に {sheet_name} {row_id} の状態が変更されました（候補時: {base_status} / 現在: {current_status}）",
                current_value=current_status,
                target={"type": "delete", "sheetName": sheet_name, "rowId": row_id},
            )
    base_child_count = note.get("baseChildCount")
    if sheet_name == "代表マスター" and base_child_count is not None and str(base_child_count).strip() != "":
        if isinstance(img.get("childCount"), int):
            actual = int(img["childCount"])
        else:
            actual = sum(
                1
                for child_sheet in ["現在帳明細", "過去帳明細", "年次申込"]
                for child in sheets.get(child_sheet, [])
                if str(child.get("代表ID") or "") == rep_id and row_active(child)
            )
        try:
            expected = int(str(base_child_count).strip())
        except ValueError:
            expected = None
        if expected is not None and expected != actual:
            raise ConflictError(
                f"削除候補の保存後に {rep_id} に紐づく明細が {expected} 件から {actual} 件に増減しました",
                current_value=str(actual),
                target={"type": "delete", "sheetName": sheet_name, "rowId": row_id},
            )
    base_digest = note.get("baseMemorialDigest")
    if base_digest is not None:
        digest = None
        if sheet_name == "過去帳明細" and past_id:
            digest = str(img["memorialDigest"]) if "memorialDigest" in img else _memorial_digest(sheets, {past_id})
        elif sheet_name == "代表マスター" and rep_id:
            if "memorialDigest" in img:
                digest = str(img["memorialDigest"])
            else:
                past_ids = {str(p.get("過去帳ID") or "") for p in sheets.get("過去帳明細", []) if str(p.get("代表ID") or "") == rep_id and row_active(p)}
                past_ids.discard("")
                digest = _memorial_digest(sheets, past_ids)
        if digest is not None and digest != str(base_digest):
            raise ConflictError(
                f"削除候補の保存後に {sheet_name} {row_id} に関連する法要履歴が変更されました",
                current_value="",
                target={"type": "delete", "sheetName": sheet_name, "rowId": row_id},
            )
    # 2026-10-07: 添付メタデータ数の照合。他タブが候補作成後に
    # 対象に添付を追加した古い候補は、それを連鎖削除する前に 409 で弾く。
    base_attachment_count = note.get("baseAttachmentCount")
    if base_attachment_count is not None and str(base_attachment_count).strip() != "":
        try:
            expected_attachments = int(str(base_attachment_count).strip())
        except ValueError:
            expected_attachments = None
        if expected_attachments is not None:
            if "attachmentCount" in img:
                actual_attachments = int(img["attachmentCount"])
            elif sheet_name == "過去帳明細":
                actual_attachments = _cascade_attachment_count(sheets, [("過去帳明細", past_id)])
            elif sheet_name == "代表マスター":
                actual_attachments = _cascade_attachment_count(sheets, _rep_cascade_targets(sheets, rep_id))
            else:
                actual_attachments = 0
            if expected_attachments != actual_attachments:
                raise ConflictError(
                    f"削除候補の保存後に {sheet_name} {row_id} に関連する添付が {expected_attachments} 件から {actual_attachments} 件に増減しました",
                    current_value=str(actual_attachments),
                    target={"type": "delete", "sheetName": sheet_name, "rowId": row_id},
                )
    set_row_status(row, DELETED_STATUS, "アプリで削除")
    deleted = [{"sheetName": sheet_name, "rowId": row_id}]
    if sheet_name == "過去帳明細":
        past_id = row.get("過去帳ID", "")
        for memorial in sheets.get("法要履歴", []):
            if memorial.get("過去帳ID") == past_id:
                set_row_status(memorial, DELETED_STATUS, "過去帳削除に伴う削除")
                deleted.append({"sheetName": "法要履歴", "rowId": row_primary_id(memorial, "法要履歴")})
        # 添付メタデータは「代表ID」ではなく「対象シート＋対象ID」で紐づく（2026-09-14 修正）
        deleted.extend(cascade_attachment_status(sheets, [("過去帳明細", past_id)]))
    if sheet_name == "代表マスター":
        rep_id = row.get("代表ID", "")
        for past in sheets.get("過去帳明細", []):
            if past.get("代表ID") == rep_id and row_active(past):
                past_id = past.get("過去帳ID", "")
                set_row_status(past, DELETED_STATUS, "代表者削除に伴う削除")
                deleted.append({"sheetName": "過去帳明細", "rowId": row_primary_id(past, "過去帳明細")})
                for memorial in sheets.get("法要履歴", []):
                    if memorial.get("過去帳ID") == past_id:
                        set_row_status(memorial, DELETED_STATUS, "代表者削除に伴う削除")
                        deleted.append({"sheetName": "法要履歴", "rowId": row_primary_id(memorial, "法要履歴")})
        for child_sheet in ["現在帳明細", "年次申込"]:
            for child in sheets.get(child_sheet, []):
                if child.get("代表ID") == rep_id and row_active(child):
                    set_row_status(child, DELETED_STATUS, "代表者削除に伴う削除")
                    deleted.append({"sheetName": child_sheet, "rowId": row_primary_id(child, child_sheet)})
        # 添付メタデータ（対象シート＋対象ID で紐づく）も連鎖して無効化する
        targets = [("代表マスター", rep_id)] + [
            (item["sheetName"], item["rowId"]) for item in deleted if item["sheetName"] in {"過去帳明細", "現在帳明細", "年次申込"}
        ]
        deleted.extend(cascade_attachment_status(sheets, targets))
    return {"deleted": deleted}
def _applied_add_landed(sheets: dict[str, list[dict[str, str]]], info: dict[str, object]) -> bool:
    """applied-adds に記録された候補が **ODS に実際に行として存在するか**。

    2026-10-07: 記録は ODS の disk 確定より前に書く（クラッシュ耐性）。そのため
    「記録は残ったが ODS 確定前にクラッシュ」した再送では行がまだ無い。その場合は
    「適用済み」ではなく再適用する（重複ゼロ・データも失わない）。
    検証材料（シート名・行ID）が古い記録に無い場合は従来どおり適用済み扱い。
    """
    sheet_name = str(info.get("sheetName") or "")
    row_id = str(info.get("rowId") or "")
    if not sheet_name or not row_id:
        return True
    row = find_row(sheets.get(sheet_name, []), row_id)
    if row is None:
        # 記録はあるが ODS に行が無い（書き込み確定前クラッシュ）→ 再適用する
        return False
    # 2026-10-07: 内容指紋の検証。
    # 第1適用が「記録済み・書き込み失敗」だった場合、その行IDは next_id が次に別の候補へ
    # 割り当てうる。行IDのみの確認だと、別候補の行を「適用済み」と誤認し、この候補が
    # **黙って落ちる**（さらに同行する法要チェックは誤った行に紐づく）。
    value_keys = info.get("valueKeys")
    values_digest = str(info.get("valuesDigest") or "")
    if isinstance(value_keys, list) and values_digest:
        digest_ok = _add_content_digest(row, [str(k) for k in value_keys]) == values_digest
    else:
        digest_ok = True   # 指紋のない旧記録: 従来どおり「行がある＝適用済み」
    # 2026-10-07: 候補固有マーカー（取込元行）の検証。
    # 指紋が一致しても、その行が**別の候補**（同じ値の候補が書き込み失敗後に同行IDを
    # 取得した場合など）で作られたものであれば「この候補が適用済み」としてはならない
    # （候補が黙って消える）。マーカーのない旧記録は従来どおり指紋のみで判定。
    note_key = str(info.get("noteKey") or "")
    if note_key and str(row.get("取込元行") or "") != note_key:
        return False
    return digest_ok
def apply_batch(
    headers: dict[str, list[str]],
    sheets: dict[str, list[dict[str, str]]],
    body: dict[str, object],
    applied_adds: dict[str, dict[str, object]] | None = None,
) -> dict[str, object]:
    ensure_status_columns(headers, sheets)
    notes = normalize_note_items(body.get("notes"))
    touched = {"fieldEdits": 0, "checks": 0, "adds": 0, "deletes": 0, "fieldDefinitions": 0, "skippedAdds": 0}
    # locked_update のロック内。差分があればバッチ全体を適用前に拒否する。
    if body.get("fieldDefinitions") is not None:
        if body.get("fieldDefinitionVersion") != field_definition_version(sheets):
            raise ConflictError("項目設定が更新されています。最新の設定を確認してください。",
                                target={"type": "fieldDefinitions"})
    touched["fieldDefinitions"] = apply_field_definitions(headers, sheets, body.get("fieldDefinitions"), body.get("removedFieldKeys"))
    # 2026-10-07: 削除候補の競合チェック基準は **バッチ適用前** の状態。
    # クライアントのスナップショットも「このバッチ送る前」の行から取っているため、
    # 適用後の実状態と照合すると同バッチの追加・チェックが誤った競合（永久 409 ループ）になる。
    # （項目定義は行の追加・変更をしないため、ここで取った指標は妥当。）
    delete_pre_images: dict[int, dict[str, object] | None] = {}
    for note in notes:
        if str(note.get("targetType") or "") == "削除候補" or str(note.get("status") or "") == "deleteCandidate":
            delete_pre_images[id(note)] = _delete_pre_image(sheets, note)
    # 過去帳明細の追加候補を先に処理し、クライアント一時ID(pending:add:...)を実IDへ解決するマップを作る。
    # 同じバッチ内で新規故人への法要履歴チェックが一時IDをsubjectIdとして送っても、
    # 追加で割り当てられた過去帳IDへ置き換えて適用できるようにする。
    # 2026-10-07: 過去に適用済みの候補キー（applied_adds）は再追加せず、
    # pending:add:<key> は既存行IDへ解決する（再送バッチ内の法要履歴チェックが正しく紐づく）。
    pending_map: dict[str, str] = {}
    new_applied: dict[str, dict[str, object]] = {}
    for note in notes:
        status = str(note.get("status") or "")
        target_type = str(note.get("targetType") or "")
        if (target_type == "明細追加" or status == "addCandidate") and str(note.get("sheetName") or "") == "過去帳明細":
            note_key = str(note.get("__noteKey") or "")
            stored = applied_adds.get(note_key) if applied_adds is not None else None
            if note_key and isinstance(stored, dict) and _applied_add_landed(sheets, stored):
                pending_map[f"pending:{note_key}"] = str(stored.get("rowId") or "")
                touched["skippedAdds"] += 1
                continue
            added = add_record(headers, sheets, note)
            touched["adds"] += 1
            if note_key:
                pending_map[f"pending:{note_key}"] = str(added.get("rowId") or "")
                # 2026-10-07: 行IDだけでなく内容指紋も残す。
                new_applied[note_key] = {k: added.get(k) for k in ("sheetName", "rowId", "valueKeys", "valuesDigest", "noteKey")}
    # 編集・チェック・追加を先に処理し、削除候補は最後に処理する。
    # クライアントの送信順にかかわらず、削除対象行への編集やチェックが
    # 「対象行が見つかりません」で保存全体を失敗させないための順序保証。
    unknown_notes = []
    pending_deletes = []
    for note in notes:
        status = str(note.get("status") or "")
        target_type = str(note.get("targetType") or "")
        if target_type == "削除候補" or status == "deleteCandidate":
            pending_deletes.append(note)
        elif target_type == "項目修正" or status == "fieldEdit":
            update_field(headers, sheets, {
                "sheetName": note.get("sheetName"),
                "rowId": note.get("targetId"),
                "fieldName": note.get("fieldName"),
                "value": note.get("newValue", ""),
                "currentValue": note.get("currentValue"),   # 競合検出（画面が見ていた値）
            })
            touched["fieldEdits"] += 1
        elif status in {"maru", "batsu"}:
            kind = "memorial" if target_type == "法要履歴項目" or note.get("subjectId") else "annual"
            subject_id = str(note.get("subjectId") or "")
            subject_id = pending_map.get(subject_id, subject_id)
            update_check(headers, sheets, {
                "kind": kind,
                "repId": note.get("targetId"),
                "itemName": note.get("itemName"),
                "baseValue": note.get("baseValue"),   # 競合検出（画面が見ていた◯×）
                "subjectId": subject_id,
                "mark": status,
            })
            touched["checks"] += 1
        elif target_type == "代表者追加" or status == "representativeAdd":
            note_key = str(note.get("__noteKey") or "")
            stored = applied_adds.get(note_key) if applied_adds is not None else None
            if note_key and isinstance(stored, dict) and _applied_add_landed(sheets, stored):
                # 2026-10-07: 再送の代表者追加は再登録しない（同世帯エラーでも失敗させない）
                # 記録はあるが ODS に行が無い（確定前クラッシュ）場合は再登録する
                touched["skippedAdds"] += 1
                continue
            added = add_representative(headers, sheets, note)
            touched["adds"] += 1
            if note_key:
                new_applied[note_key] = {k: added.get(k) for k in ("sheetName", "rowId", "valueKeys", "valuesDigest", "noteKey")}
        elif target_type == "明細追加" or status == "addCandidate":
            if str(note.get("sheetName") or "") == "過去帳明細":
                continue  # 第1パスで処理済みのため二重追加しない
            note_key = str(note.get("__noteKey") or "")
            stored = applied_adds.get(note_key) if applied_adds is not None else None
            if note_key and isinstance(stored, dict) and _applied_add_landed(sheets, stored):
                # 2026-10-07: 再送の明細追加は二重適用しない
                # 記録はあるが ODS に行が無い（確定前クラッシュ）の場合は再追加する
                touched["skippedAdds"] += 1
                continue
            added = add_record(headers, sheets, note)
            touched["adds"] += 1
            if note_key:
                new_applied[note_key] = {k: added.get(k) for k in ("sheetName", "rowId", "valueKeys", "valuesDigest", "noteKey")}
        elif target_type == "項目定義" or status == "fieldDefinition":
            # 定義本体は冒頭の apply_field_definitions() で反映済み。ここは画面が残す
            # 記録用のノートなので「未対応」にしない。
            # 2026-09-14 修正: 旧コードは未対応として例外を投げ、**項目の追加・削除をすると
            # 同時に編集した他の内容ごと保存が失敗**していた。
            continue
        else:
            unknown_notes.append(target_type or status or "unknown")
    for note in pending_deletes:
        apply_logical_delete(headers, sheets, note, pre_image=delete_pre_images.get(id(note)))
        touched["deletes"] += 1
    if unknown_notes:
        raise ValueError(f"未対応の保存候補があります: {', '.join(unknown_notes[:5])}")
    return {"ok": True, "type": "batch", "touched": touched, "noteCount": len(notes), "appliedAdds": new_applied}
