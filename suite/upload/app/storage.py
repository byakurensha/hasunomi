"""保存先の抽象（汎用版）。

バックエンドは 2 種類:
  * `local`（既定）: サーバー側のディレクトリへ保存。外部送信なし。
  * `rclone`（**既定は無効**）: `UPLOAD_ENABLE_RCLONE=1` と rclone の設置、
    ポリシー側エントリの enabled:true が揃ったときだけ使う。
    シェルを介さず `subprocess.run(list)` のみ（コマンド注入の形を作らない）。

同名のファイルは上書きしない（名前を変えるよう促す）。
"""

from __future__ import annotations

import json
import shutil
import subprocess
import threading
import uuid
from pathlib import Path
from typing import Any

import config

# 同名ファイルの同時保存を防ぐ
_UPLOAD_LOCK = threading.Lock()


class DestinationError(RuntimeError):
    """保存先の操作の失敗（利用者に見せてよい日本語メッセージ）。"""


def _run(command: list[str], timeout: int) -> subprocess.CompletedProcess[str]:
    try:
        result = subprocess.run(
            command, text=True, capture_output=True, timeout=timeout, check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise DestinationError(f"保存先の応答がありませんでした（{timeout} 秒で中断）。時間をおいて試してください。") from exc
    except FileNotFoundError as exc:
        raise DestinationError("保存先の道具が見つかりません（サーバー設定の問題です）。") from exc
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip().splitlines()
        message = detail[-1][:200] if detail else "理由不明"
        raise DestinationError(f"保存先の操作に失敗しました（{message}）")
    return result


def save_file(destination: dict[str, Any], source: Path, filename: str, progress: Any = None) -> dict[str, Any]:
    """保存先へ 1 ファイル保存する（同名があれば保存しない）。"""
    if not source.is_file():
        raise DestinationError("保存するファイルが見つかりません。もう一度ファイルを選んでください。")
    size = source.stat().st_size
    if size > config.MAX_UPLOAD_BYTES:
        raise DestinationError(f"ファイルが大きすぎます（{size // (1024 * 1024)}MB）。上限までにしてください。")

    backend = str(destination.get("backend") or "local")
    if backend == "local":
        return _save_local(destination, source, filename, size)
    if backend == "rclone":
        return _save_rclone(destination, source, filename, size, progress)
    raise DestinationError(f"未知の保存先形式です（{backend}）。ポリシーを確認してください。")


# --------------------------------------------------------------------------
# local バックエンド（既定・外部送信なし）
# --------------------------------------------------------------------------
def _local_root(destination: dict[str, Any]) -> Path:
    raw = destination.get("path") or ""
    path = Path(raw) if raw else (config.DATA_DIR / "saved")
    if not path.is_absolute():
        path = config.APP_ROOT / path
    return path


def _save_local(destination: dict[str, Any], source: Path, filename: str, size: int) -> dict[str, Any]:
    root = _local_root(destination)
    root.mkdir(parents=True, exist_ok=True)
    with _UPLOAD_LOCK:
        target = root / filename
        if target.exists():
            raise DestinationError("同じ名前のファイルが保存先にあります。名前を少し変えて、もう一度保存してください。")
        tmp = root / f".upload-tmp-{uuid.uuid4().hex}{Path(filename).suffix}"
        shutil.copy2(source, tmp)
        if tmp.stat().st_size != size:
            tmp.unlink(missing_ok=True)
            raise DestinationError("保存先への書き込みを検証できませんでした。もう一度お試しください。")
        tmp.rename(target)
    return {
        "filename": filename,
        "destination_key": destination.get("key", ""),
        "destination_name": destination.get("name", ""),
        "unverified": False,
        "file_id": "",
        "web_view_link": "",
        "mime_type": _guess_mime(filename),
        "size": size,
        "local_path": str(target),
    }


# --------------------------------------------------------------------------
# rclone バックエンド（既定は無効。UPLOAD_ENABLE_RCLONE=1 のときのみ）
# --------------------------------------------------------------------------
def _rclone_ready() -> bool:
    return config.RCLONE_ENABLED and bool(config.RCLONE_BIN) and Path(config.RCLONE_BIN).is_file()


def _file_exists(remote: str, remote_path: str, filename: str) -> bool:
    result = _run(
        [config.RCLONE_BIN, "lsjson", "--files-only", "--stat", f"{remote}:{filename}"],
        timeout=config.DESTINATION_LIST_TIMEOUT_SECONDS,
    )
    text = (result.stdout or "").strip()
    if text == "null":
        return False
    if not text:
        # 空の出力は「無い」ではなく**判定できない**。安全側に倒して「ある」と扱う
        raise DestinationError("保存先を確認できませんでした。少し待って、もう一度お試しください。")
    try:
        item = json.loads(text)
    except json.JSONDecodeError as exc:
        raise DestinationError("保存先の確認結果を読めませんでした。少し待って、もう一度お試しください。") from exc
    if not isinstance(item, dict):
        raise DestinationError("保存先の確認結果が想定と違います。少し待って、もう一度お試しください。")
    return bool(item.get("Name") or item.get("ID"))


def _file_metadata(remote: str, filename: str) -> dict[str, Any]:
    result = _run(
        [config.RCLONE_BIN, "lsjson", "--files-only", "--stat", f"{remote}:{filename}"],
        timeout=config.DESTINATION_LIST_TIMEOUT_SECONDS,
    )
    try:
        item = json.loads(result.stdout)
    except json.JSONDecodeError:
        item = {}
    if not isinstance(item, dict):
        item = {}
    file_id = str(item.get("ID") or "")
    return {
        "file_id": file_id,
        "web_view_link": "",
        "mime_type": str(item.get("MimeType") or _guess_mime(filename)),
        "size": item["Size"] if type(item.get("Size")) is int and item["Size"] >= 0 else None,
    }


def _save_rclone(destination: dict[str, Any], source: Path, filename: str, size: int,
                 progress: Any = None) -> dict[str, Any]:
    if not _rclone_ready():
        raise DestinationError(
            "この保存先は現在使えません（rclone 保存は既定で無効です）。"
            "UPLOAD_ENABLE_RCLONE=1 と rclone の設置を確認してください。"
        )
    remote = destination.get("remote") or ""
    if not remote:
        raise DestinationError("保存先のリモート指定がありません。ポリシーを確認してください。")

    _notify(progress, "exists", "保存先に同じ名前のファイルがないか確認しています")
    with _UPLOAD_LOCK:
        if _file_exists(remote, remote, filename):
            raise DestinationError("同じ名前のファイルが保存先にあります。名前を少し変えて、もう一度保存してください。")
        tmp_name = f".upload-tmp-{uuid.uuid4().hex}{Path(filename).suffix}"
        _notify(progress, "upload", "保存先へ送っています")
        _run(
            [config.RCLONE_BIN, "copyto", remote, str(source), f"{remote}:{tmp_name}"],
            timeout=config.DESTINATION_UPLOAD_TIMEOUT_SECONDS,
        )
        tmp_id = ""
        try:
            tmp_id = _file_metadata(remote, tmp_name).get("file_id") or ""
        except DestinationError:
            tmp_id = ""
        try:
            _notify(progress, "rename", "保存先に最終の名前を付けています")
            _run(
                [config.RCLONE_BIN, "moveto", remote, f"{remote}:{tmp_name}", f"{remote}:{filename}"],
                timeout=config.DESTINATION_LIST_TIMEOUT_SECONDS,
            )
        except DestinationError:
            _purge_quiet(remote, tmp_name)
            raise

    _notify(progress, "verify", "保存できたか確認しています")
    try:
        metadata = _file_metadata(remote, filename)
    except DestinationError as exc:
        metadata = {
            "file_id": "",
            "web_view_link": "",
            "mime_type": _guess_mime(filename),
            "size": None,
            "metadata_error": str(exc)[:200],
        }
    remote_size = metadata.get("size")
    size_ok = type(remote_size) is int and remote_size == size and size > 0
    unverified = not (tmp_id and metadata.get("file_id") and size_ok)
    if not size_ok:
        metadata["verification_warning"] = (
            "保存先のサイズを取得できませんでした。" if remote_size is None else
            f"送信時 {size} バイト、保存先 {remote_size} バイト。保存を確認できません。"
        )
    return {
        "filename": filename,
        "destination_key": destination.get("key", ""),
        "destination_name": destination.get("name", ""),
        "unverified": unverified,
        **metadata,
    }


def _purge_quiet(remote: str, filename: str) -> None:
    """1 ファイルを削除する（片付けの最善努力）。"""
    try:
        _run(
            [config.RCLONE_BIN, "deletefile", remote, f"{remote}:{filename}"],
            timeout=config.DESTINATION_LIST_TIMEOUT_SECONDS,
        )
    except DestinationError:
        pass


def _notify(progress: Any, phase: str, message: str) -> None:
    """進捗コールバックを安全に呼ぶ（見せる仕組みが失敗しても保存は止めない）。"""
    if progress is None:
        return
    try:
        progress(phase, message)
    except Exception:
        pass


def _guess_mime(filename: str) -> str:
    import mimetypes

    return mimetypes.guess_type(filename)[0] or "application/octet-stream"
