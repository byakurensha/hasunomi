"""アップロードアプリの設定（汎用版）。

設定は **env とこの冒頭の CONFIG 節**だけで決める。
既定値は「外部連携なし・ローカル保存・空の保存先ポリシー」で動く。
内部ホスト名・内部パス・固有の団体名・実データは含めない。
"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Any

APP_ROOT = Path(__file__).resolve().parents[1]

# --------------------------------------------------------------------------
# CONFIG 節（既定値。すべて環境変数で上書きできる）
# --------------------------------------------------------------------------
HOST = os.environ.get("UPLOAD_HOST", "127.0.0.1")
PORT = int(os.environ.get("UPLOAD_PORT", "8080"))

# データ置き場（既定はアプリ配下の data/。一時領域・保存先・監査ログ）
DATA_DIR = Path(os.environ.get("UPLOAD_DATA_DIR", str(APP_ROOT / "data")))
STAGING_ROOT = DATA_DIR / "staging"
AUDIT_LOG = DATA_DIR / "audit.jsonl"

# 保存先ポリシー（JSON）。既定は同梱の policy.json（ローカル保存先 1 か所のみ・
# クラウド保存先のエントリは enabled:false）。実運用では自前のポリシーを
# UPLOAD_POLICY_PATH で指定する。
POLICY_PATH = Path(os.environ.get("UPLOAD_POLICY_PATH", str(APP_ROOT / "policy.json")))

STATIC_DIR = APP_ROOT / "static"

# 制限（既定値は汎用の安全側）
MAX_UPLOAD_BYTES = int(os.environ.get("UPLOAD_MAX_BYTES", str(150 * 1024 * 1024)))
UPLOAD_TTL_SECONDS = int(os.environ.get("UPLOAD_TTL_SECONDS", str(24 * 60 * 60)))
MAX_TEXT_CHARS = 12_000
ANALYZE_CONCURRENCY = int(os.environ.get("UPLOAD_ANALYZE_CONCURRENCY", "2"))
SAVE_CONCURRENCY = int(os.environ.get("UPLOAD_SAVE_CONCURRENCY", "2"))
SAVE_QUEUE_LIMIT = int(os.environ.get("UPLOAD_SAVE_QUEUE_LIMIT", "8"))
STAGING_TOTAL_LIMIT_BYTES = int(
    os.environ.get("UPLOAD_STAGING_TOTAL_LIMIT_BYTES", str(4 * 1024 ** 3))
)

# 外部 OCR（**既定は無効**。UPLOAD_OCR_URL または UPLOAD_OCR_CMD を設定した
# ときだけ、解析・検索可能 PDF の文字読み取りに使う）
OCR_URL = os.environ.get("UPLOAD_OCR_URL", "").strip()
OCR_CMD = os.environ.get("UPLOAD_OCR_CMD", "").strip()
# 検索可能 PDF を作る外部コマンド（**既定は無効**。空なら画像/PDF は原本を保存）
SEARCHABLE_PDF_CMD = os.environ.get("UPLOAD_SEARCHABLE_PDF_CMD", "").strip()

# pdftotext（あれば born-digital PDF の文字取自に使う。無ければ OCR 経路のみ）
PDFTOTEXT = os.environ.get("UPLOAD_PDFTOTEXT", "").strip() or (shutil.which("pdftotext") or "")
PDFINFO = os.environ.get("UPLOAD_PDFINFO", "").strip() or (shutil.which("pdfinfo") or "")

# rclone によるクラウド保存（**既定は無効**。UPLOAD_ENABLE_RCLONE=1 と
# rclone の設置・ポリシー側の有効化が揃ったときだけ使う）
RCLONE_ENABLED = os.environ.get("UPLOAD_ENABLE_RCLONE", "0") == "1"
RCLONE_BIN = (
    os.environ.get("UPLOAD_RCLONE_BIN", "").strip()
    or (shutil.which("rclone") if RCLONE_ENABLED else "")
)

TEXT_EXTRACT_TIMEOUT_SECONDS = 180
SEARCHABLE_PDF_TIMEOUT_SECONDS = 300
DESTINATION_LIST_TIMEOUT_SECONDS = 90
DESTINATION_UPLOAD_TIMEOUT_SECONDS = 300

# 画像は保存時に検索可能 PDF へ変換する（外部コマンドが設定されているとき）
IMAGE_EXTENSIONS = {
    ".jpg", ".jpeg", ".png", ".tif", ".tiff", ".heic", ".heif",
    ".webp", ".gif", ".bmp",
}

# 本文を取れない形式（命名は元ファイル名から作る）
NO_CONTENT_EXTRACT_EXTENSIONS = {
    ".zip", ".7z", ".rar", ".tar", ".gz", ".bz2", ".xz",
    ".mp4", ".mov", ".m4v", ".avi", ".wmv", ".mkv",
    ".mp3", ".m4a", ".wav", ".aiff", ".flac",
    ".pages", ".numbers", ".key", ".ai", ".psd", ".indd",
}


# --------------------------------------------------------------------------
# 保存先ポリシー
# --------------------------------------------------------------------------
def load_policy() -> dict[str, Any]:
    """保存先ポリシーを読む。壊れていれば例外（黙って既定値に落とさない）。"""
    return json.loads(POLICY_PATH.read_text(encoding="utf-8"))


def destinations() -> list[dict[str, Any]]:
    """保存先として選べる先（enabled が false のものは出さない）。"""
    policy = load_policy()
    items: list[dict[str, Any]] = []
    for key, item in (policy.get("destinations") or {}).items():
        if item.get("enabled", False) is not True:
            continue
        items.append(
            {
                "key": str(key),
                "name": str(item.get("name") or key),
                "backend": str(item.get("backend") or "local"),
                "path": str(item.get("path") or ""),
                "remote": str(item.get("remote") or ""),
            }
        )
    return sorted(items, key=lambda item: item["key"])


def destination_by_key(destination_key: str) -> dict[str, Any]:
    for item in destinations():
        if item["key"] == destination_key:
            return item
    raise ValueError("その保存先には保存できません。保存先を選び直してください。")


def org_names() -> list[str]:
    """団体名の候補（命名の推定と UI の候補リストに使う）。既定は空。"""
    try:
        policy = load_policy()
    except (OSError, json.JSONDecodeError):
        return []
    names = policy.get("org_names") or []
    return [str(name) for name in names if str(name).strip()]


def dependency_status() -> dict[str, bool]:
    """health 用。**保存が本当にできるか**を表す。"""
    return {
        "policy": POLICY_PATH.is_file(),
        "destinations": bool(destinations()),
        "pdftotext": bool(PDFTOTEXT) and Path(PDFTOTEXT).is_file(),
        "ocr": bool(OCR_URL or OCR_CMD),
        "searchable_pdf": bool(SEARCHABLE_PDF_CMD),
        "rclone": bool(RCLONE_ENABLED and RCLONE_BIN),
    }


def ready_to_save() -> bool:
    """保存に必須の依存がすべて揃っているか（ポリシーと保存先の存在）。"""
    status = dependency_status()
    return bool(status["policy"] and status["destinations"])
