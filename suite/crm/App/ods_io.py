"""ODS 読み書き・ロック・バックアップ世代・AppState"""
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

from checks import integrity_checks, relationship_checks, sheet_meta
from constants import ACTIVE_STATUS, ANNUAL_ITEMS, APP_SHEETS, ATTACHMENT_HEADERS, ATTACHMENT_SHEET, DELETED_STATUS, DISABLED_STATUS, MAX_BACKUPS, NS, OFFICE, STATEFUL_SHEETS, STATUS_FIELDS, TABLE, TEXT, UI_SHEETS
from domain import append_annual_row, xml_safe_text

def cell_text(cell: ET.Element) -> str:
    return "".join(cell.itertext())
def trim(values: list[str]) -> list[str]:
    while values and values[-1] == "":
        values.pop()
    return values
def expanded_row(row: ET.Element) -> list[str]:
    values: list[str] = []
    for cell in row.findall(f"{TABLE}table-cell"):
        repeat = int(cell.attrib.get(f"{TABLE}number-columns-repeated", "1"))
        values.extend([cell_text(cell)] * repeat)
    return trim(values)
def _iter_group_rows(group: ET.Element):
    """row-group 内の全行を再帰で返す（ネストした row-group を含む）。"""
    for child in group:
        if child.tag == f"{TABLE}table-row":
            yield child
        elif child.tag == f"{TABLE}table-row-group":
            yield from _iter_group_rows(child)
