"""監査ログ（Run/audit.jsonl）の読み出し"""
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

def _audit_note(body: dict[str, object], value_key: str) -> dict[str, object]:
    """監査ログ用に、値の入った項目名を newValue へ寄せる（save-field/save-check 用）。"""
    return {**body, "newValue": body.get(value_key, body.get("newValue", ""))}
def read_audit_entries(audit_path: Path, limit: int = 50, user: str = "", since: str = "") -> list[dict[str, object]]:
    """監査ログの末尾から読む（読取専用・新しい順）。2026-09-14 追加。"""
    if not audit_path.is_file():
        return []
    entries: list[dict[str, object]] = []
    try:
        with audit_path.open("r", encoding="utf-8") as handle:
            lines = handle.readlines()
    except OSError:
        return []
    for line in reversed(lines):
        line = line.strip()
        if not line:
            continue
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            continue
        if user and str(entry.get("user", "")) != user:
            continue
        if since and str(entry.get("ts", "")) < since:
            continue
        entries.append(entry)
        if len(entries) >= max(1, min(limit, 500)):
            break
    return entries
