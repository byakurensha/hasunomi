"""Office ファイル API・版・WOPI ホスト・トークン・移行のテスト。"""
from __future__ import annotations

import json
import shutil
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from base import ServerTestCase, multipart_body
from server import db, office, wopi

REPO_ROOT = Path(__file__).resolve().parents[2]
BLANK_DOCX = (REPO_ROOT / "server" / "templates" / "blank-docx.docx").read_bytes()
BLANK_XLSX = (REPO_ROOT / "server" / "templates" / "blank-xlsx.xlsx").read_bytes()
BLANK_PPTX = (REPO_ROOT / "server" / "templates" / "blank-pptx.pptx").read_bytes()
OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 60


def raw_request(url: str, method: str = "GET", data: bytes | None = None,
                headers: dict[str, str] | None = None) -> tuple[int, bytes, dict]:
    """ヘッダも見るための生リクエスト（base.request は JSON 専用なので WOPI 検査に使う）。"""
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, resp.read(), dict(resp.headers)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(), dict(exc.headers or {})


class TestOfficeFiles(ServerTestCase):
    """files・版・API（一覧・取得・DL・アップロード・新規作成・保存・復元・名前・アーカイブ）。"""

    def create_file(self, kind: str = "docx", name: str = "文書") -> str:
        status, res = self.post("/api/v2/files/new", {"kind": kind, "name": name})
        self.assertEqual(status, 200, res)
        return res["file"]["id"]

    def test_create_templates_three_kinds(self):
        for kind, blank in (("docx", BLANK_DOCX), ("xlsx", BLANK_XLSX), ("pptx", BLANK_PPTX)):
            file_id = self.create_file(kind, f"ひな形{kind}")
            status, res = self.get(f"/api/v2/files/{file_id}")
            self.assertEqual(status, 200)
            self.assertEqual(res["file"]["kind"], kind)
            self.assertEqual(res["file"]["current_version"], 1)
            # DL した実体がひな形と一致する
            status, body, _ = raw_request(self.url(f"/api/v2/files/{file_id}/download"))
            self.assertEqual(status, 200)
            self.assertEqual(body, blank)

    def test_create_invalid_kind_400(self):
        status, res = self.post("/api/v2/files/new", {"kind": "odt"})
        self.assertEqual(status, 400)

    def test_office_file_block_roundtrip(self):
        """office_file ブロックの保存往復。

        ALLOWED_BLOCK_TYPES に未登録だとブロック保存が 400 になり、/ メニューで作った
        ファイルリンク（office_file ブロック）が永続化されない。実ブラウザ通し試験で検出。
        """
        page_id = self.create_page("Office ブロックの親ページ")
        status, res = self.post("/api/v2/files/new", {"kind": "docx", "name": "文書", "page_id": page_id})
        self.assertEqual(status, 200, res)
        file_id = res["file"]["id"]
        rev = self.page_revision(page_id)
        status, res = self.save_blocks(page_id, [
            {"type": "text", "text": "導入"},
            {"type": "office_file", "text": "文書",
             "data": {"file_id": file_id, "kind": "docx", "name": "文書", "current_version": 1}},
        ], rev)
        self.assertEqual(status, 200, res)
        status, blocks = self.get(f"/api/pages/{page_id}/blocks")
        self.assertEqual(status, 200)
        kinds = [b["type"] for b in blocks["blocks"]]
        self.assertEqual(kinds, ["text", "office_file"])
        self.assertEqual(blocks["blocks"][1]["data"]["file_id"], file_id)

    def test_list_by_page(self):
        # 2026-12-16: 参照のない文書はアーカイブされるため、
        # 一覧に出すには office_file ブロックで参照する。
        page_id = self.create_page("文書の親ページ")
        self.post("/api/v2/files/new", {"kind": "docx", "page_id": page_id, "name": "A"})
        self.post("/api/v2/files/new", {"kind": "xlsx", "page_id": page_id, "name": "B"})
        other = self.create_page("別のページ")
        self.post("/api/v2/files/new", {"kind": "docx", "page_id": other, "name": "C"})
        with db.connect() as conn:
            rows = conn.execute("SELECT id, kind, name FROM files").fetchall()
        by_name = {row["name"]: row for row in rows}
        blocks_main = [
            {"type": "office_file", "text": name,
             "data": {"file_id": by_name[name]["id"], "kind": by_name[name]["kind"],
                      "name": name}}
            for name in ("A", "B")
        ]
        rev = self.page_revision(page_id)
        status, res = self.save_blocks(page_id, blocks_main, rev)
        self.assertEqual(status, 200, res)
        blocks_other = [
            {"type": "office_file", "text": "C",
             "data": {"file_id": by_name["C"]["id"], "kind": by_name["C"]["kind"],
                      "name": "C"}}
        ]
        rev = self.page_revision(other)
        status, res = self.save_blocks(other, blocks_other, rev)
        self.assertEqual(status, 200, res)
        status, res = self.get(f"/api/v2/files?page_id={page_id}")
        self.assertEqual(status, 200)
        names = sorted(f["name"] for f in res["files"])
        self.assertEqual(names, ["A", "B"])
        status, res = self.get("/api/v2/files")
        self.assertEqual(len(res["files"]), 3)

    def test_upload_valid_and_invalid(self):
        # 正常（zip マジックの docx）
        body, ctype = multipart_body({"page_id": "workspace"}, "file", "メモ.docx", BLANK_DOCX)
        status, res = self.request("POST", "/api/v2/files", raw_body=body, content_type=ctype)
        self.assertEqual(status, 200, res)
        self.assertEqual(res["file"]["kind"], "docx")
        self.assertEqual(res["file"]["current_version"], 1)
        # 拡張子不正
        body, ctype = multipart_body({}, "file", "virus.exe", BLANK_DOCX)
        status, res = self.request("POST", "/api/v2/files", raw_body=body, content_type=ctype)
        self.assertEqual(status, 400)
        # マジックバイト不正（zip でも OLE でもない）
        body, ctype = multipart_body({}, "file", "fake.docx", b"not an office file")
        status, res = self.request("POST", "/api/v2/files", raw_body=body, content_type=ctype)
        self.assertEqual(status, 400)
        # OLE（旧形式）は受理種類外なので拒否
        body, ctype = multipart_body({}, "file", "old.docx", OLE_MAGIC)
        status, res = self.request("POST", "/api/v2/files", raw_body=body, content_type=ctype)
        self.assertEqual(status, 400)
        self.assertIn("OLE", res["error"])
        # 存在しないページは 404
        body, ctype = multipart_body({"page_id": "no-such-page"}, "file", "x.docx", BLANK_DOCX)
        status, res = self.request("POST", "/api/v2/files", raw_body=body, content_type=ctype)
        self.assertEqual(status, 404)

    def test_upload_odg_kind_other_and_legacy_guidance(self):
        # 2026-12-16: odg も Office として受理する。
        odg = b"PK\x03\x04" + b"\x00" * 20  # odg は zip ベース
        body, ctype = multipart_body({"page_id": "workspace"}, "file", "図.odg", odg)
        status, res = self.request("POST", "/api/v2/files", raw_body=body, content_type=ctype)
        self.assertEqual(status, 200, res)
        self.assertEqual(res["file"]["kind"], "odg")
        self.assertEqual(office.KIND_WOE_TOKEN["odg"], "draw")
        # kind=other の Workspace 保存は廃止 → Drive 保管の案内で 400。
        body, ctype = multipart_body({"kind": "other"}, "file", "音源.mp3", b"\x00" * 20)
        status, res = self.request("POST", "/api/v2/files", raw_body=body, content_type=ctype)
        self.assertEqual(status, 400)
        self.assertIn("Drive", res["error"])
        # 旧形式（.doc/.xls/.ppt）は再保存の案内を返す。
        body, ctype = multipart_body({}, "file", "旧資料.doc", OLE_MAGIC)
        status, res = self.request("POST", "/api/v2/files", raw_body=body, content_type=ctype)
        self.assertEqual(status, 400)
        self.assertIn("LibreOffice", res["error"])

    def test_upload_import_source_recorded(self):
        body, ctype = multipart_body(
            {"import_source": "drive:/共有/報告書.docx"}, "file", "報告書.docx", BLANK_DOCX)
        status, res = self.request("POST", "/api/v2/files", raw_body=body, content_type=ctype)
        self.assertEqual(status, 200)
        self.assertEqual(res["file"]["import_source"], "drive:/共有/報告書.docx")

    def test_save_version_flow_and_409(self):
        file_id = self.create_file()
        # base_version 必須
        body, ctype = multipart_body({"base_version": ""}, "file", "v2.docx", BLANK_DOCX + b"extra")
        status, res = self.request("POST", f"/api/v2/files/{file_id}/versions",
                                   raw_body=body, content_type=ctype)
        self.assertEqual(status, 400)
        # 正常保存（v1 → v2）
        body, ctype = multipart_body({"base_version": "1"}, "file", "v2.docx", BLANK_DOCX + b"extra")
        status, res = self.request("POST", f"/api/v2/files/{file_id}/versions",
                                   raw_body=body, content_type=ctype)
        self.assertEqual(status, 200, res)
        self.assertEqual(res["file"]["current_version"], 2)
        # base_version 不一致は 409
        body, ctype = multipart_body({"base_version": "1"}, "file", "v3.docx", BLANK_DOCX + b"x2")
        status, res = self.request("POST", f"/api/v2/files/{file_id}/versions",
                                   raw_body=body, content_type=ctype)
        self.assertEqual(status, 409)
        self.assertEqual(res["conflict"], "file_version")
        self.assertEqual(res["server_version"], 2)
        # 版一覧
        status, res = self.get(f"/api/v2/files/{file_id}/versions")
        self.assertEqual(status, 200)
        self.assertEqual([v["version"] for v in res["versions"]], [2, 1])
        self.assertEqual(res["versions"][0]["source"], "agent")  # API 保存の既定経路
        # 版指定 DL
        status, body, headers = raw_request(self.url(f"/api/v2/files/{file_id}/download?version=1"))
        self.assertEqual(status, 200)
        self.assertEqual(body, BLANK_DOCX)
        self.assertIn("attachment", headers.get("Content-Disposition", ""))
        # 版の sha256・size が一致
        import hashlib
        status, res = self.get(f"/api/v2/files/{file_id}/versions")
        v2 = res["versions"][0]
        self.assertEqual(v2["sha256"], hashlib.sha256(BLANK_DOCX + b"extra").hexdigest())
        self.assertEqual(v2["size"], len(BLANK_DOCX) + len(b"extra"))

    def test_restore_creates_new_version(self):
        file_id = self.create_file()
        body, ctype = multipart_body({"base_version": "1"}, "file", "v2.docx", BLANK_DOCX + b"edit")
        status, _ = self.request("POST", f"/api/v2/files/{file_id}/versions",
                                 raw_body=body, content_type=ctype)
        self.assertEqual(status, 200)
        # v1 を復元 → v3 として記録
        status, res = self.post(f"/api/v2/files/{file_id}/versions/1/restore", {"base_version": 2})
        self.assertEqual(status, 200, res)
        self.assertEqual(res["file"]["current_version"], 3)
        status, body, _ = raw_request(self.url(f"/api/v2/files/{file_id}/download?version=3"))
        self.assertEqual(status, 200)
        self.assertEqual(body, BLANK_DOCX)  # 復元内容は v1 と同じ
        # 復元も版として残る（経路は復元元）
        status, res = self.get(f"/api/v2/files/{file_id}/versions")
        self.assertEqual(len(res["versions"]), 3)
        # base_version 不一致は 409
        status, res = self.post(f"/api/v2/files/{file_id}/versions/1/restore", {"base_version": 1})
        self.assertEqual(status, 409)
        # 存在しない版は 404
        status, res = self.post(f"/api/v2/files/{file_id}/versions/99/restore", {"base_version": 3})
        self.assertEqual(status, 404)

    def test_rename_and_archive(self):
        file_id = self.create_file(name="旧名")
        status, res = self.post(f"/api/v2/files/{file_id}/rename", {"name": "新名"})
        self.assertEqual(status, 200)
        self.assertEqual(res["file"]["name"], "新名")
        status, res = self.post(f"/api/v2/files/{file_id}/archive", {})
        self.assertEqual(status, 200)
        self.assertTrue(res["file"]["archived"])
        # 一覧に出ない
        status, res = self.get("/api/v2/files")
        self.assertEqual(res["files"], [])
        # 解除できる（削除しない）
        status, res = self.post(f"/api/v2/files/{file_id}/archive", {"archived": False})
        self.assertEqual(status, 200)
        self.assertFalse(res["file"]["archived"])

    def test_prune_moves_oldest_to_quarantine(self):
        """50 版上限：超えたら最古を _pruned/ へ退避し行を archived に（削除しない）。"""
        file_id = self.create_file()
        with mock.patch.object(office, "MAX_VERSIONS", 3):
            for i in range(2, 6):  # v2..v5 を保存 → 計 5 版 > 上限 3
                data = BLANK_DOCX + f"-v{i}".encode()
                body, ctype = multipart_body({"base_version": str(i - 1)}, "file", f"v{i}.docx", data)
                status, res = self.request("POST", f"/api/v2/files/{file_id}/versions",
                                           raw_body=body, content_type=ctype)
                self.assertEqual(status, 200, res)
        # 一覧は上限 3 版（最新 v3..v5）
        status, res = self.get(f"/api/v2/files/{file_id}/versions")
        self.assertEqual([v["version"] for v in res["versions"]], [5, 4, 3])
        # v1 の行は残る（archived=1）→ 削除していない
        with db.connect() as conn:
            row = conn.execute(
                "SELECT archived FROM file_versions WHERE file_id = ? AND version = 1", (file_id,)
            ).fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row["archived"], 1)
        # 実体は _pruned/ に退避している
        pruned = db.FILES_ROOT / "_pruned" / file_id / "1.docx"
        self.assertTrue(pruned.is_file())
        # 現在の版の実体は据え置き
        current = db.FILES_ROOT / file_id / "5.docx"
        self.assertTrue(current.is_file())

    def test_storage_containment(self):
        """パス封じ込め：不正な file_id は 400。"""
        status, res = self.get("/api/v2/files/..%2F..%2Fetc")
        self.assertIn(status, (400, 404))