def read_ods(path: Path) -> tuple[dict[str, list[str]], dict[str, list[dict[str, str]]]]:
    with zipfile.ZipFile(path) as archive:
        root = ET.fromstring(archive.read("content.xml"))
    headers: dict[str, list[str]] = {}
    sheets: dict[str, list[dict[str, str]]] = {}
    spreadsheet = root.find("office:body/office:spreadsheet", NS)
    if spreadsheet is None:
        raise RuntimeError("ODS spreadsheet body not found")
    for table in spreadsheet.findall("table:table", NS):
        name = table.attrib.get(f"{TABLE}name", "")
        # 2026-10-07: row-group / 繰り返し行 / 結合セルの検出。
        # これらの形式は「空行の省略表現」なら無害だが、実データを含んでいると
        # 本リーダーは行を落として列位置をずらすため、黙った再保存で ODS が壊れる。
        # 実データに関わる場合だけ明確なエラーで止める（空行専用の row-group は許容）。
        # 2026-10-07: ネストした row-group まで再帰で検査する（旧コードは直接の子しか見ていなかった）。
        for group in table.iter(f"{TABLE}table-row-group"):
            for group_row in _iter_group_rows(group):
                if expanded_row(group_row):
                    raise RuntimeError(
                        f"シート「{name}」に row-group 形式の実データ行があり、正しく読み込めません"
                        "（そのまま保存すると行が欠落します）。"
                        "編集ソフトで開いて行グループを解除してから保存してください。"
                    )
        # 2026-10-07: table-rows コンテナ内の行は table の直接子読み取りで読まれず、
        # 保存時に黙って行が欠落する。実データを含む場合は明確なエラーで止める
        # （row-group 同様に空コンテナは許容）。
        for rows_el in table.iter(f"{TABLE}table-rows"):
            for container_row in rows_el.findall(f"{TABLE}table-row"):
                if expanded_row(container_row):
                    raise RuntimeError(
                        f"シート「{name}」に table-rows コンテナ内の実データ行があり、正しく読み込めません"
                        "（そのまま保存すると行が欠落します）。"
                        "編集ソフトで開いて行のコンテナ（グループ）を解除してから保存してください。"
                    )
        # 2026-10-07: 繰り返し行・結合セルの検査も row-group 内の行を含む全行にする。
        for row_el in table.iter(f"{TABLE}table-row"):
            repeated = int(row_el.attrib.get(f"{TABLE}number-rows-repeated", "1"))
            if repeated != 1 and expanded_row(row_el):
                raise RuntimeError(
                    f"シート「{name}」に繰り返し行（number-rows-repeated={repeated}）の実データがあり、"
                    "正しく読み込めません（そのまま保存すると行が欠落します）。"
                    "編集ソフトで開いて繰り返し設定を解除してから保存してください。"
                )
            for cell in row_el.findall(f"{TABLE}table-cell"):
                if cell.attrib.get(f"{TABLE}number-spanned-columns") or cell.attrib.get(f"{TABLE}number-spanned-rows"):
                    raise RuntimeError(
                        f"シート「{name}」に結合セルがあり、正確な列位置を読み取れません"
                        "（そのまま保存するとデータがずれます）。"
                        "編集ソフトで開いて結合を解除してから保存してください。"
                    )
        # 2026-10-07: table-header-rows 内の見出し行（LibreOffice の「見出し行を繰り返す」）。
        # table の直接子だけを見ると見出しが見えなくなり、最初のデータ行が見出しに
        # 消費されて、黙った保存でデータが壊れる。存在すれば最初の行をそのまま
        # 見出しとして使う（複数行の見出しは読めないので明確なエラーで止める）。
        header_rows_el = table.find("table:table-header-rows", NS)
        header_rows_present: list[list[str]] = []
        if header_rows_el is not None:
            header_rows_present = [
                row
                for row in (expanded_row(row) for row in header_rows_el.findall("table:table-row", NS))
                if any(row)
            ]
        if len(header_rows_present) > 1:
            raise RuntimeError(
                f"シート「{name}」に見出し行が {len(header_rows_present)} 行あり、1 行のみの見出ししか読み込めません"
                "（そのまま保存するとデータが欠落します）。編集ソフトで見出し行を 1 行にしてください。"
            )
        raw_rows = [expanded_row(row) for row in table.findall("table:table-row", NS)]
        raw_rows = [row for row in raw_rows if any(row)]
        if not raw_rows:
            headers[name] = header_rows_present[0] if header_rows_present else []
            sheets[name] = []
            continue
        sheet_headers = header_rows_present[0] if header_rows_present else raw_rows[0]
        # 見出しが table-header-rows にある場合、直接子の最初の行は既にデータ行。
        # 物理行番号はどちらの場合も「見出し=1行目、データ=2行目〜」なのでオフセットは不要。
        data_rows = raw_rows if header_rows_present else raw_rows[1:]
        # 2026-10-07: 見出しが重複 / 見出しの無い列にデータ / 行が見出しより長い、
        # いずれも下の dict 化で黙ってデータが欠落するため、明確なエラーで止める。
        dup_headers = sorted({header for header in sheet_headers if header and sheet_headers.count(header) > 1})
        if dup_headers:
            raise RuntimeError(
                f"シート「{name}」に重複する見出しがあり、列の対応が曖昧です（そのまま保存するとデータが欠落します）: {', '.join(dup_headers)}"
            )
        empty_header_positions = [pos for pos, header in enumerate(sheet_headers) if not header]
        if empty_header_positions and any(
            values[pos] for values in data_rows for pos in empty_header_positions if pos < len(values)
        ):
            raise RuntimeError(
                f"シート「{name}」に見出しの無い列にデータがあり、正しく読み込めません（そのまま保存すると欠落します）: "
                f"列{[pos + 1 for pos in empty_header_positions]}"
            )
        for row_number, values in enumerate(data_rows, start=2):
            if len(values) > len(sheet_headers):
                raise RuntimeError(
                    f"シート「{name}」の {row_number} 行目が見出しより多くの値を持ち、正しく読み込めません（そのまま保存すると欠落します）"
                )
        headers[name] = sheet_headers
        rows = []
        for index, values in enumerate(data_rows, start=1):
            values = values + [""] * (len(sheet_headers) - len(values))
            item = {header: values[pos] if pos < len(values) else "" for pos, header in enumerate(sheet_headers) if header}
            item["__rowIndex"] = str(index)
            item["__odsRowNumber"] = str(index + 1)
            rows.append(item)
        sheets[name] = rows
    return headers, sheets
