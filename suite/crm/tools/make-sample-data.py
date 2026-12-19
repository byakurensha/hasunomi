#!/usr/bin/env python3
"""架空サンプル ODS の生成（汎用・MIT）。

実データは一切使いません。名前・住所・電話・メールはすべて架空の
サンプル値（example.com 等）です。

使い方:
  python3 tools/make-sample-data.py                  # 架空サンプル（data/crm.ods）
  python3 tools/make-sample-data.py --empty          # 空の台帳（見出しのみ）
  python3 tools/make-sample-data.py --out PATH       # 出力先
"""
from __future__ import annotations

import argparse
import zipfile
from datetime import datetime
from pathlib import Path
from xml.etree import ElementTree as ET

NS = {
    "office": "urn:oasis:names:tc:opendocument:xmlns:office:1.0",
    "table": "urn:oasis:names:tc:opendocument:xmlns:table:1.0",
    "text": "urn:oasis:names:tc:opendocument:xmlns:text:1.0",
    "meta": "urn:oasis:names:tc:opendocument:xmlns:meta:1.0",
    "dc": "http://purl.org/dc/elements/1.1/",
}
for prefix, uri in NS.items():
    ET.register_namespace(prefix, uri)

OFFICE = f"{{{NS['office']}}}"
TABLE = f"{{{NS['table']}}}"
TEXT = f"{{{NS['text']}}}"
DC = f"{{{NS['dc']}}}"

STATUS = ["状態", "状態更新日時", "状態更新理由"]

SHEET_SPECS: dict[str, list[str]] = {
    "使い方": ["項目"],
    "項目定義": ["定義ID", "対象シート", "項目名", "ODS列", "順番", "表示", "修正入力", "必須", "入力形式", "説明", *STATUS],
    "代表マスター": ["代表ID", "取込元", "取込元行", "元ID/番号", "代表者名", "ふりがな", "郵便番号", "代表住所1", "代表住所2", "代表電話番号", "メールアドレス", "代表者生年月日", "備考", *STATUS],
    "現在帳明細": ["現在帳ID", "代表ID", "取込元", "取込元行", "氏名", "ふりがな", "生年月日", "代表者との関係", "郵便番号", "住所", "電話番号", "備考", *STATUS],
    "過去帳明細": ["過去帳ID", "代表ID", "取込元", "取込元行", "俗名", "俗名ふりがな", "戒名", "戒名ふりがな", "命日年", "命日月", "命日日", "行年", "代表者との関係", "納骨区分", "備考", *STATUS],
    "法要履歴": ["法要ID", "法事ID", "代表ID", "過去帳ID", "法事項目", "元データ内容", "実施状態", "備考", *STATUS],
    "年次申込": ["年次申込ID", "代表ID", "年次項目", "元データ内容", "申込状態", "備考", *STATUS],
    "添付メタデータ": ["添付ID", "対象シート", "対象ID", "file_id", "web_view_link", "display_name", "mime_type", "size", "uploaded_at", "source", *STATUS],
    "移行検査": ["検査項目", "結果"],
}

MEMORIAL_ITEMS = ["葬儀", "四十九日", "一周忌", "三回忌", "七回忌", "十三回忌", "十七回忌", "二十三回忌", "二十七回忌", "三十三回忌"]
ANNUAL_ITEMS = ["寺報送付", "年間祈願", "年間回向", "塔婆申込"]


def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def make_cell(value: object) -> ET.Element:
    cell = ET.Element(f"{TABLE}table-cell", {f"{OFFICE}value-type": "string"})
    text = str(value if value is not None else "")
    if text:
        paragraph = ET.SubElement(cell, f"{TEXT}p")
        paragraph.text = text
    return cell


def make_row(values: list[object]) -> ET.Element:
    row = ET.Element(f"{TABLE}table-row")
    for value in values:
        row.append(make_cell(value))
    return row


def build_content_xml(headers: dict[str, list[str]], rows: dict[str, list[dict[str, object]]]) -> bytes:
    root = ET.Element(f"{OFFICE}document-content")
    body = ET.SubElement(root, f"{OFFICE}body")
    spreadsheet = ET.SubElement(body, f"{OFFICE}spreadsheet")
    for name, sheet_headers in headers.items():
        table = ET.Element(f"{TABLE}table", {f"{TABLE}name": name})
        table.append(make_row(sheet_headers))
        for row in rows.get(name, []):
            table.append(make_row([row.get(header, "") for header in sheet_headers]))
        spreadsheet.append(table)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def build_meta_xml() -> bytes:
    root = ET.Element(f"{OFFICE}document-meta")
    meta = ET.SubElement(root, f"{OFFICE}meta")
    ET.SubElement(meta, f"{DC}title").text = "寺院顧客管理 サンプルデータ"
    ET.SubElement(meta, f"{DC}description").text = "架空のサンプルデータ（実データなし）。MIT ライセンスで配布。"
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