class TestOfficePreview(ServerTestCase):
    def setUp(self) -> None:
        super().setUp()
        # 本番の coolwsd（9980）をテストから触らない: 閉じたポートに向けて coolwsd 経路を
        # 失敗させ、soffice 予備経路のみを検証する（coolwsd 経路は TestPreviewViaCoolwsd）。
        patcher = mock.patch.object(office, "COOL_CONVERT_URL",
                                    "http://127.0.0.1:9/office/cool/convert-to/pdf")
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_preview_docx_to_pdf(self):
        if not shutil.which("soffice"):
            self.skipTest("soffice が無い環境ではスキップ")
        file_id = self.create_office_file()
        status, body, headers = raw_request(self.url(f"/api/v2/files/{file_id}/preview"))
        self.assertEqual(status, 200, body[:200])
        self.assertEqual(headers.get("Content-Type"), "application/pdf")
        self.assertTrue(body.startswith(b"%PDF-"))
        # キャッシュが作られる（2 回目は同じ経路で即返回）
        cache = db.FILES_ROOT / file_id / "preview-1.pdf"
        self.assertTrue(cache.is_file())
        status, body2, _ = raw_request(self.url(f"/api/v2/files/{file_id}/preview"))
        self.assertEqual(status, 200)
        self.assertEqual(body, body2)

    def test_preview_unknown_version_404(self):
        file_id = self.create_office_file()
        status, res = self.get(f"/api/v2/files/{file_id}/preview?version=9")
        self.assertEqual(status, 404)

    def test_preview_unsupported_when_soffice_missing(self):
        """soffice が無く coolwsd も使えない時は「プレビュー未対応」(422)。"""
        file_id = self.create_office_file()
        with mock.patch.object(office.shutil, "which", lambda name: None):
            status, res = self.get(f"/api/v2/files/{file_id}/preview")
        self.assertEqual(status, 422)
        self.assertIn("プレビュー未対応", res["error"])