def ensure_status_columns(headers: dict[str, list[str]], sheets: dict[str, list[dict[str, str]]]) -> None:
    ensure_attachment_sheet(headers, sheets)
    for sheet_name in STATEFUL_SHEETS:
        if sheet_name not in headers:
            continue
        for field in STATUS_FIELDS:
            if field not in headers[sheet_name]:
                headers[sheet_name].append(field)
        for row in sheets.get(sheet_name, []):
            if not row.get("状態"):
                row["状態"] = ACTIVE_STATUS
            row.setdefault("状態更新日時", "")
            row.setdefault("状態更新理由", "")
def ensure_attachment_sheet(headers: dict[str, list[str]], sheets: dict[str, list[dict[str, str]]]) -> None:
    if ATTACHMENT_SHEET not in headers:
        headers[ATTACHMENT_SHEET] = list(ATTACHMENT_HEADERS)
        sheets[ATTACHMENT_SHEET] = []
        return
    for field in ATTACHMENT_HEADERS:
        if field not in headers[ATTACHMENT_SHEET]:
            headers[ATTACHMENT_SHEET].append(field)
    sheets.setdefault(ATTACHMENT_SHEET, [])
    for row in sheets[ATTACHMENT_SHEET]:
        for field in ATTACHMENT_HEADERS:
            row.setdefault(field, "")
def is_active_row(row: dict[str, str], disabled_value: str = DELETED_STATUS) -> bool:
    status = str(row.get("状態", "") or ACTIVE_STATUS)
    return status not in {disabled_value, DELETED_STATUS, DISABLED_STATUS}
def active_view(headers: dict[str, list[str]], sheets: dict[str, list[dict[str, str]]]) -> tuple[dict[str, list[str]], dict[str, list[dict[str, str]]]]:
    view_headers = {name: list(values) for name, values in headers.items()}
    view_sheets: dict[str, list[dict[str, str]]] = {}
    for name, rows in sheets.items():
        if name == "項目定義":
            view_sheets[name] = [row for row in rows if str(row.get("状態", "") or ACTIVE_STATUS) != DISABLED_STATUS]
        elif name in STATEFUL_SHEETS:
            view_sheets[name] = [
                row for row in rows
                if str(row.get("状態", "") or ACTIVE_STATUS) not in {DELETED_STATUS, DISABLED_STATUS}
            ]
        else:
            view_sheets[name] = list(rows)
    return view_headers, view_sheets
def make_cell(value: object) -> ET.Element:
    cell = ET.Element(f"{TABLE}table-cell", {f"{OFFICE}value-type": "string"})
    text = xml_safe_text(value)
    if text:
        paragraph = ET.SubElement(cell, f"{TEXT}p")
        paragraph.text = text
    return cell
def make_row(values: list[object]) -> ET.Element:
    row = ET.Element(f"{TABLE}table-row")
    for value in values:
        row.append(make_cell(value))
    return row
def make_table(name: str, headers: list[str], rows: list[dict[str, object]]) -> ET.Element:
    table = ET.Element(f"{TABLE}table", {f"{TABLE}name": name})
    table.append(make_row(headers))
    for row in rows:
        table.append(make_row([row.get(header, "") for header in headers]))
    return table
