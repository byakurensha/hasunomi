"""サーバテストの共通基盤（一時ディレクトリの DB で起動・HTTP リクエストヘルパ）。"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

# リポジトリルートを import パス onto（python3 -m unittest discover -s tests/server から実行する）
REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# 公開版: system 機能は既定無効。既存テストは有効状態を検証するため基盤で有効化する
# （既定無効の検査は tests/server/test_public_guards.py）。
os.environ.setdefault("WORKSPACE_SYSTEMMAP_ENABLED", "1")

from server import db  # noqa: E402
from server.app import WorkspaceHandler  # noqa: E402


def multipart_body(fields: dict[str, str], file_field: str, filename: str, data: bytes) -> tuple[bytes, str]:
    boundary = "----workspacev2testboundary"
    body = b""
    for key, value in fields.items():
        body += (
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{key}\"\r\n\r\n{value}\r\n"
        ).encode("utf-8")
    body += (
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"{file_field}\"; "
        f"filename=\"{filename}\"\r\nContent-Type: application/octet-stream\r\n\r\n"
    ).encode("utf-8")
    body += data + b"\r\n"
    body += f"--{boundary}--\r\n".encode("utf-8")
    return body, f"multipart/form-data; boundary={boundary}"


# 1x1 無害な PNG（テスト用）
TINY_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06"
    b"\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00"
    b"\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)
TINY_PDF = b"%PDF-1.4\n1 0 obj<</Type/Catalog>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n"


class ServerTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="ws-v2-test-")
        root = Path(self.tmp.name)
        self.data_root = root / "data"
        self.data_root.mkdir()
        self.web_root = root / "web"
        self.web_root.mkdir()
        (self.web_root / "index.html").write_text("<html>index</html>", encoding="utf-8")
        (self.web_root / "style.css").write_text("body { margin: 0 }", encoding="utf-8")
        self.db_path = self.data_root / "v2.sqlite3"
        db.configure(self.db_path, self.data_root, self.web_root)
        db.setup_db()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), WorkspaceHandler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.thread.join(timeout=5)
        self.server.server_close()
        self.tmp.cleanup()

    def url(self, path: str) -> str:
        return f"http://127.0.0.1:{self.port}{path}"

    def request(self, method: str, path: str, body: dict | None = None,
                raw_body: bytes | None = None, content_type: str | None = None,
                extra_headers: dict[str, str] | None = None) -> tuple[int, object]:
        data = raw_body
        headers = dict(extra_headers or {})
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        if data is not None:
            headers["Content-Type"] = content_type or "application/json; charset=utf-8"
        req = urllib.request.Request(self.url(path), data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                raw = resp.read()
                status = resp.status
                ctype = resp.headers.get("Content-Type", "")
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            status = exc.code
            ctype = exc.headers.get("Content-Type", "") if exc.headers else ""
        if ctype.startswith("application/json"):
            try:
                return status, json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                pass
        return status, raw

    def get(self, path: str) -> tuple[int, object]:
        return self.request("GET", path)

    def post(self, path: str, body: dict | None = None) -> tuple[int, object]:
        return self.request("POST", path, body=body if body is not None else {})

    # -- よく使う道具 --
    def create_page(self, title: str = "Page", parent_id: str = "workspace", icon: str = "📄") -> str:
        status, res = self.post("/api/pages", {"title": title, "parent_id": parent_id, "icon": icon})
        assert status == 200, (status, res)
        return res["page_id"]

    def save_blocks(self, page_id: str, blocks: list[dict], base_revision: int) -> tuple[int, object]:
        return self.post(f"/api/pages/{page_id}/blocks", {"blocks": blocks, "base_revision": base_revision})

    def page_revision(self, page_id: str) -> int:
        status, res = self.get(f"/api/pages/{page_id}/blocks")
        assert status == 200, (status, res)
        return res["revision"]

    def create_office_file(self, kind: str = "docx", name: str = "文書") -> str:
        """Office ファイルを 1 件作成して id を返す。"""
        status, res = self.post("/api/v2/files/new", {"kind": kind, "name": name})
        assert status == 200, (status, res)
        return res["file"]["id"]

    def bootstrap(self) -> dict:
        status, res = self.get("/api/bootstrap")
        assert status == 200, (status, res)
        return res