class TestPreviewViaCoolwsd(ServerTestCase):
    """プレビュー主経路（coolwsd /cool/convert-to）のモックテスト。"""

    MOCK_PDF = b"%PDF-1.4 mock-coolwsd-preview"

    def _start_mock(self, status: int = 200, payload: bytes | None = None) -> list:
        """coolwsd を模するローカルサーバ。受けたリクエスト本文を記録して返す。"""
        received: list = []
        payload = self.MOCK_PDF if payload is None else payload

        class ConvertHandler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", 0))
                received.append(self.rfile.read(length))
                self.send_response(status)
                self.send_header("Content-Type",
                                 "application/pdf" if status == 200 else "text/plain")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *args):
                pass

        srv = ThreadingHTTPServer(("127.0.0.1", 0), ConvertHandler)
        threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        patcher = mock.patch.object(
            office, "COOL_CONVERT_URL",
            f"http://127.0.0.1:{srv.server_address[1]}/office/cool/convert-to/pdf")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(srv.shutdown)
        self.addCleanup(srv.server_close)
        return received

    def test_preview_uses_coolwsd_and_caches(self):
        """coolwsd が PDF を返したらそのまま配信・キャッシュ。リクエストは data+filename 付き。"""
        received = self._start_mock()
        file_id = self.create_office_file()  # 既定 docx（実体 1.docx）
        status, body, headers = raw_request(self.url(f"/api/v2/files/{file_id}/preview"))
        self.assertEqual(status, 200, body[:200])
        self.assertEqual(body, self.MOCK_PDF)  # soffice 出力ではなくモック値＝coolwsd 経路
        self.assertEqual(headers.get("Content-Type"), "application/pdf")
        cache = db.FILES_ROOT / file_id / "preview-1.pdf"
        self.assertTrue(cache.is_file())
        self.assertEqual(cache.read_bytes(), self.MOCK_PDF)
        self.assertTrue(received, "coolwsd への POST が届いていない")
        req_body = received[0]
        self.assertIn(b'name="data"', req_body)
        self.assertIn(b'filename="1.docx"', req_body)  # filename 必須（拡張子でフィルタ決定）

    def test_coolwsd_error_falls_back_to_soffice(self):
        """coolwsd が 400 等でも soffice 予備に落ちる（soffice の実出力が返る）。"""
        if not shutil.which("soffice"):
            self.skipTest("soffice が無い環境ではスキップ")
        self._start_mock(status=400, payload=b"")
        file_id = self.create_office_file()
        status, body, headers = raw_request(self.url(f"/api/v2/files/{file_id}/preview"))
        self.assertEqual(status, 200, body[:200])
        self.assertTrue(body.startswith(b"%PDF-"))
        self.assertNotEqual(body, self.MOCK_PDF)  # 予備経路の出力

    def test_both_paths_fail_422(self):
        """coolwsd 不可・soffice 不可の両方なら 422「プレビュー未対応」。"""
        file_id = self.create_office_file()
        with mock.patch.object(office, "COOL_CONVERT_URL",
                               "http://127.0.0.1:9/office/cool/convert-to/pdf"), \
             mock.patch.object(office, "convert_to_pdf", lambda src, out_dir: None):
            status, res = self.get(f"/api/v2/files/{file_id}/preview")
        self.assertEqual(status, 422)
        self.assertIn("プレビュー未対応", res["error"])

    def test_convert_url_non_loopback_returns_none(self):
        """COOL_CONVERT_URL が loopback でなければリクエストせず None（予備へ）。"""
        with mock.patch.object(office, "COOL_CONVERT_URL", "http://192.0.2.1/office/cool/convert-to/pdf"):
            self.assertIsNone(office.convert_via_coolwsd(Path("/nonexistent-file")))