def write_ods_from_sheets(template_path: Path, output_path: Path, headers: dict[str, list[str]], sheets: dict[str, list[dict[str, str]]]) -> None:
    with zipfile.ZipFile(template_path, "r") as zin:
        root = ET.fromstring(zin.read("content.xml"))
        spreadsheet = root.find("office:body/office:spreadsheet", NS)
        if spreadsheet is None:
            raise RuntimeError("ODS spreadsheet body not found")
        # 2026-09-14 修正: 旧版は**すべての表を消して** APP_SHEETS だけを作り直していたため、
        # 外部（LibreOffice 等）で足した表を保存のたびに失っていた。管理対象の表だけを
        # 入れ替え、管理外の表はそのまま残す。
        for child in list(spreadsheet):
            if child.tag != f"{TABLE}table":
                continue
            if child.attrib.get(f"{TABLE}name", "") in APP_SHEETS:
                spreadsheet.remove(child)
        for name in APP_SHEETS:
            if name in headers:
                rows = [{key: value for key, value in row.items() if not key.startswith("__")} for row in sheets.get(name, [])]
                spreadsheet.append(make_table(name, headers[name], rows))
        content = ET.tostring(root, encoding="utf-8", xml_declaration=True)
        # 一時ファイルは**本番と同じディレクトリ**に作る（別ファイルシステムだと
        # shutil.move がコピー経由になり原子的でない）。fd は必ず閉じる
        # （2026-09-14 修正: 保存 1 回につき 1 個リークしていた）。
        fd, tmp_name = tempfile.mkstemp(suffix=".ods", dir=str(output_path.parent))
        os.close(fd)
        tmp_path = Path(tmp_name)
        with zipfile.ZipFile(tmp_path, "w") as zout:
            for info in zin.infolist():
                new_info = zipfile.ZipInfo(info.filename, date_time=info.date_time)
                new_info.external_attr = info.external_attr
                new_info.comment = info.comment
                new_info.extra = info.extra
                new_info.create_system = info.create_system
                new_info.compress_type = zipfile.ZIP_STORED if info.filename == "mimetype" else info.compress_type
                data = content if info.filename == "content.xml" else zin.read(info.filename)
                zout.writestr(new_info, data)
    # **置き換える前に読めるか確かめる**。壊れた生成物を本番に置くと台帳が開けなくなる。
    try:
        read_ods(tmp_path)
    except Exception as exc:
        tmp_path.unlink(missing_ok=True)
        raise RuntimeError(f"生成した台帳を読み直せませんでした（保存を中止しました）: {exc}") from exc
    os.replace(tmp_path, output_path)   # 同一ディレクトリ内の置換＝原子的
def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()
def ensure_annual_rows_for_active_reps(
    headers: dict[str, list[str]], sheets: dict[str, list[dict[str, str]]]
) -> dict[str, object]:
    ensure_status_columns(headers, sheets)
    rep_ids = {
        row.get("代表ID", "")
        for row in sheets.get("代表マスター", [])
        if row.get("代表ID") and is_active_row(row)
    }
    existing = {
        (row.get("代表ID", ""), row.get("年次項目", ""))
        for row in sheets.get("年次申込", [])
        if is_active_row(row)
    }
    created_by_item = {item: 0 for item in ANNUAL_ITEMS}
    for rep_id in sorted(rep_ids):
        for item in ANNUAL_ITEMS:
            if (rep_id, item) in existing:
                continue
            append_annual_row(headers, sheets, rep_id, item, "×", "年次申込の不足行を補完")
            existing.add((rep_id, item))
            created_by_item[item] += 1
    return {"ok": True, "created": sum(created_by_item.values()), "createdByItem": created_by_item}