STYLES_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<office:styles xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" xmlns:style="urn:oasis:names:tc:opendocument:xmlns:style:1.0" xmlns:fo="urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0">
  <style:styles office:version="1.2"/>
</office:styles>
"""

MANIFEST_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<manifest xmlns="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0" manifest-version="1.2">
  <file-entry full-path="mimetype" media-type="application/vnd.oasis.opendocument.spreadsheet"/>
  <file-entry full-path="/" media-type="application/vnd.oasis.opendocument.spreadsheet"/>
  <file-entry full-path="content.xml" media-type="text/xml"/>
  <file-entry full-path="styles.xml" media-type="text/xml"/>
  <file-entry full-path="meta.xml" media-type="text/xml"/>
</manifest>
"""


def sample_rows() -> dict[str, list[dict[str, object]]]:
    """架空のサンプル行（実データではない）。"""
    stamp = now_text()
    reps = [
        {
            "代表ID": "R00001", "取込元": "サンプル", "取込元行": "", "元ID/番号": "",
            "代表者名": "サンプル 太郎", "ふりがな": "サンプル タロウ",
            "郵便番号": "000-0000", "代表住所1": "サンプル市サンプル町1丁目1-1", "代表住所2": "サンプルビル101",
            "代表電話番号": "000-0000-0000", "メールアドレス": "sample-taro@example.com",
            "代表者生年月日": "1950-04-01", "備考": "架空のサンプル代表者です。",
            "状態": "有効", "状態更新日時": stamp, "状態更新理由": "サンプル生成",
        },
        {
            "代表ID": "R00002", "取込元": "サンプル", "取込元行": "", "元ID/番号": "",
            "代表者名": "サンプル 花子", "ふりがな": "サンプル ハナコ",
            "郵便番号": "000-0001", "代表住所1": "サンプル市サンプル町2丁目2-2", "代表住所2": "",
            "代表電話番号": "000-0000-1111", "メールアドレス": "sample-hanako@example.com",
            "代表者生年月日": "1955-08-15", "備考": "",
            "状態": "有効", "状態更新日時": stamp, "状態更新理由": "サンプル生成",
        },
    ]
    current = [
        {
            "現在帳ID": "C0001", "代表ID": "R00001", "取込元": "サンプル", "取込元行": "",
            "氏名": "サンプル 太郎", "ふりがな": "サンプル タロウ", "生年月日": "1950-04-01",
            "代表者との関係": "本人", "郵便番号": "000-0000", "住所": "サンプル市サンプル町1丁目1-1",
            "電話番号": "000-0000-0000", "備考": "", "状態": "有効", "状態更新日時": stamp, "状態更新理由": "サンプル生成",
        },
        {
            "現在帳ID": "C0002", "代表ID": "R00001", "取込元": "サンプル", "取込元行": "",
            "氏名": "サンプル 次郎", "ふりがな": "サンプル ジロウ", "生年月日": "1975-02-20",
            "代表者との関係": "長男", "郵便番号": "000-0000", "住所": "サンプル市サンプル町1丁目1-1",
            "電話番号": "", "備考": "", "状態": "有効", "状態更新日時": stamp, "状態更新理由": "サンプル生成",
        },
        {
            "現在帳ID": "C0003", "代表ID": "R00002", "取込元": "サンプル", "取込元行": "",
            "氏名": "サンプル 三郎", "ふりがな": "サンプル サブロウ", "生年月日": "1980-11-05",
            "代表者との関係": "弟", "郵便番号": "000-0001", "住所": "サンプル市サンプル町2丁目2-2",
            "電話番号": "", "備考": "", "状態": "有効", "状態更新日時": stamp, "状態更新理由": "サンプル生成",
        },
    ]
    past = [
        {
            "過去帳ID": "D0001", "代表ID": "R00001", "取込元": "サンプル", "取込元行": "",
            "俗名": "サンプル 太郎", "俗名ふりがな": "サンプル タロウ", "戒名": "山样本号 信徳",
            "戒名ふりがな": "ヤマモトゴウ シントク", "命日年": "2010", "命日月": "3", "命日日": "12",
            "行年": "60", "代表者との関係": "父", "納骨区分": "本堂", "備考": "架空のサンプル過去帳です。",
            "状態": "有効", "状態更新日時": stamp, "状態更新理由": "サンプル生成",
        },
        {
            "過去帳ID": "D0002", "代表ID": "R00002", "取込元": "サンプル", "取込元行": "",
            "俗名": "サンプル 花子", "俗名ふりがな": "サンプル ハナコ", "戒名": "水样本号 妙花",
            "戒名ふりがな": "ミナモトゴウ ミョウカ", "命日年": "2018", "命日月": "7", "命日日": "20",
            "行年": "63", "代表者との関係": "本人", "納骨区分": "本堂", "備考": "",
            "状態": "有効", "状態更新日時": stamp, "状態更新理由": "サンプル生成",
        },
    ]
    memorial: list[dict[str, object]] = []
    for index, past_row in enumerate(past, start=1):
        for item_index, item in enumerate(MEMORIAL_ITEMS, start=1):
            memorial.append({
                "法要ID": f"H{index:04d}{item_index:02d}", "法事ID": "", "代表ID": past_row["代表ID"],
                "過去帳ID": past_row["過去帳ID"], "法事項目": item, "元データ内容": "",
                "実施状態": "×", "備考": "", "状態": "有効", "状態更新日時": stamp, "状態更新理由": "サンプル生成",
            })
    annual: list[dict[str, object]] = []
    for index, rep in enumerate(reps, start=1):
        for item_index, item in enumerate(ANNUAL_ITEMS, start=1):
            annual.append({
                "年次申込ID": f"Y{index:04d}{item_index:02d}", "代表ID": rep["代表ID"],
                "年次項目": item, "元データ内容": "", "申込状態": "×", "備考": "",
                "状態": "有効", "状態更新日時": stamp, "状態更新理由": "サンプル生成",
            })
    field_defs = [
        {
            "定義ID": "FD0001", "対象シート": "代表マスター", "項目名": "代表者名", "ODS列": "既存列",
            "順番": "1", "表示": "表示", "修正入力": "可", "必須": "", "入力形式": "テキスト",
            "説明": "代表者の氏名（サンプル定義）", "状態": "有効", "状態更新日時": stamp, "状態更新理由": "サンプル生成",
        },
    ]
    return {
        "使い方": [
            {"項目": "これは汎用サンプルです。名前・住所・電話・メールはすべて架空の値です。"},
            {"項目": "保存すると data/backups/ に自動バックアップされます。"},
        ],
        "項目定義": field_defs,
        "代表マスター": reps,
        "現在帳明細": current,
        "過去帳明細": past,
        "法要履歴": memorial,
        "年次申込": annual,
        "添付メタデータ": [],
        "移行検査": [{"検査項目": "サンプル生成", "結果": "OK"}],
    }