class TestWopi(ServerTestCase):
    """WOPI ホスト：CheckFileInfo・Get/Put・Lock 系・トークン・公開経路 403。"""

    def setUp(self) -> None:
        super().setUp()
        self.file_id = self.create_file_helper()

    def create_file_helper(self) -> str:
        # 2026-12-16: ブロック没有の文書はゴミ箱対象になるため、
        # ページ＋office_file ブロックで参照した状態にして WOPI 試験の対象にする。
        page_id = self.create_page("WOPI の親ページ")
        status, res = self.post("/api/v2/files/new",
                                {"kind": "docx", "name": "WOPI文書", "page_id": page_id})
        self.assertEqual(status, 200)
        file_id = res["file"]["id"]
        rev = self.page_revision(page_id)
        status, res = self.save_blocks(page_id, [
            {"type": "office_file", "text": "WOPI文書",
             "data": {"file_id": file_id, "kind": "docx", "name": "WOPI文書"}},
        ], rev)
        self.assertEqual(status, 200)
        return file_id

    def token(self, user: str = "user@example.com", file_id: str | None = None,
              ttl: int = wopi.ACCESS_TOKEN_TTL_SECONDS) -> str:
        tok, _ = wopi.make_token(user, file_id or self.file_id, ttl)
        return tok

    def test_check_file_info_fields(self):
        status, body, _ = raw_request(
            self.url(f"/wopi/files/{self.file_id}?access_token={self.token()}"))
        self.assertEqual(status, 200)
        info = json.loads(body)
        self.assertEqual(info["BaseFileName"], "WOPI文書.docx")
        self.assertEqual(info["Size"], len(BLANK_DOCX))
        self.assertEqual(info["Version"], "1")
        self.assertEqual(info["UserId"], "user@example.com")
        self.assertEqual(info["UserFriendlyName"], "user@example.com")
        self.assertTrue(info["UserCanWrite"])
        self.assertTrue(info["SupportsLocks"])
        self.assertTrue(info["SupportsUpdate"])
        self.assertTrue(info["UserCanNotWriteRelative"])
        self.assertIn("LastModifiedTime", info)
        self.assertEqual(info["PostMessageOrigin"], "http://127.0.0.1:8789")

    def test_get_file_returns_bytes(self):
        status, body, headers = raw_request(
            self.url(f"/wopi/files/{self.file_id}/contents?access_token={self.token()}"))
        self.assertEqual(status, 200)
        self.assertEqual(body, BLANK_DOCX)
        self.assertIn("openxmlformats", headers.get("Content-Type", ""))

    def test_put_file_creates_editor_version(self):
        new_data = BLANK_DOCX + b"-edited"
        status, body, headers = raw_request(
            self.url(f"/wopi/files/{self.file_id}/contents?access_token={self.token()}"),
            method="POST", data=new_data)
        self.assertEqual(status, 200, body)
        self.assertEqual(json.loads(body)["version"], 2)
        self.assertIn("LastModifiedTime", headers)
        # 版の経路は editor・保存者は token の利用者
        status, res = self.get(f"/api/v2/files/{self.file_id}/versions")
        self.assertEqual(res["versions"][0]["source"], "editor")
        self.assertEqual(res["versions"][0]["saved_by"], "user@example.com")

    def test_put_file_timestamp_conflict_1010(self):
        # 現在の LastModifiedTime と違う値を送ると 409 + COOLStatusCode 1010
        current = self.current_last_modified()
        status, body, _ = raw_request(
            self.url(f"/wopi/files/{self.file_id}/contents?access_token={self.token()}"),
            method="POST", data=BLANK_DOCX + b"-x",
            headers={"X-COOL-WOPI-Timestamp": "2020-01-01T00:00:00.000000+09:00"})
        self.assertEqual(status, 409)
        self.assertEqual(json.loads(body)["COOLStatusCode"], 1010)
        # 正しい時刻なら通る
        status, body, _ = raw_request(
            self.url(f"/wopi/files/{self.file_id}/contents?access_token={self.token()}"),
            method="POST", data=BLANK_DOCX + b"-y",
            headers={"X-COOL-WOPI-Timestamp": current})
        self.assertEqual(status, 200, body)

    def current_last_modified(self) -> str:
        status, body, _ = raw_request(
            self.url(f"/wopi/files/{self.file_id}?access_token={self.token()}"))
        return json.loads(body)["LastModifiedTime"]

    def test_lock_lifecycle(self):
        base = self.url(f"/wopi/files/{self.file_id}")
        tok = self.token()
        # GET_LOCK（無ロック）→ 404
        status, _, _ = raw_request(f"{base}?access_token={tok}", method="POST",
                                   data=b"", headers={"X-WOPI-Override": "GET_LOCK"})
        self.assertEqual(status, 404)
        # LOCK → 200 + X-WOPI-Lock
        status, body, headers = raw_request(f"{base}?access_token={tok}", method="POST",
                                            data=b"", headers={"X-WOPI-Override": "LOCK",
                                                               "X-WOPI-Lock": "lock-abc"})
        self.assertEqual(status, 200, body)
        self.assertEqual(headers.get("X-WOPI-Lock"), "lock-abc")
        # 他人の LOCK → 409 + 現在値
        other = self.token("other@example.com")
        status, _, headers = raw_request(f"{base}?access_token={other}", method="POST",
                                         data=b"", headers={"X-WOPI-Override": "LOCK",
                                                            "X-WOPI-Lock": "lock-xyz"})
        self.assertEqual(status, 409)
        self.assertEqual(headers.get("X-WOPI-Lock"), "lock-abc")
        # GET_LOCK → 200
        status, body, headers = raw_request(f"{base}?access_token={tok}", method="POST",
                                            data=b"", headers={"X-WOPI-Override": "GET_LOCK"})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["lock"], "lock-abc")
        # REFRESH_LOCK（正しい値）→ 200
        status, body, _ = raw_request(f"{base}?access_token={tok}", method="POST",
                                      data=b"", headers={"X-WOPI-Override": "REFRESH_LOCK",
                                                         "X-WOPI-Lock": "lock-abc"})
        self.assertEqual(status, 200)
        # REFRESH_LOCK（誤った値）→ 409 + 現在値
        status, _, headers = raw_request(f"{base}?access_token={tok}", method="POST",
                                         data=b"", headers={"X-WOPI-Override": "REFRESH_LOCK",
                                                            "X-WOPI-Lock": "wrong"})
        self.assertEqual(status, 409)
        self.assertEqual(headers.get("X-WOPI-Lock"), "lock-abc")
        # UNLOCK（誤った値）→ 409
        status, _, headers = raw_request(f"{base}?access_token={tok}", method="POST",
                                         data=b"", headers={"X-WOPI-Override": "UNLOCK",
                                                            "X-WOPI-Lock": "wrong"})
        self.assertEqual(status, 409)
        # UNLOCK（正しい値）→ 204
        status, _, _ = raw_request(f"{base}?access_token={tok}", method="POST",
                                   data=b"", headers={"X-WOPI-Override": "UNLOCK",
                                                      "X-WOPI-Lock": "lock-abc"})
        self.assertEqual(status, 204)
        # 不正な Override → 400
        status, _, _ = raw_request(f"{base}?access_token={tok}", method="POST",
                                   data=b"", headers={"X-WOPI-Override": "PUT_RELATIVE"})
        self.assertEqual(status, 400)

    def test_expired_lock_is_treated_as_absent(self):
        base = self.url(f"/wopi/files/{self.file_id}")
        tok = self.token()
        # 期限切れのロックを DB に直接入れる（実装の期限判定を確認）
        with db.connect() as conn:
            conn.execute(
                "INSERT INTO wopi_locks (file_id, lock_value, locked_by, created_at, expires_at) "
                "VALUES (?, 'old-lock', 'x', '2020-01-01T00:00:00.000000+09:00', '2020-01-01T00:00:00.000000+09:00')",
                (self.file_id,))
        status, body, headers = raw_request(f"{base}?access_token={tok}", method="POST",
                                            data=b"", headers={"X-WOPI-Override": "LOCK",
                                                               "X-WOPI-Lock": "new-lock"})
        self.assertEqual(status, 200, body)
        self.assertEqual(headers.get("X-WOPI-Lock"), "new-lock")

    def test_put_file_locked_requires_matching_lock(self):
        base = f"/wopi/files/{self.file_id}/contents"
        tok = self.token()
        # ロック取得
        status, body, _ = raw_request(self.url(f"/wopi/files/{self.file_id}?access_token={tok}"),
                                      method="POST", data=b"",
                                      headers={"X-WOPI-Override": "LOCK", "X-WOPI-Lock": "lk1"})
        self.assertEqual(status, 200, body)
        # ロックなしの PutFile → 409 + X-WOPI-Lock
        status, _, headers = raw_request(self.url(f"{base}?access_token={tok}"),
                                         method="POST", data=BLANK_DOCX + b"-z")
        self.assertEqual(status, 409)
        self.assertEqual(headers.get("X-WOPI-Lock"), "lk1")
        # 正しいロックの PutFile → 200
        status, body, _ = raw_request(self.url(f"{base}?access_token={tok}"), method="POST",
                                      data=BLANK_DOCX + b"-z",
                                      headers={"X-WOPI-Lock": "lk1"})
        self.assertEqual(status, 200, body)

    def test_agent_save_while_locked_is_423(self):
        tok = self.token()
        status, body, _ = raw_request(self.url(f"/wopi/files/{self.file_id}?access_token={tok}"),
                                      method="POST", data=b"",
                                      headers={"X-WOPI-Override": "LOCK", "X-WOPI-Lock": "lk1"})
        self.assertEqual(status, 200, body)
        body, ctype = multipart_body({"base_version": "1"}, "file", "v2.docx", BLANK_DOCX + b"-a")
        status, res = self.request("POST", f"/api/v2/files/{self.file_id}/versions",
                                   raw_body=body, content_type=ctype)
        self.assertEqual(status, 423)
        # ロック解除後は通る
        status, body, _ = raw_request(self.url(f"/wopi/files/{self.file_id}?access_token={tok}"),
                                      method="POST", data=b"",
                                      headers={"X-WOPI-Override": "UNLOCK", "X-WOPI-Lock": "lk1"})
        self.assertEqual(status, 204, body)
        body, ctype = multipart_body({"base_version": "1"}, "file", "v2.docx", BLANK_DOCX + b"-a")
        status, res = self.request("POST", f"/api/v2/files/{self.file_id}/versions",
                                   raw_body=body, content_type=ctype)
        self.assertEqual(status, 200, res)

    def test_public_route_403(self):
        # X-Workspace-Public: 1（nginx 経由）は GET/POST とも 403
        status, body, _ = raw_request(
            self.url(f"/wopi/files/{self.file_id}?access_token={self.token()}"),
            headers={"X-Workspace-Public": "1"})
        self.assertEqual(status, 403)
        status, body, _ = raw_request(
            self.url(f"/wopi/files/{self.file_id}/contents?access_token={self.token()}"),
            method="POST", data=BLANK_DOCX, headers={"X-Workspace-Public": "1"})
        self.assertEqual(status, 403)

    def test_token_tamper_and_expiry(self):
        # 改ざん（署名変更）→ 401
        tok = self.token()
        body, _, sig = tok.partition(".")
        tampered = body + "." + ("A" if sig[0] != "A" else "B") + sig[1:]
        status, _, _ = raw_request(self.url(f"/wopi/files/{self.file_id}?access_token={tampered}"))
        self.assertEqual(status, 401)
        # 期限切れ → 401
        expired, _ = wopi.make_token("user@example.com", self.file_id, ttl_seconds=-10)
        status, _, _ = raw_request(self.url(f"/wopi/files/{self.file_id}?access_token={expired}"))
        self.assertEqual(status, 401)
        # 別文書向けトークン → 401
        other_file = self.create_file_helper()
        wrong, _ = wopi.make_token("user@example.com", other_file)
        status, _, _ = raw_request(self.url(f"/wopi/files/{self.file_id}?access_token={wrong}"))
        self.assertEqual(status, 401)
        # token 無し → 401
        status, _, _ = raw_request(self.url(f"/wopi/files/{self.file_id}"))
        self.assertEqual(status, 401)

    def test_key_file_outside_data_and_600(self):
        path = Path(wopi.key_file_path())
        self.token()  # 生成させる
        self.assertTrue(path.is_file())
        # Data/ の外にあること
        self.assertNotIn(db.DATA_ROOT, path.resolve().parents)
        self.assertFalse(db.contained_in(path, db.DATA_ROOT))
        mode = path.stat().st_mode & 0o777
        self.assertEqual(mode, 0o600)