def _write_text_atomic(path: Path, text: str, encoding: str = "utf-8") -> None:
    """同じディレクトリに書いてから置換する（配信中に途中の内容が読まれないように）。

    2026-09-14 修正: 従来は本番ファイルを直接 truncate して書いていたため、
    書き込み中に画面が読むと壊れた JSON/JS を受け取る可能性があった。
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(suffix=path.suffix + ".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding=encoding) as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except Exception:
        Path(tmp_name).unlink(missing_ok=True)
        raise
def field_definition_version(sheets: dict) -> str:
    """非表示・無効を含む設定行だけを比較し、一般の台帳編集とは分離する。"""
    rows = sheets.get("項目定義", [])
    raw = json.dumps(rows, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def write_app_data(ods_path: Path, report_path: Path, app_data_path: Path) -> dict[str, object]:
    headers, sheets = read_ods(ods_path)
    ensure_status_columns(headers, sheets)
    view_headers, view_sheets = active_view(headers, sheets)
    app_sheets: dict[str, dict[str, object]] = {}
    public_headers = {name: view_headers[name] for name in UI_SHEETS if name in view_headers}
    public_sheets = {name: view_sheets.get(name, []) for name in public_headers}
    for sheet_name, sheet_headers in public_headers.items():
        app_sheets[sheet_name] = {"headers": sheet_headers, "rows": public_sheets.get(sheet_name, [])}
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "output_ods": str(ods_path),
        "counts": {name: len(rows) for name, rows in view_sheets.items()},
        "stored_counts": {name: len(rows) for name, rows in sheets.items()},
        "deleted_counts": {name: sum(1 for row in rows if str(row.get("状態", "")) == DELETED_STATUS) for name, rows in sheets.items()},
        "disabled_field_count": sum(1 for row in sheets.get("項目定義", []) if str(row.get("状態", "")) == DISABLED_STATUS),
    }
    _write_text_atomic(report_path, json.dumps(report, ensure_ascii=False, indent=2))
    payload = {
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "source": {
            "odsPath": str(ods_path),
            "reportPath": str(report_path),
            "odsSha256": sha256(ods_path),
            "reportSha256": sha256(report_path),
        },
        "fieldDefinitionVersion": field_definition_version(sheets),
        "plannerReport": report,
        "sheetMeta": sheet_meta(public_headers, public_sheets),
        "integrityChecks": integrity_checks(view_sheets),
        "relationshipChecks": relationship_checks(view_sheets),
        "sheets": app_sheets,
    }
    _write_text_atomic(app_data_path,
        "window.CRM_DATA = "
        + json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        + ";\n",
        encoding="utf-8",
    )
    return payload
def backup_ods(ods_path: Path, backup_dir: Path) -> Path:
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    backup_path = backup_dir / f"{ods_path.stem}.{stamp}.ods"
    shutil.copy2(ods_path, backup_path)
    return backup_path
def prune_ods_backups(ods_path: Path, backup_dir: Path, keep: int = MAX_BACKUPS) -> list[Path]:
    if keep < 1 or not backup_dir.exists():
        return []
    backups = sorted(
        backup_dir.glob(f"{ods_path.stem}.*.ods"),
        key=lambda path: (path.stat().st_mtime_ns, path.name),
        reverse=True,
    )
    removed: list[Path] = []
    for backup in backups[keep:]:
        backup.unlink()
        removed.append(backup)
    return removed
class AppState:
    def __init__(
        self,
        ods_path: Path,
        report_path: Path,
        app_data_path: Path,
        backup_dir: Path,
        lock_path: Path,
        mirror_reports: list[Path] | None = None,
        mirror_app_data: list[Path] | None = None,
    ):
        self.ods_path = ods_path
        self.report_path = report_path
        self.app_data_path = app_data_path
        self.backup_dir = backup_dir
        self.lock_path = lock_path
        # 2026-09-14: health で「最後に保存できたのはいつか」を返すため
        self.last_save_at: str = ""
        self.last_save_error: str = ""
        self.mirror_reports = mirror_reports or []
        self.mirror_app_data = mirror_app_data or []
        # 2026-09-14: 再送の重複防止（同じ batchId を 2 回適用しない）と監査ログ
        self.batch_history_path = ods_path.parent.parent / "Run" / "batch-history.json"
        self.audit_log_path = ods_path.parent.parent / "Run" / "audit.jsonl"
        self._batch_history: dict[str, dict[str, object]] = self._load_batch_history()
        # 2026-10-07: 追加候補キー（noteKey）単位の冪等性。異なる batchId での再送
        # （マルチタブの並行送信・レスポンス喪失後の再送）で同じ候補を2度適用しない。
        self.applied_adds_path = ods_path.parent.parent / "Run" / "applied-adds.json"
        self._applied_adds: dict[str, dict[str, object]] = self._load_applied_adds()

    def _load_applied_adds(self) -> dict[str, dict[str, object]]:
        try:
            data = json.loads(self.applied_adds_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def refresh_app_data(self) -> dict[str, object]:
        payload = write_app_data(self.ods_path, self.report_path, self.app_data_path)
        for mirror in self.mirror_reports:
            mirror.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(self.report_path, mirror)
        for mirror in self.mirror_app_data:
            mirror.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(self.app_data_path, mirror)
        return payload

    def _load_batch_history(self) -> dict[str, dict[str, object]]:
        try:
            data = json.loads(self.batch_history_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def _record_batch(self, batch_id: str, summary: dict[str, object]) -> None:
        if not batch_id:
            return
        self._batch_history[batch_id] = {"ts": datetime.now(timezone.utc).isoformat(), **summary}
        items = sorted(self._batch_history.items(), key=lambda kv: str(kv[1].get("ts", "")), reverse=True)[:50]
        self._batch_history = dict(items)
        try:
            self.batch_history_path.parent.mkdir(parents=True, exist_ok=True)
            _write_text_atomic(self.batch_history_path, json.dumps(self._batch_history, ensure_ascii=False, indent=2))
        except OSError as exc:
            # 2026-10-07: 記録失敗を黙殺しない（journal で確認できるようにする）
            print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} API warning: batch-history 書き込み失敗: {exc}", file=sys.stderr, flush=True)

    def _persist_applied_adds(self) -> None:
        """ロック内で呼ぶ。クライアントの tombstone 窓（14日）より広い 30 日だけ保持。"""
        cutoff = datetime.now(timezone.utc) - timedelta(days=30)
        kept: dict[str, dict[str, object]] = {}
        for key, value in self._applied_adds.items():
            try:
                ts = datetime.fromisoformat(str(value.get("ts") or ""))
            except ValueError:
                continue
            if ts >= cutoff:
                kept[key] = value
        kept = dict(sorted(kept.items(), key=lambda kv: str(kv[1].get("ts", "")), reverse=True)[:1000])
        self._applied_adds = kept
        try:
            self.applied_adds_path.parent.mkdir(parents=True, exist_ok=True)
            _write_text_atomic(self.applied_adds_path, json.dumps(self._applied_adds, ensure_ascii=False, indent=2))
        except OSError as exc:
            # 2026-10-07: 記録失敗を黙殺しない（journal で確認できるようにする）
            print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} API warning: applied-adds 書き込み失敗: {exc}", file=sys.stderr, flush=True)

    def append_audit(self, *, user: str, endpoint: str, batch_id: str, notes: list[dict[str, object]] | None, result: dict[str, object]) -> None:
        """誰が何を変えたかを追記する。

        操作者名（環境変数 CRM_AUDIT_USER）を記録する。値はローカルのファイルにのみ
        書き、外部へは出さない（5MB を超えたら 1 世代だけ退避）。
        """
        entry = {
            "ts": datetime.now().astimezone().isoformat(timespec="seconds"),
            "user": user or "unknown",
            "endpoint": endpoint,
            "batchId": batch_id,
            "touched": result.get("touched"),
            "changes": [
                {
                    "type": str(note.get("targetType") or note.get("status") or ""),
                    "sheet": str(note.get("sheetName") or ""),
                    "rowId": str(note.get("targetId") or ""),
                    "field": str(note.get("fieldName") or note.get("itemName") or note.get("field") or ""),
                    "before": str(note.get("currentValue") or note.get("baseValue") or ""),
                    "after": str(note.get("newValue") or note.get("status") or ""),
                }
                for note in (notes or [])[:200]
            ],
        }
        try:
            self.audit_log_path.parent.mkdir(parents=True, exist_ok=True)
            if self.audit_log_path.is_file() and self.audit_log_path.stat().st_size > 5 * 1024 * 1024:
                rotated = self.audit_log_path.with_suffix(".jsonl.1")
                os.replace(self.audit_log_path, rotated)
            with self.audit_log_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def locked_update(self, updater, *, batch_id: str = "", user: str = "", notes: list[dict[str, object]] | None = None, endpoint: str = ""):
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        with self.lock_path.open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            # 2026-10-07: batchId の重複判定と登録は両方ロック内で行う
            # （ロック外で判定すると、並行の 2 リクエストが同時に通って二重適用する）
            if batch_id and batch_id in self._batch_history:
                previous = dict(self._batch_history[batch_id])
                previous.update({"ok": True, "duplicate": True, "type": "batch"})
                fcntl.flock(lock, fcntl.LOCK_UN)
                return previous
            headers, sheets = read_ods(self.ods_path)
            result = updater(headers, sheets)
            # 2026-10-07: 追加候補（noteKey）の適用記録は **ODS の disk 確定より前**に書く。
            # 旧順（ODS 確定→記録）では「確定した直後にクラッシュ」すると記録だけが失われ、
            # 再送で同じ候補が2度適用される（重複行）。新順では「記録後にクラッシュ」しても
            # ODS に行が無い状態のままなので、再送は行IDの存在検証で再適用する（重複ゼロ・
            # 失われもしない）。同じ候補の再送を「1回分」に固定する。
            applied_adds = result.get("appliedAdds")
            if isinstance(applied_adds, dict) and applied_adds:
                ts_now = datetime.now(timezone.utc).isoformat()
                for note_key, info in applied_adds.items():
                    self._applied_adds[str(note_key)] = {"ts": ts_now, "batchId": batch_id, **(info if isinstance(info, dict) else {})}
                self._persist_applied_adds()
                # appliedAdds は外部レスポンスには不要（監査ログに含めないよう外す）
                result.pop("appliedAdds", None)
            backup = backup_ods(self.ods_path, self.backup_dir)
            removed_backups = prune_ods_backups(self.ods_path, self.backup_dir)
            write_ods_from_sheets(self.ods_path, self.ods_path, headers, sheets)
            # ODS が disk に確定した直後に batch 記録・監査ログを残す
            # （派生データの refresh に失敗しても「何が保存されたか」は残る）
            self._record_batch(batch_id, {"touched": result.get("touched"), "user": user or "unknown", "endpoint": endpoint})
            if batch_id:
                result["batchId"] = batch_id
            self.append_audit(user=user, endpoint=endpoint, batch_id=batch_id, notes=notes, result=result)
            try:
                payload = self.refresh_app_data()
                self.last_save_at = str(payload.get("generatedAt") or "")
                self.last_save_error = ""
            except Exception as exc:
                # refresh の失敗は ODS 保存の成功を覆さない（警告のみ）
                self.last_save_error = str(exc)
                payload = {
                    "generatedAt": datetime.now().astimezone().isoformat(timespec="seconds"),
                    "source": {"odsSha256": sha256(self.ods_path)},
                }
            fcntl.flock(lock, fcntl.LOCK_UN)
        result["backup"] = str(backup)
        result["removedBackups"] = [str(path) for path in removed_backups]
        result["odsSha256"] = payload["source"]["odsSha256"]
        result["updatedAt"] = payload["generatedAt"]
        if endpoint == "save-batch" and "fieldDefinitionVersion" in payload:
            result["fieldDefinitionVersion"] = payload["fieldDefinitionVersion"]
        return result
def app_data_ods_hash(app_data_path: Path) -> str:
    """app-data.js に埋め込まれた ODS のハッシュを読む（先頭だけ読む・1MB を読まない）。"""
    try:
        with app_data_path.open("r", encoding="utf-8") as handle:
            head = handle.read(4096)
    except OSError:
        return ""
    match = re.search(r'"odsSha256":"([0-9a-f]{64})"', head)
    return match.group(1) if match else ""
