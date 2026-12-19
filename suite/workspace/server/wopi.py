"""WOPI ホスト（Collabora CODE と連携する側）。

- ルート: /wopi/files/<file_id>（CheckFileInfo・Lock 系）と /wopi/files/<file_id>/contents（Get/Put）。
- **loopback 専用**: nginx 経由（X-Workspace-Public: 1）は 403（system API と同じ方式）。
- access_token: 利用者×文書×期限（8 時間）を HMAC 署名した URL-safe 文字列。
  鍵は Data/ 外の秘密ファイル（既定 <data_root> の親/secrets/wopi-hmac.key・
  env WORKSPACE_WOPI_KEY_FILE で変更可・初回起動時に無ければ生成・mode 600・git に入れない）。
- ロックは DB（wopi_locks・期限 30 分）。不一致は 409 + X-WOPI-Lock に現在値。
- PutFile の版衝突: X-COOL-WOPI-Timestamp が現在の LastModifiedTime と違えば
  409 + {"COOLStatusCode": 1010}。成功時は新しい版（経路 editor・保存者 token の利用者）。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
import uuid
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler
from typing import Any
from urllib.parse import parse_qs

from . import db, office
from .http_util import ApiError, json_response, now_iso

ACCESS_TOKEN_TTL_SECONDS = 8 * 3600  # 8 時間
LOCK_TTL_MINUTES = 30


# --- access_token（HMAC 署名） ------------------------------------------------

def key_file_path() -> str:
    """秘密鍵のパス（Data/ の外・env で変更可）。"""
    env = os.environ.get("WORKSPACE_WOPI_KEY_FILE")
    if env:
        return env
    return str((db.DATA_ROOT.parent / "secrets" / "wopi-hmac.key").resolve())


def get_key() -> bytes:
    """鍵を読む。無ければ生成する（mode 600・原子的）。作れなければ 503（WOPI のみ停止）。"""
    path = key_file_path()
    try:
        with open(path, "rb") as handle:
            key = handle.read()
        if key:
            return key
    except FileNotFoundError:
        pass
    except OSError as exc:
        raise ApiError("WOPI 鍵を読めません。", 503) from exc
    try:
        directory = os.path.dirname(path)
        os.makedirs(directory, exist_ok=True)
        os.chmod(directory, 0o700)
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        try:
            key = os.urandom(32)
            os.write(fd, key)
            os.fsync(fd)
        finally:
            os.close(fd)
        os.chmod(path, 0o600)
        return key
    except FileExistsError:
        try:
            with open(path, "rb") as handle:
                key = handle.read()
            if key:
                return key
        except OSError as exc:
            raise ApiError("WOPI 鍵を読めません。", 503) from exc
    except OSError as exc:
        # 書込み先が無い場合（sandbox 外など）は WOPI のみ停止（サーバは動き続ける）
        raise ApiError("WOPI 鍵を作れません（編集機能は停止中）。", 503) from exc
    raise ApiError("WOPI 鍵が不正です。", 503)


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64url_decode(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


def make_token(user: str, file_id: str, ttl_seconds: int = ACCESS_TOKEN_TTL_SECONDS) -> tuple[str, int]:
    """利用者×文書×期限の署名付きトークン（URL-safe 文字列）。"""
    key = get_key()
    payload = {"u": user, "f": file_id, "exp": int(time.time()) + ttl_seconds}
    body = _b64url(json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))
    signature = _b64url(hmac.new(key, body.encode("ascii"), hashlib.sha256).digest())
    return f"{body}.{signature}", ttl_seconds


def verify_token(token: str, file_id: str) -> str:
    """検証して利用者名を返す。改ざん・期限切れ・別文書向けは ApiError(401)。"""
    key = get_key()
    if not isinstance(token, str) or not token or "." not in token:
        raise ApiError("access_token が不正です。", 401)
    body, _, signature = token.partition(".")
    expected = _b64url(hmac.new(key, body.encode("ascii"), hashlib.sha256).digest())
    if not hmac.compare_digest(signature, expected):
        raise ApiError("access_token が不正です。", 401)
    try:
        payload = json.loads(_b64url_decode(body).decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise ApiError("access_token が不正です。", 401) from exc
    if not isinstance(payload, dict):
        raise ApiError("access_token が不正です。", 401)
    if payload.get("f") != file_id:
        raise ApiError("access_token がこの文書向けではありません。", 401)
    exp = payload.get("exp")
    if not isinstance(exp, int) or exp < int(time.time()):
        raise ApiError("access_token の期限切れです。", 401)
    return str(payload.get("u") or "user")


# --- 入口検査・共通値 ---------------------------------------------------------

def _lock_expired(row: dict[str, Any]) -> bool:
    return str(row["expires_at"]) <= now_iso()


def current_last_modified(file_row: dict[str, Any], conn: db.sqlite3.Connection) -> str:
    """現在の版の作成時刻（LastModifiedTime・ISO8601）。"""
    row = conn.execute(
        "SELECT created_at FROM file_versions WHERE file_id = ? AND version = ? AND archived = 0",
        (file_row["id"], int(file_row["current_version"] or 0)),
    ).fetchone()
    return str(row["created_at"]) if row else str(file_row["updated_at"])


def _send_simple(handler: BaseHTTPRequestHandler, status: int, body: bytes,
                 extra_headers: dict[str, str] | None = None) -> None:
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    for name, value in (extra_headers or {}).items():
        handler.send_header(name, value)
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    try:
        handler.wfile.write(body)
    except (BrokenPipeError, ConnectionResetError):
        return


def _send_lock_conflict(handler: BaseHTTPRequestHandler, current_lock: str) -> None:
    """ロック不一致の 409（X-WOPI-Lock に現在値）。"""
    body = json.dumps({"ok": False, "error": "ロックが一致しません。"}, ensure_ascii=False).encode("utf-8")
    _send_simple(handler, 409, body, {"X-WOPI-Lock": current_lock})


# --- 入口（dispatch） ---------------------------------------------------------

def handle_wopi_request(handler: BaseHTTPRequestHandler, file_id: str, subpath: str) -> None:
    """/wopi/files/<file_id>[/<subpath>] の入口。公開経路 403 → token 検証 → 操作へ。

    subpath: ""（CheckFileInfo・Lock 系 POST）または "contents"（Get/Put）。
    """
    if (handler.headers.get("X-Workspace-Public") or "") == "1":
        json_response(handler, 403,
                      {"ok": False, "error": "WOPI は loopback 専用です（公開経路からは呼びません）。"})
        return
    query = parse_qs(handler.path.split("?", 1)[1] if "?" in handler.path else "")
    tokens = query.get("access_token", [""])
    user = verify_token(tokens[0] if tokens else "", file_id)
    with db.connect() as conn:
        file_row = office.require_file(conn, file_id)
    if file_row["archived"]:
        raise ApiError("アーカイブ済みのファイルです。", 404)
    ctx = {"user": user, "file": file_row}
    method = handler.command
    if subpath == "contents":
        if method == "GET":
            _get_file(handler, ctx)
        elif method == "POST":
            _put_file(handler, ctx)
        else:
            json_response(handler, 405, {"ok": False, "error": "この操作はできません。"})
        return
    if subpath:
        raise ApiError("見つかりません。", 404)
    if method == "GET":
        _check_file_info(handler, ctx)
    elif method == "POST":
        _lock_operations(handler, ctx)
    else:
        json_response(handler, 405, {"ok": False, "error": "この操作はできません。"})


def _check_file_info(handler: BaseHTTPRequestHandler, ctx: dict[str, Any]) -> None:
    file_row = ctx["file"]
    user = ctx["user"]
    with db.connect() as conn:
        size_row = conn.execute(
            "SELECT size FROM file_versions WHERE file_id = ? AND version = ? AND archived = 0",
            (file_row["id"], int(file_row["current_version"] or 0)),
        ).fetchone()
        last_modified = current_last_modified(file_row, conn)
    size = int(size_row["size"]) if size_row else 0
    info = {
        "BaseFileName": f"{file_row['name']}{office.KIND_EXTENSIONS[file_row['kind']]}",
        "OwnerId": file_row["created_by"] or user,
        "Size": size,
        "Version": str(int(file_row["current_version"] or 0)),
        "UserId": user,
        "UserFriendlyName": user,
        "UserCanWrite": True,
        "SupportsLocks": True,
        "SupportsUpdate": True,
        "UserCanNotWriteRelative": True,
        "LastModifiedTime": last_modified,
        "PostMessageOrigin": office.WORKSPACE_PUBLIC_ORIGIN,
    }
    json_response(handler, 200, info)


def _get_file(handler: BaseHTTPRequestHandler, ctx: dict[str, Any]) -> None:
    file_row = ctx["file"]
    with db.connect() as conn:
        vrow = conn.execute(
            "SELECT * FROM file_versions WHERE file_id = ? AND version = ? AND archived = 0",
            (file_row["id"], int(file_row["current_version"] or 0)),
        ).fetchone()
    if vrow is None:
        raise ApiError("実体が見つかりません。", 404)
    path = db.DATA_ROOT / vrow["storage_path"]
    if not db.contained_in(path, db.DATA_ROOT) or not path.exists():
        raise ApiError("実体が見つかりません。", 404)
    data = path.read_bytes()
    handler.send_response(200)
    handler.send_header("Content-Type", office.KIND_MIME[file_row["kind"]])
    handler.send_header("Content-Length", str(len(data)))
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.end_headers()
    try:
        handler.wfile.write(data)
    except (BrokenPipeError, ConnectionResetError):
        return


def _put_file(handler: BaseHTTPRequestHandler, ctx: dict[str, Any]) -> None:
    file_row = ctx["file"]
    user = ctx["user"]
    length = int(handler.headers.get("Content-Length", "0") or "0")
    if length <= 0:
        raise ApiError("本文が空です。", 400)
    if length > office.MAX_OFFICE_BYTES:
        raise ApiError("ファイルは 100MB 以下にしてください。", 400)
    data = handler.rfile.read(length)
    if len(data) != length:
        raise ApiError("本文を最後まで受信できませんでした。", 400)
    reason = office.office_magic_ok(data)
    if reason:
        raise ApiError(reason, 400)
    with db.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        lock = office.active_lock(conn, file_row["id"])
        header_lock = handler.headers.get("X-WOPI-Lock") or ""
        if lock is not None and header_lock != lock["lock_value"]:
            _send_lock_conflict(handler, lock["lock_value"])
            return
        current_ts = current_last_modified(file_row, conn)
        client_ts = handler.headers.get("X-COOL-WOPI-Timestamp") or ""
        if client_ts and client_ts != current_ts:
            # 文書が storage で変更された: 409 + COOLStatusCode 1010
            json_response(handler, 409, {"ok": False, "COOLStatusCode": 1010,
                                         "error": "文書が他の場所で変更されました。"})
            return
        payload = office.save_new_version(conn, file_row, data, user, "editor", now_iso(),
                                          allow_locked=True)
        new_version = int(payload["current_version"])
        new_ts = str(payload["updated_at"])
    body = json.dumps({"ok": True, "version": new_version}, ensure_ascii=False).encode("utf-8")
    _send_simple(handler, 200, body, {
        "LastModifiedTime": new_ts,
        "X-COOL-WOPI-Timestamp": new_ts,
    })


def _lock_operations(handler: BaseHTTPRequestHandler, ctx: dict[str, Any]) -> None:
    file_row = ctx["file"]
    user = ctx["user"]
    override = (handler.headers.get("X-WOPI-Override") or "").strip().upper()
    header_lock = handler.headers.get("X-WOPI-Lock") or ""
    with db.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM wopi_locks WHERE file_id = ?", (file_row["id"],)).fetchone()
        lock = dict(row) if row is not None else None
        if lock is not None and _lock_expired(lock):
            conn.execute("DELETE FROM wopi_locks WHERE file_id = ?", (file_row["id"],))
            lock = None
        if override == "LOCK":
            if lock is not None:
                _send_lock_conflict(handler, lock["lock_value"])
                return
            value = header_lock or uuid.uuid4().hex
            expires = (datetime.now().astimezone()
                       + timedelta(minutes=LOCK_TTL_MINUTES)).isoformat(timespec="microseconds")
            conn.execute(
                "INSERT INTO wopi_locks (file_id, lock_value, locked_by, created_at, expires_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (file_row["id"], value, user, now_iso(), expires),
            )
            body = json.dumps({"ok": True, "lock": value}, ensure_ascii=False).encode("utf-8")
            _send_simple(handler, 200, body, {"X-WOPI-Lock": value})
            return
        if override == "REFRESH_LOCK":
            if lock is None:
                json_response(handler, 404, {"ok": False, "error": "ロックされていません。"})
                return
            if header_lock != lock["lock_value"]:
                _send_lock_conflict(handler, lock["lock_value"])
                return
            expires = (datetime.now().astimezone()
                       + timedelta(minutes=LOCK_TTL_MINUTES)).isoformat(timespec="microseconds")
            conn.execute("UPDATE wopi_locks SET expires_at = ? WHERE file_id = ?", (expires, file_row["id"]))
            body = json.dumps({"ok": True, "lock": lock["lock_value"], "expires_at": expires},
                              ensure_ascii=False).encode("utf-8")
            _send_simple(handler, 200, body)
            return
        if override == "UNLOCK":
            if lock is None:
                json_response(handler, 404, {"ok": False, "error": "ロックされていません。"})
                return
            if header_lock != lock["lock_value"]:
                _send_lock_conflict(handler, lock["lock_value"])
                return
            conn.execute("DELETE FROM wopi_locks WHERE file_id = ?", (file_row["id"],))
            # 2026-12-16: ロックが外れたのでゴミ箱状態を同期する
            # （ロック中はアーカイブ・削除の対象外だった文書をここで拾う）。
            from .office import sync_office_archive
            sync_office_archive(conn)
            handler.send_response(204)
            handler.send_header("Content-Length", "0")
            handler.end_headers()
            return
        if override == "GET_LOCK":
            if lock is None:
                json_response(handler, 404, {"ok": False, "error": "ロックされていません。"})
                return
            body = json.dumps({"ok": True, "lock": lock["lock_value"],
                              "locked_by": lock["locked_by"], "expires_at": lock["expires_at"]},
                              ensure_ascii=False).encode("utf-8")
            _send_simple(handler, 200, body, {"X-WOPI-Lock": lock["lock_value"]})
            return
        raise ApiError("X-WOPI-Override が不正です（LOCK/REFRESH_LOCK/UNLOCK/GET_LOCK のみ）。", 400)