class TestEditStart(ServerTestCase):
    def test_public_url_from_urlsrc_absolute_and_relative(self):
        # 絶対 URL（実測の公開 URL）はそのまま。相対は /office を前置。
        self.assertEqual(
            office.public_url_from_urlsrc("http://127.0.0.1:8789/office/browser/a/cool.html?"),
            "http://127.0.0.1:8789/office/browser/a/cool.html?")
        self.assertEqual(office.public_url_from_urlsrc("/cool/ws/x?"), "/office/cool/ws/x?")

    def test_edit_engine_stopped_503(self):
        """discovery が取れない時は「編集エンジン停止中」（systemctl は呼ばない）。"""
        file_id = self.create_office_file()
        with mock.patch.object(office, "COOL_DISCOVERY_URL", "http://127.0.0.1:1/hosting/discovery"):
            status, res = self.post(f"/api/v2/files/{file_id}/edit", {})
        self.assertEqual(status, 503)
        self.assertIn("編集エンジン停止中", res["error"])

    def test_edit_returns_editor_url_and_token(self):
        """discovery が返回したら editor_url・access_token・wopisrc を返す。

        実測: urlsrc は公開絶対 URL（/office 接頭辞付き）で
        返るため、そのまま editor_url になる。
        """
        file_id = self.create_office_file("xlsx")
        discovery = b"""<?xml version="1.0"?>
        <wopi-discovery><zone name="default">
          <action ext="docx" woe="write|text" urlsrc="http://127.0.0.1:8789/office/browser/aaa/cool.html?"/>
          <action ext="xlsx" woe="write|spreadsheet" urlsrc="http://127.0.0.1:8789/office/browser/bbb/cool.html?"/>
        </zone></wopi-discovery>"""

        class DiscoveryHandler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "text/xml")
                self.send_header("Content-Length", str(len(discovery)))
                self.end_headers()
                self.wfile.write(discovery)

            def log_message(self, *args):
                pass

        srv = ThreadingHTTPServer(("127.0.0.1", 0), DiscoveryHandler)
        thread = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        try:
            with mock.patch.object(
                office, "COOL_DISCOVERY_URL",
                f"http://127.0.0.1:{srv.server_address[1]}/hosting/discovery"):
                status, res = self.post(f"/api/v2/files/{file_id}/edit", {})
        finally:
            srv.shutdown()
            srv.server_close()
        self.assertEqual(status, 200, res)
        self.assertEqual(res["editor_url"],
                         "http://127.0.0.1:8789/office/browser/bbb/cool.html?")
        self.assertEqual(res["wopisrc"], f"http://127.0.0.1:8789/wopi/files/{file_id}")
        self.assertEqual(res["access_token_ttl"], wopi.ACCESS_TOKEN_TTL_SECONDS)
        # 返った token で CheckFileInfo が通る
        status, body, _ = raw_request(
            self.url(f"/wopi/files/{file_id}?access_token={res['access_token']}"))
        self.assertEqual(status, 200)