def empty_rows() -> dict[str, list[dict[str, object]]]:
    return {name: [] for name in SHEET_SPECS}


def write_ods(path: Path, rows: dict[str, list[dict[str, object]]]) -> None:
    headers = {name: list(spec) for name, spec in SHEET_SPECS.items()}
    content = build_content_xml(headers, rows)
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as archive:
        info = zipfile.ZipInfo("mimetype", date_time=datetime.now().timetuple()[:6])
        info.compress_type = zipfile.ZIP_STORED
        archive.writestr(info, "application/vnd.oasis.opendocument.spreadsheet")
        archive.writestr("content.xml", content)
        archive.writestr("styles.xml", STYLES_XML)
        archive.writestr("meta.xml", build_meta_xml())
        archive.writestr("META-INF/manifest.xml", MANIFEST_XML)


def main() -> None:
    parser = argparse.ArgumentParser(description="架空サンプル ODS の生成（実データなし）")
    parser.add_argument("--out", default=str(Path(__file__).resolve().parent.parent / "data" / "crm.ods"))
    parser.add_argument("--empty", action="store_true", help="見出しのみの空の台帳を作る")
    args = parser.parse_args()
    rows = empty_rows() if args.empty else sample_rows()
    write_ods(Path(args.out), rows)
    kind = "空の台帳" if args.empty else "架空サンプル"
    print(f"{kind} を出力しました: {args.out}")


if __name__ == "__main__":
    main()