#!/usr/bin/env python3
"""アップロード アプリ（汎用版・ローカル起動可）。

ファイルを選ぶと中身を読み取り、「日付＋団体名＋内容名」のファイル名を自動で作り、
確認して保存先へ保存する。名前は OCR/テキスト抽出の結果から自動で作り、利用者が直せる。

公開 API（既定は 127.0.0.1:8080。画面は同じポートで配信する）:
  GET  /                    画面（static/index.html）
  GET  /api/health          稼働と依存の状態
  GET  /api/destinations    保存先の一覧（/api/drives も別名として受け付ける）
  POST /api/analyze         ファイルを受け取り、本文を読み、保存名を提案（保存はしない）
  POST /api/suggest         /api/analyze の別名
  POST /api/save            提案された名前で保存先へ保存（async:true で裏で実行）
  GET  /api/save/status     保存の段階・経過秒・結果
  POST /api/discard         一時ファイルを捨てる（やり直し）

既定では外部連携なし（保存先はローカルディレクトリ・OCR/検索可能 PDF は無効）。
設定は env と config.py の CONFIG 節（README 参照）。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import threading
import time
import uuid
from datetime import datetime
from email.parser import BytesParser
from email.policy import default as email_policy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import config
import naming
import ocr
import storage

MAX_BODY_BYTES = config.MAX_UPLOAD_BYTES + 8 * 1024 * 1024
# JSON エンドポイントは小さなフィールドしか送らないため、上限は小さくする
MAX_JSON_BODY_BYTES = 256 * 1024
ANALYZE_CONCURRENCY = config.ANALYZE_CONCURRENCY

_ANALYZE_SLOTS = threading.BoundedSemaphore(ANALYZE_CONCURRENCY)
# 保存（変換＋保存先送付）の同時実行数
SAVE_CONCURRENCY = config.SAVE_CONCURRENCY
_SAVE_SLOTS = threading.BoundedSemaphore(SAVE_CONCURRENCY)
# 実行中＋待ちの保存ジョブの上限。超過した保存要求は 429 で弾く
SAVE_QUEUE_LIMIT = config.SAVE_QUEUE_LIMIT
# 一時領域（未保存アップロード）の総容量の上限
STAGING_TOTAL_LIMIT_BYTES = config.STAGING_TOTAL_LIMIT_BYTES
_STAGING_LOCK = threading.Lock()

# 保存ジョブ（保存先が混雑すると 1 段階に数十秒かかるため、裏で走らせて画面は
# 段階と経過秒数を polling で見せる。ブラウザを閉じても保存は最後まで進む）
SAVE_JOB_TTL_SECONDS = 3600
_SAVE_JOBS: dict[str, dict[str, Any]] = {}
_SAVE_JOBS_LOCK = threading.Lock()

# --------------------------------------------------------------------------
# 一時ファイルの管理（アップロードされた原本を保存まで保持する）
# --------------------------------------------------------------------------
def _staging_dir(upload_id: str) -> Path:
    return config.STAGING_ROOT / upload_id


def store_upload(upload_id: str, original_name: str, payload: bytes) -> Path:
    """受け取ったファイルを一時保存する。"""
    directory = _staging_dir(upload_id) / "original"
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / Path(original_name).name
    target.write_bytes(payload)
    return target


def save_metadata(upload_id: str, metadata: dict[str, Any]) -> None:
    _staging_dir(upload_id).mkdir(parents=True, exist_ok=True)
    (_staging_dir(upload_id) / "metadata.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def load_metadata(upload_id: str) -> dict[str, Any]:
    path = _staging_dir(upload_id) / "metadata.json"
    if not path.is_file():
        raise LookupError("このファイルの一時保存が見つかりません。もう一度ファイルを選んでください。")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise LookupError("一時保存の情報が壊れています。もう一度ファイルを選んでください。") from exc


def discard_upload(upload_id: str) -> None:
    import shutil

    shutil.rmtree(_staging_dir(upload_id), ignore_errors=True)


# 予約済みの容量（byte）＝「上限の判定は通過したが本体の書き込みが終わっていない」量。
# チェックと予約はロックの下で原子的に行う（並行要求が同じ古い計数で通過するのを防ぐ）。
_STAGING_RESERVED_BYTES = 0


def _staging_files_bytes() -> int:
    """一時領域に実際に書かれている未保存アップロードの総容量（byte）。"""
    root = config.STAGING_ROOT
    if not root.is_dir():
        return 0
    total = 0
    for path in root.iterdir():
        try:
            for entry in path.rglob("*"):
                if entry.is_file():
                    total += entry.stat().st_size
        except OSError:
            continue
    return total


def staging_total_bytes() -> int:
    global _STAGING_RESERVED_BYTES
    with _STAGING_LOCK:
        return _staging_files_bytes() + _STAGING_RESERVED_BYTES


def staging_reserve(payload_bytes: int) -> bool:
    global _STAGING_RESERVED_BYTES
    with _STAGING_LOCK:
        if _staging_files_bytes() + _STAGING_RESERVED_BYTES + payload_bytes >= STAGING_TOTAL_LIMIT_BYTES:
            return False
        _STAGING_RESERVED_BYTES += payload_bytes
        return True


def staging_release(payload_bytes: int) -> None:
    global _STAGING_RESERVED_BYTES
    with _STAGING_LOCK:
        _STAGING_RESERVED_BYTES = max(0, _STAGING_RESERVED_BYTES - payload_bytes)


def clean_old_uploads() -> int:
    """古い一時ファイルを消す（起動時と各要求の前に呼ぶ）。

    保存が進行中の一時ファイルは消さない。進行中ジョブの最長所要は
    SEARCHABLE_PDF_TIMEOUT_SECONDS × 4 なので、2 時間以上古いものは安全に消せる。
    """
    import shutil

    root = config.STAGING_ROOT
    removed = 0
    now = time.time()
    if not root.is_dir():
        return removed
    with _SAVE_JOBS_LOCK, _STAGING_LOCK:
        protected = {job["upload_id"] for job in _SAVE_JOBS.values() if job["state"] == "running"}
        for path in root.iterdir():
            try:
                if path.name in protected:
                    continue
                if now - path.stat().st_mtime > config.UPLOAD_TTL_SECONDS:
                    shutil.rmtree(path, ignore_errors=True)
                    removed += 1
            except OSError:
                continue
    return removed


def audit_event(event: dict[str, Any]) -> None:
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    payload = {"ts": datetime.now().astimezone().isoformat(timespec="seconds"), **event}
    with config.AUDIT_LOG.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(payload, ensure_ascii=False) + "\n")


# --------------------------------------------------------------------------
# 保存ジョブ
# --------------------------------------------------------------------------
def new_save_job(
    upload_id: str,
    destination: dict[str, Any],
    filename: str,
    convert: bool,
    parts: dict[str, str] | None = None,
) -> dict[str, Any]:
    return {
        "job_id": uuid.uuid4().hex,
        "upload_id": upload_id,
        "destination_key": destination["key"],
        "destination_name": destination["name"],
        "filename": filename,
        "convert": convert,
        "parts": parts,  # 保存時の入力部品（復元用）
        "state": "running",
        "phase": "start",
        "message": "保存の準備をしています",
        "status": 200,
        "error": "",
        "result": None,
        "steps": [],
        "started": time.time(),
        "finished": 0.0,
    }


def prune_save_jobs() -> None:
    now = time.time()
    with _SAVE_JOBS_LOCK:
        for job_id, job in list(_SAVE_JOBS.items()):
            if job.get("finished") and now - job["finished"] > SAVE_JOB_TTL_SECONDS:
                _SAVE_JOBS.pop(job_id, None)


def begin_save(
    upload_id: str,
    destination: dict[str, Any],
    filename: str,
    convert: bool,
    source: Path,
    parts: dict[str, str] | None = None,
) -> tuple[str, dict[str, Any] | None]:
    """保存の開始を確定する。

    戻り値は `("ok", job)` / `("running", 既存の進行中ジョブ)` / `("missing", None)`
    / `("busy", None)`。進行中チェック・ソースの存在確認・キュー上限・ジョブの作成・
    レジストリへの登録を**同一のロック区間**で行う。
    """
    with _SAVE_JOBS_LOCK:
        for existing in _SAVE_JOBS.values():
            if existing["upload_id"] == upload_id and existing["state"] == "running":
                return "running", existing
        if not source.is_file():
            return "missing", None
        queued = sum(1 for existing in _SAVE_JOBS.values() if existing["state"] == "running")
        if queued >= SAVE_QUEUE_LIMIT:
            return "busy", None
        job = new_save_job(upload_id, destination, filename, convert, parts)
        _SAVE_JOBS[job["job_id"]] = job
        return "ok", job


def start_save_job(job: dict[str, Any], destination: dict[str, Any], source: Path) -> dict[str, Any]:
    """保存を裏のスレッドで始める（応答はすぐ返す）。"""
    def _worker() -> None:
        with _SAVE_SLOTS:
            run_save_job(job, destination, source)

    threading.Thread(target=_worker, daemon=True).start()
    return job


def find_save_job(job_id: str = "", upload_id: str = "") -> dict[str, Any] | None:
    with _SAVE_JOBS_LOCK:
        jobs = list(_SAVE_JOBS.values())
    if job_id:
        for job in jobs:
            if job["job_id"] == job_id:
                return job
    if upload_id:
        matched = [job for job in jobs if job["upload_id"] == upload_id]
        if matched:
            running = [job for job in matched if job["state"] == "running"]
            pool = running or matched
            return max(pool, key=lambda job: job["started"])
    return None


def save_job_view(job: dict[str, Any]) -> dict[str, Any]:
    """画面へ返す形（結果・段階・経過秒数）。進行中でも ok:true。"""
    return {
        "ok": True,
        "state": job["state"],
        "done": job["state"] == "done",
        "failed": job["state"] == "error",
        "job_id": job["job_id"],
        "phase": job["phase"],
        "message": job["message"],
        "filename": job["filename"],
        "parts": job.get("parts"),
        "destination_key": job["destination_key"],
        "destination_name": job["destination_name"],
        "elapsed": round((job["finished"] or time.time()) - job["started"], 1),
        "steps": job["steps"],
        "error": job["error"],
        "result": job["result"],
    }


def _make_searchable_step(
    upload_id: str,
    source: Path,
    note: Any,
    record: Any,
) -> tuple[Path, dict[str, Any]]:
    """検索できる PDF を作る（外部コマンドが設定されているときのみ）。

    失敗（一時的障害）なら同一経路を再試行。決定的拒否（SearchableRefused）は
    再試行せず、PDF は元のファイルのまま保存する（保存そのものは止めない）。
    """
    destination = _staging_dir(upload_id) / "converted" / "searchable.pdf"
    note("searchable", "検索できるPDFを作成しています（文字を読み取っています）")
    mark = time.time()
    try:
        ocr.make_searchable_pdf(source, destination)
        record("searchable_pdf", time.time() - mark)
        return destination, {"status": "created", "message": "検索できるPDFにして保存しました"}
    except ocr.SearchableRefused as exc:
        record("searchable_pdf_refused", time.time() - mark)
        if source.suffix.lower() in config.IMAGE_EXTENSIONS:
            raise
        return source, {
            "status": "kept_original",
            "message": "このPDFは変換で失れる要素があるため、元のファイルをそのまま保存しました",
            "first_error": str(exc)[:200],
            "rebuilt_error": "",
        }
    except Exception as exc:
        record("searchable_pdf_failed", time.time() - mark)
        first_error = str(exc)[:200]

    note("searchable", "PDFを作り直して、検索できる形にしています（少し時間がかかります）")
    mark = time.time()
    try:
        ocr.make_searchable_pdf(source, destination, force=True)
        record("searchable_pdf_rebuilt", time.time() - mark)
        return destination, {"status": "created_rebuilt", "message": "PDFを作り直して検索できる形にしました", "first_error": first_error}
    except Exception as exc:
        record("searchable_pdf_rebuilt_failed", time.time() - mark)
        if source.suffix.lower() in config.IMAGE_EXTENSIONS:
            raise
        return source, {
            "status": "kept_original",
            "message": "検索できるPDFにできませんでしたが、元のファイルをそのまま保存しました",
            "first_error": first_error,
            "rebuilt_error": str(exc)[:200],
        }


def run_save_job(job: dict[str, Any], destination: dict[str, Any], source: Path) -> dict[str, Any]:
    """保存の本体（同期経路・非同期経路のどちらからも呼ぶ）。"""
    started = time.time()
    upload_id = job["upload_id"]
    filename = job["filename"]

    def note(phase: str, message: str) -> None:
        job["phase"] = phase
        job["message"] = message

    def record(name: str, seconds: float) -> None:
        job["steps"].append({"name": name, "seconds": round(seconds, 2)})

    try:
        saved_path = source
        searchable_status = {"status": "not_needed", "message": ""}
        if job["convert"]:
            saved_path, searchable_status = _make_searchable_step(upload_id, source, note, record)

        mark = time.time()
        result = storage.save_file(destination, saved_path, filename, progress=note)
        record("destination", time.time() - mark)

        unverified = bool(result.get("unverified"))
        job["result"] = {
            "ok": True,
            "filename": result["filename"],
            "destination_key": result.get("destination_key") or destination["key"],
            "destination_name": result.get("destination_name") or destination["name"],
            "file_id": result.get("file_id", ""),
            "web_view_link": result.get("web_view_link", ""),
            "mime_type": result.get("mime_type", ""),
            "size": result.get("size", 0),
            "metadata_error": result.get("metadata_error", ""),
            "unverified": unverified,
            "verification_warning": result.get("verification_warning", ""),
            "parts": job.get("parts"),
            "searchable_pdf": searchable_status,
            "elapsed": round(time.time() - started, 1),
            "steps": list(job["steps"]),
        }
        # done を公開する**前**に一時ファイルを片付ける（検証できた場合のみ）
        if not unverified:
            discard_upload(upload_id)
        job["state"] = "done"
        job["phase"] = "done"
        job["message"] = (
            "保存未確認（検証できなかったため一時ファイルを残しています。保存先を確認してください）"
            if unverified
            else "保存しました"
        )
        job["finished"] = time.time()
        # 監査ログの失敗は保存の成否を変えない
        try:
            audit_event(
                {
                    "event": "save_success",
                    "upload_id": upload_id,
                    "filename": result["filename"],
                    "destination_key": destination["key"],
                    "size": result.get("size"),
                    "seconds": round(job["finished"] - started, 1),
                    "steps": job["steps"],
                }
            )
        except OSError:
            pass
        return job

    except Exception as exc:
        job["state"] = "error"
        job["error"] = str(exc)[:300]
        job["status"] = error_status(exc)
        job["phase"] = "error"
        job["message"] = job["error"]
        job["finished"] = time.time()
        try:
            audit_event(
                {
                    "event": "save_failed",
                    "upload_id": upload_id,
                    "filename": filename,
                    "destination_key": destination["key"],
                    "error": job["error"],
                    "seconds": round(job["finished"] - started, 1),
                }
            )
        except OSError:
            pass
        # 失敗しても一時ファイルは消さない（名前を直してやり直せるように）
        return job


def error_status(exc: Exception) -> int:
    if isinstance(exc, ValueError):
        return 400
    if isinstance(exc, LookupError):
        return 404
    if isinstance(exc, storage.DestinationError):
        return 409
    return 500


def build_suggestion(original_name: str, source: Path) -> dict[str, Any]:
    text, status = ocr.extract_text(source, original_name)
    suggestion = naming.build_suggestion(original_name, text, config.IMAGE_EXTENSIONS)
    source_ext = Path(original_name).suffix.lower()
    convert = source_ext == ".pdf" or source_ext in config.IMAGE_EXTENSIONS
    excerpt = re.sub(r"\n{2,}", "\n", text).strip()[:600]
    return {
        **suggestion,
        "suggested_name": suggestion["filename"],
        "text_excerpt": excerpt,
        "extraction_status": status,
        "quality": "ocr" if "OCR" in status else ("text" if text.strip() else "filename"),
        "will_convert_to_pdf": convert and bool(config.SEARCHABLE_PDF_CMD),
    }


class UploadHandler(BaseHTTPRequestHandler):
    server_version = "UploadApp/1.0"
    protocol_version = "HTTP/1.1"

    # ---- ユーティリティ -------------------------------------------------
    def log_message(self, fmt: str, *args: Any) -> None:
        print(f"{self.address_string()} {fmt % args}", flush=True)

    def json_response(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def error_response(self, status: int, message: str) -> None:
        self.json_response(status, {"ok": False, "error": message})

    def read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            raise ValueError("内容が空です。")
        if length > MAX_JSON_BODY_BYTES:
            raise ValueError("送信された内容が大きすぎます。")
        raw = self.rfile.read(length)
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("内容を読み取れませんでした。") from exc
        if not isinstance(payload, dict):
            raise ValueError("内容の形式が正しくありません。")
        return payload

    def read_multipart(self) -> tuple[dict[str, str], tuple[str, bytes] | None]:
        """multipart/form-data を読む（cgi は使わない）。"""
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            raise ValueError("ファイルが送信されていません。")
        if length > MAX_BODY_BYTES:
            raise ValueError("ファイルが大きすぎます。")
        content_type = self.headers.get("Content-Type") or ""
        if "multipart/form-data" not in content_type:
            raise ValueError("送信の形式が正しくありません。")
        body = self.rfile.read(length)
        message = BytesParser(policy=email_policy).parsebytes(
            b"Content-Type: " + content_type.encode("utf-8") + b"\r\nMIME-Version: 1.0\r\n\r\n" + body
        )
        if not message.is_multipart():
            raise ValueError("送信の形式が正しくありません。")
        fields: dict[str, str] = {}
        upload: tuple[str, bytes] | None = None
        for part in message.iter_parts():
            name = part.get_param("name", header="content-disposition")
            if not name:
                continue
            payload = part.get_payload(decode=True) or b""
            filename = part.get_filename()
            if filename:
                upload = (naming.safe_text(filename) or "upload.bin", payload)
            else:
                fields[name] = payload.decode(part.get_content_charset() or "utf-8", errors="replace")
        return fields, upload

    # ---- 静的ファイル ---------------------------------------------------
    def serve_static(self, path: str) -> None:
        """static/ 内のファイル only（path  traversal を防ぐ）。"""
        if path in ("/", "/index.html"):
            target = config.STATIC_DIR / "index.html"
        else:
            rel = Path(path.lstrip("/"))
            target = (config.STATIC_DIR / rel).resolve()
            try:
                target.relative_to(config.STATIC_DIR.resolve())
            except ValueError:
                return self.error_response(404, "見つかりません。")
        if not target.is_file():
            return self.error_response(404, "見つかりません。")
        import mimetypes

        mime = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        data = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", f"{mime}; charset=utf-8" if mime.startswith("text") or mime in ("application/javascript",) else mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    # ---- ルーティング ---------------------------------------------------
    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        normalized = path.rstrip("/") or "/"
        try:
            if normalized in {"/api/health", "/api/healthz"}:
                return self.handle_health()
            if normalized in {"/api/destinations", "/api/drives"}:
                return self.json_response(200, {"ok": True, "destinations": config.destinations()})
            if normalized == "/api/save/status":
                return self.handle_save_status()
        except Exception as exc:
            print(f"[upload] internal error: {type(exc).__name__}", file=sys.stderr)
            return self.error_response(500, "処理に失敗しました。時間をおいて再試行してください。")
        if normalized.startswith("/api/"):
            return self.error_response(404, "見つかりません。")
        return self.serve_static(normalized)

    def do_POST(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0].rstrip("/") or "/"
        try:
            if path in {"/api/analyze", "/api/suggest"}:
                return self.handle_analyze()
            if path == "/api/save":
                return self.handle_save()
            if path == "/api/discard":
                return self.handle_discard()
        except ValueError as exc:
            return self.error_response(400, str(exc))
        except LookupError as exc:
            return self.error_response(404, str(exc))
        except storage.DestinationError as exc:
            return self.error_response(409, str(exc))
        except Exception as exc:
            print(f"[upload] internal error: {type(exc).__name__}", file=sys.stderr)
            return self.error_response(500, "処理に失敗しました。時間をおいて再試行してください。")
        self.error_response(404, "見つかりません。")

    # ---- 各エンドポイント -----------------------------------------------
    def handle_health(self) -> None:
        staging = config.STAGING_ROOT
        self.json_response(
            200,
            {
                "ok": True,
                "service": "upload",
                "version": _revision(),
                "ready": config.ready_to_save(),
                "dependencies": config.dependency_status(),
                "destination_count": len(config.destinations()),
                "staging_pending": len(list(staging.iterdir())) if staging.is_dir() else 0,
                "concurrency": ANALYZE_CONCURRENCY,
                "save_concurrency": SAVE_CONCURRENCY,
                "revision": _revision(),
            },
        )

    def handle_analyze(self) -> None:
        clean_old_uploads()
        incoming = int(self.headers.get("Content-Length") or 0)
        if staging_total_bytes() + incoming >= STAGING_TOTAL_LIMIT_BYTES:
            raise ValueError("一時領域がいっぱいなので新しいファイルを受け取れません。アップロードしたファイルを保存するか捨ててください。")
        # 本体を読む**前**に枠を取る（受信メモリを上限で制約する）
        if not _ANALYZE_SLOTS.acquire(timeout=30):
            raise ValueError("いま混み合っています。少し待ってからもう一度お試しください。")
        reservation_held = False
        reservation_released = False
        try:
            if incoming:
                if not staging_reserve(incoming):
                    raise ValueError("一時領域がいっぱいなので新しいファイルを受け取れません。アップロードしたファイルを保存するか捨ててください。")
                reservation_held = True
            try:
                fields, upload = self.read_multipart()
                if not upload:
                    raise ValueError("ファイルを選んでください。")
                original_name, payload = upload
                if not payload:
                    raise ValueError("ファイルの中身が空です。")
                if len(payload) > config.MAX_UPLOAD_BYTES:
                    raise ValueError("ファイルが大きすぎます。")

                destination_key = naming.safe_text(fields.get("destination_key", ""))
                destination = config.destination_by_key(destination_key) if destination_key else None

                upload_id = uuid.uuid4().hex
                try:
                    source = store_upload(upload_id, original_name, payload)
                    staging_release(incoming)
                    reservation_released = True
                    suggestion = build_suggestion(original_name, source)
                except Exception:
                    discard_upload(upload_id)
                    raise
            finally:
                if reservation_held and not reservation_released:
                    staging_release(incoming)
        finally:
            _ANALYZE_SLOTS.release()

        metadata = {
            "upload_id": upload_id,
            "original_name": original_name,
            "source": str(source),
            "size": len(payload),
            "destination_key": destination["key"] if destination else "",
            "destination_name": destination["name"] if destination else "",
            "will_convert_to_pdf": suggestion["will_convert_to_pdf"],
            "created_at": time.time(),
        }
        save_metadata(upload_id, metadata)
        audit_event(
            {
                "event": "analyze",
                "upload_id": upload_id,
                "original_name": original_name,
                "size": len(payload),
                "suggested_name": suggestion["suggested_name"],
                "extraction_status": suggestion["extraction_status"],
            }
        )
        self.json_response(
            200,
            {
                "ok": True,
                "upload_id": upload_id,
                "original_name": original_name,
                "size": len(payload),
                "destination_key": metadata["destination_key"],
                "destination_name": metadata["destination_name"],
                "will_convert_to_pdf": suggestion["will_convert_to_pdf"],
                "text_excerpt": suggestion["text_excerpt"],
                "date_candidates": suggestion["date_candidates"],
                "parts": {
                    "date": {"value": suggestion["date"], "reason": suggestion["date_reason"]},
                    "group": {"value": suggestion["group"], "reason": suggestion["group_reason"]},
                    "content": {"value": suggestion["content"], "reason": suggestion["content_reason"]},
                },
                "group_options": naming.group_options(),
                "extension": suggestion["extension"],
                "suggested_name": suggestion["suggested_name"],
                "suggested_filename": suggestion["suggested_name"],
                "extraction_status": suggestion["extraction_status"],
                "quality": suggestion["quality"],
                "searchable_pdf": suggestion["will_convert_to_pdf"],
            },
        )

    def handle_save(self) -> None:
        clean_old_uploads()
        prune_save_jobs()
        payload = self.read_json()
        upload_id = naming.safe_text(str(payload.get("upload_id") or ""))
        if not re.fullmatch(r"[0-9a-f]{32}", upload_id):
            raise ValueError("保存するファイルの指定が正しくありません。もう一度ファイルを選んでください。")
        destination = config.destination_by_key(naming.safe_text(str(payload.get("destination_key") or "")))
        metadata = load_metadata(upload_id)

        source = Path(metadata["source"])
        if not source.is_file():
            raise LookupError("一時ファイルが見つかりません。もう一度ファイルを選んでください。")

        convert = bool(metadata.get("will_convert_to_pdf"))
        fallback_ext = ".pdf" if convert else source.suffix
        parts = payload.get("parts")
        if isinstance(parts, dict):
            # 組み立てはサーバー側の 1 か所（naming.compose_filename）＝UI とサーバーで
            # 規則が食い違わない。日付が空なら「今日」の補填もここで一度だけ確定する。
            parts_out = naming.resolve_name_parts(
                str(parts.get("date") or ""),
                str(parts.get("group") or ""),
                str(parts.get("content") or ""),
            )
            filename = naming.compose_filename(
                parts_out["date"], parts_out["group"], parts_out["content"],
                fallback_ext,
            )
        else:
            filename = naming.normalize_user_filename(str(payload.get("filename") or ""), fallback_ext)
            parts_out = None
        if convert and Path(filename).suffix.lower() != ".pdf":
            filename = f"{Path(filename).stem}.pdf"
        naming.validate_filename(filename)

        status, job = begin_save(upload_id, destination, filename, convert, source, parts_out)
        if status == "missing":
            raise LookupError("一時ファイルが見つかりません。もう一度ファイルを選んでください。")
        if status == "running":
            return self.error_response(
                409, "このファイルの保存が進行中のため、今は保存できません。完了をお待ちください。"
            )
        if status == "busy":
            return self.error_response(
                429, "保存の作業が混み合っています。数分待ってからもう一度お試しください。"
            )
        if payload.get("async"):
            started = start_save_job(job, destination, source)
            return self.json_response(
                202,
                {
                    "ok": True,
                    "async": True,
                    "job_id": started["job_id"],
                    "filename": started["filename"],
                    "state": started["state"],
                    "phase": started["phase"],
                    "message": started["message"],
                    "elapsed": 0.0,
                },
            )

        with _SAVE_SLOTS:
            run_save_job(job, destination, source)
        if job["state"] != "done":
            return self.error_response(job["status"], job["error"])
        return self.json_response(200, job["result"])

    def handle_save_status(self) -> None:
        query = parse_qs(self.path.split("?", 1)[1] if "?" in self.path else "")
        job = find_save_job(
            job_id=naming.safe_text((query.get("job_id") or [""])[0]),
            upload_id=naming.safe_text((query.get("upload_id") or [""])[0]),
        )
        if job is None:
            return self.error_response(404, "その保存は見つかりません。画面を開き直してください。")
        self.json_response(200, save_job_view(job))

    def handle_discard(self) -> None:
        payload = self.read_json()
        upload_id = naming.safe_text(str(payload.get("upload_id") or ""))
        if re.fullmatch(r"[0-9a-f]{32}", upload_id):
            # 進行中の確認から実際の削除までを同一のロック区間で行う
            with _SAVE_JOBS_LOCK:
                running = [
                    job for job in _SAVE_JOBS.values()
                    if job["upload_id"] == upload_id and job["state"] == "running"
                ]
                if running:
                    return self.error_response(
                        409, "このファイルの保存が進行中のため、今は削除できません。保存の完了をお待ちください。"
                    )
                discard_upload(upload_id)
        self.json_response(200, {"ok": True})


def _revision() -> str:
    digest = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    return digest[:12]


def create_server(host: str, port: int) -> ThreadingHTTPServer:
    """テストや systemd から使えるサーバー生成（port=0 で空きポート選択）。"""
    config.STAGING_ROOT.mkdir(parents=True, exist_ok=True)
    clean_old_uploads()
    return ThreadingHTTPServer((host, port), UploadHandler)


def main() -> int:
    parser = argparse.ArgumentParser(description="アップロード アプリ（汎用版）")
    parser.add_argument("--host", default=config.HOST)
    parser.add_argument("--port", type=int, default=config.PORT)
    args = parser.parse_args()

    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    removed = clean_old_uploads()
    print(f"upload app: started on {args.host}:{args.port} (staging cleanup: {removed})", flush=True)
    server = create_server(args.host, args.port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