class TestSchemaMigration(ServerTestCase):
    """schema_version 2 への上げ：既存データ不変・新テーブル追加・user_version 更新。"""

    def test_upgrade_keeps_existing_data(self):
        page_id = self.create_page("既存ページ")
        rev = self.page_revision(page_id)
        self.save_blocks(page_id, [{"type": "text", "text": "既存本文です"}], rev)
        rev_after = self.page_revision(page_id)  # 保存後の版番号（比較の基準）
        # 新テーブルを消して v1（user_version=1）のDBに戻す
        with db.connect() as conn:
            conn.execute("DROP TABLE IF EXISTS wopi_locks")
            conn.execute("DROP TABLE IF EXISTS file_versions")
            conn.execute("DROP TABLE IF EXISTS files")
            conn.execute("PRAGMA user_version = 1")
        # 起動時（setup_db）で上げられる
        db.setup_db()
        with db.connect() as conn:
            tables = {str(r[0]) for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertIn("files", tables)
            self.assertIn("file_versions", tables)
            self.assertIn("wopi_locks", tables)
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], db.SCHEMA_VERSION)
            # 既存データは不変
            row = conn.execute("SELECT revision FROM pages WHERE id = ?", (page_id,)).fetchone()
            self.assertEqual(row[0], rev_after)
            text = conn.execute("SELECT text FROM blocks WHERE page_id = ?", (page_id,)).fetchone()
            self.assertEqual(text[0], "既存本文です")
        # 上げ後も新 API が動く
        status, res = self.post("/api/v2/files/new", {"kind": "docx"})
        self.assertEqual(status, 200, res)

    def test_health_requires_new_tables(self):
        info = db.database_health(deep=True)
        self.assertTrue(info["ok"], info)