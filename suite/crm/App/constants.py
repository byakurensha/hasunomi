"""スキーマ定数（シート・列・状態・上限）"""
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

# health の標準形の version 値（「1.0」形式）
SERVICE_VERSION = "1.0"

NS = {
    "office": "urn:oasis:names:tc:opendocument:xmlns:office:1.0",
    "table": "urn:oasis:names:tc:opendocument:xmlns:table:1.0",
    "text": "urn:oasis:names:tc:opendocument:xmlns:text:1.0",
}
OFFICE = f"{{{NS['office']}}}"
TABLE = f"{{{NS['table']}}}"
TEXT = f"{{{NS['text']}}}"
ATTACHMENT_SHEET = "添付メタデータ"
ATTACHMENT_HEADERS = ["添付ID", "対象シート", "対象ID", "file_id", "web_view_link", "display_name", "mime_type", "size", "uploaded_at", "source"]
APP_SHEETS = ["使い方", "項目定義", "代表マスター", "現在帳明細", "過去帳明細", "法要履歴", "年次申込", ATTACHMENT_SHEET, "移行検査", "取込元_顧客管理", "取込元_葬儀名簿"]
UI_SHEETS = ["使い方", "項目定義", "代表マスター", "現在帳明細", "過去帳明細", "法要履歴", "年次申込", ATTACHMENT_SHEET, "移行検査"]
ROW_ID_FIELDS = ["現在帳ID", "過去帳ID", "法要ID", "法事ID", "年次申込ID", "候補ID", "代表ID", "添付ID"]
STATUS_FIELDS = ["状態", "状態更新日時", "状態更新理由"]
ACTIVE_STATUS = "有効"
DELETED_STATUS = "削除済み"
DISABLED_STATUS = "無効"
STATEFUL_SHEETS = ["項目定義", "代表マスター", "現在帳明細", "過去帳明細", "法要履歴", "年次申込", ATTACHMENT_SHEET]
PROTECTED_FIELDS = {"代表ID", "現在帳ID", "過去帳ID", "法要ID", "法事ID", "年次申込ID", "取込元", "取込元行", "元ID/番号", *STATUS_FIELDS}
EDITABLE_FIELDS = {
    "代表マスター": {"代表者名", "ふりがな", "郵便番号", "代表住所1", "代表住所2", "代表電話番号", "メールアドレス", "代表者生年月日", "備考"},
    "現在帳明細": {"氏名", "ふりがな", "生年月日", "代表者との関係", "郵便番号", "住所", "電話番号", "備考"},
    "過去帳明細": {"俗名", "俗名ふりがな", "戒名", "戒名ふりがな", "命日年", "命日月", "命日日", "行年", "代表者との関係", "納骨区分", "備考"},
    "法要履歴": {"実施状態", "備考"},
    "年次申込": {"申込状態", "備考"},
}
MEMORIAL_ITEMS = ["葬儀", "四十九日", "一周忌", "三回忌", "七回忌", "十三回忌", "十七回忌", "二十三回忌", "二十七回忌", "三十三回忌"]
ANNUAL_ITEMS = ["寺報送付", "年間祈願", "年間回向", "塔婆申込"]
LEGACY_TOBA_ITEMS = {"春彼岸塔婆", "お盆塔婆", "秋彼岸塔婆"}
MAX_BACKUPS = 50
PDF_FONT_FAMILY = "Noto Sans CJK JP"
RETIRED_FIELDS = {("年次申込", "年度")}
MAX_FIELD_DEFINITIONS_PER_SAVE = 500
MAX_FIELD_NAME_LENGTH = 100
MAX_ADD_VALUES_PER_NOTE = 100
for prefix, uri in NS.items():
    ET.register_namespace(prefix, uri)
