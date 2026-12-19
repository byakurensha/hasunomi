"""保管ポリシー（作業は Workspace・保管は Drive）のサーバーテスト。

改訂（ファイル種類の振り分け）:
- kind=other の新規アップロードは廃止 → 400（「このファイルは Drive に保管してください」）
- 旧データ互換: 既存の kind=other 行は DL（attachment）・プレビュー不可・編集不可・
  版の保存/復元・Drive 保管記録・file ブロックの参照 counted・ゴミ箱復元は従来どおり
- Drive 保管の記録（files / attachments の drive_saved_*）
"""
from __future__ import annotations

import unittest
import uuid
import urllib.error
import urllib.request

from base import ServerTestCase, TINY_PNG, multipart_body

# 最小の zip 形式バイト（other 種はマジック検査しないが、実体として整った形にする）
ZIP_BYTES = b"PK\x03\x04" + b"\x00" * 30


def raw_get(url: str) -> tuple[int, dict, bytes]:
    """ヘッダ込みの GET（DL の Content-Disposition/Content-Type 検査用）。"""
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers or {}), exc.read()


class StoragePolicyTest(ServerTestCase):
    def upload_other(self, filename: str, data: bytes, page_id: str | None = None,
                     fields: dict | None = None) -> tuple[int, object]:
        form = {"kind": "other"}
        if page_id:
            form["page_id"] = page_id
        if fields:
            form.update(fields)
        body, ctype = multipart_body(form, "file", filename, data)
        return self.request("POST", "/api/v2/files", raw_body=body, content_type=ctype)

    def create_legacy_other(self, filename: str, ext: str, data: bytes,
                            page_id: str | None = None) -> str:
        """改訂前の実データを再現する（kind=other 行を直接挿入）。"""
        from server import db as dbmod, office as office_mod
        file_id = uuid.uuid4().hex
        ts = office_mod.now_iso()
        with dbmod.connect() as conn:
            conn.execute(
                "INSERT INTO files (id, page_id, name, kind, ext, current_version, "
                "created_by, import_source, archived, created_at, updated_at) "
                "VALUES (?, ?, ?, 'other', ?, 0, ?, NULL, 0, ?, ?)",
                (file_id, page_id, filename, ext, "test", ts, ts))
            path = office_mod.store_version_bytes(file_id, 1, ext, data)
            office_mod.insert_version(conn, file_id, 1, data, path, "test", "upload", ts)
            conn.execute("UPDATE files SET current_version = 1 WHERE id = ?", (file_id,))
        return file_id

    def test_other_upload_is_rejected_with_drive_guidance(self):
        # 改訂: kind=other の Workspace 保存は廃止（txt/zip/拡張子なし/危険な拡張子とも）
        page_id = self.create_page()
        for filename, data in (("メモ.txt", "こんにちは".encode("utf-8")),
                               ("archive.zip", ZIP_BYTES),
                               ("Makefile", b"all:\n\techo hi\n"),
                               ("tool.exe", b"MZ\x00\x00fake-executable")):
            status, res = self.upload_other(filename, data, page_id)
            self.assertEqual(status, 400, (filename, res))
            self.assertIn("Drive", res["error"])

    def test_office_endpoint_stays_strict_without_kind(self):
        # 互換: kind 欄なしの .exe は従来どおり 400（Office エンドポイント厳格維持）
        body, ctype = multipart_body({}, "file", "virus.exe", ZIP_BYTES)
        status, res = self.request("POST", "/api/v2/files", raw_body=body, content_type=ctype)
        self.assertEqual(status, 400)

    def test_legacy_other_download_is_attachment_only(self):
        # 旧データ互換: 配信は attachment＋octet-stream（ブラウザで開かせない）
        file_id = self.create_legacy_other("tool.exe", ".exe", b"MZ\x00\x00fake-executable")
        status, headers, body = raw_get(self.url(f"/api/v2/files/{file_id}/download"))
        self.assertEqual(status, 200)
        self.assertIn("attachment", headers.get("Content-Disposition", ""))
        self.assertEqual(headers.get("Content-Type"), "application/octet-stream")
        self.assertEqual(headers.get("X-Content-Type-Options"), "nosniff")
        self.assertIn("tool.exe", headers.get("Content-Disposition", ""))

    def test_legacy_other_preview_and_edit_rejected(self):
        file_id = self.create_legacy_other("data.csv", ".csv", b"a,b\n1,2\n")
        status, res = self.get(f"/api/v2/files/{file_id}/preview")
        self.assertEqual(status, 422)
        status, res = self.post(f"/api/v2/files/{file_id}/edit")
        self.assertEqual(status, 400)

    def test_legacy_other_version_save_and_restore(self):
        file_id = self.create_legacy_other("data.csv", ".csv", b"a,b\n1,2\n")
        body, ctype = multipart_body({"base_version": "1"}, "file", "data.csv", b"a,b\n3,4\n")
        status, res = self.request("POST", f"/api/v2/files/{file_id}/versions",
                                   raw_body=body, content_type=ctype)
        self.assertEqual(status, 200, res)
        self.assertEqual(res["file"]["current_version"], 2)
        # 復元（v1 を新版として戻す）
        status, res = self.post(f"/api/v2/files/{file_id}/versions/1/restore",
                                {"base_version": 2})
        self.assertEqual(status, 200, res)
        self.assertEqual(res["file"]["current_version"], 3)
        # DL は現行版（v1 の内容）
        status, headers, body_bytes = raw_get(self.url(f"/api/v2/files/{file_id}/download"))
        self.assertEqual(status, 200)
        self.assertEqual(body_bytes, b"a,b\n1,2\n")

    def test_drive_save_record_on_legacy_file(self):
        file_id = self.create_legacy_other("notes.txt", ".txt", "メモ".encode("utf-8"))
        # drive_key 必須
        status, res = self.post(f"/api/v2/files/{file_id}/drive-save", {"filename": "x.txt"})
        self.assertEqual(status, 400)
        # 不正 url は 400
        status, res = self.post(f"/api/v2/files/{file_id}/drive-save",
                                {"drive_key": "00_COMMON", "url": "javascript:alert(1)"})
        self.assertEqual(status, 400)
        # 正常記録
        status, res = self.post(f"/api/v2/files/{file_id}/drive-save", {
            "drive_key": "00_COMMON", "drive_name": "共通",
            "filename": "261216_test_メモ.txt",
            "url": "https://drive.google.com/file/abc123",
        })
        self.assertEqual(status, 200, res)
        saved = res["file"]["drive_saved"]
        self.assertTrue(saved["at"])
        self.assertEqual(saved["key"], "00_COMMON")
        self.assertEqual(saved["name"], "共通")
        self.assertEqual(saved["url"], "https://drive.google.com/file/abc123")
        # GET でも同じ記録が出る
        status, res = self.get(f"/api/v2/files/{file_id}")
        self.assertEqual(status, 200)
        self.assertEqual(res["file"]["drive_saved"]["key"], "00_COMMON")

    def test_drive_save_record_on_attachment(self):
        page_id = self.create_page()
        body, ctype = multipart_body({}, "file", "shashin.png", TINY_PNG)
        status, res = self.request("POST", f"/api/pages/{page_id}/image",
                                   raw_body=body, content_type=ctype)
        self.assertEqual(status, 200, res)
        attachment_id = res["attachment"]["id"]
        # 記録前メタ（drive_saved は null）
        status, res = self.get(f"/api/v2/attachments/{attachment_id}")
        self.assertEqual(status, 200)
        self.assertIsNone(res["attachment"]["drive_saved"])
        # drive_key 必須
        status, res = self.post(f"/api/v2/attachments/{attachment_id}/drive-save", {})
        self.assertEqual(status, 400)
        # 正常記録
        status, res = self.post(f"/api/v2/attachments/{attachment_id}/drive-save", {
            "drive_key": "02_HOUDENJI", "drive_name": "HOUDENJI",
            "filename": "261216_houdenji_shashin.png",
            "url": "https://drive.google.com/file/xyz789",
        })
        self.assertEqual(status, 200, res)
        saved = res["attachment"]["drive_saved"]
        self.assertEqual(saved["key"], "02_HOUDENJI")
        self.assertEqual(saved["url"], "https://drive.google.com/file/xyz789")
        # 不明な id は 404
        status, res = self.get("/api/v2/attachments/no-such-id")
        self.assertEqual(status, 404)

    def test_file_block_counts_as_reference(self):
        # file ブロックが参照するとアーカイブされない（office_file と同じ規則・旧データ互換）
        page_id = self.create_page()
        file_id = self.create_legacy_other("data.txt", ".txt", "x".encode())
        rev = self.page_revision(page_id)
        status, res = self.save_blocks(page_id, [
            {"type": "file", "text": "data.txt",
             "data": {"file_id": file_id, "kind": "other", "name": "data.txt", "ext": ".txt"}},
        ], rev)
        self.assertEqual(status, 200, res)
        status, res = self.get(f"/api/v2/files/{file_id}")
        self.assertEqual(status, 200)
        self.assertFalse(res["file"]["archived"])
        # 参照を外すとアーカイブされる（ゴミ箱へ）
        rev = self.page_revision(page_id)
        status, res = self.save_blocks(page_id, [], rev)
        self.assertEqual(status, 200, res)
        status, res = self.get(f"/api/v2/files/{file_id}")
        self.assertTrue(res["file"]["archived"])

    def test_trash_restore_of_other_file_inserts_file_block(self):
        page_id = self.create_page()
        file_id = self.create_legacy_other("song.mp3", ".mp3", b"ID3fake-audio", page_id)
        rev = self.page_revision(page_id)
        status, res = self.save_blocks(page_id, [
            {"type": "file", "text": "song.mp3",
             "data": {"file_id": file_id, "kind": "other", "name": "song.mp3", "ext": ".mp3"}},
        ], rev)
        self.assertEqual(status, 200, res)
        # アーカイブ→ゴミ箱からの復元（file 種のブロックが戻る）
        status, res = self.post(f"/api/v2/files/{file_id}/archive", {"archived": True})
        self.assertEqual(status, 200, res)
        status, res = self.post(f"/api/v2/files/{file_id}/restore", {})
        self.assertEqual(status, 200, res)
        status, blocks = self.get(f"/api/pages/{page_id}/blocks")
        self.assertEqual(status, 200)
        types = [b["type"] for b in blocks["blocks"]]
        self.assertIn("file", types)
        self.assertNotIn("office_file", types)

    def test_schema_version_and_columns(self):
        from server import db as dbmod
        self.assertEqual(dbmod.SCHEMA_VERSION, 4)
        with dbmod.connect() as conn:
            file_cols = {row["name"] for row in conn.execute("PRAGMA table_info(files)")}
            att_cols = {row["name"] for row in conn.execute("PRAGMA table_info(attachments)")}
        for col in ("ext", "drive_saved_at", "drive_saved_key", "drive_saved_name", "drive_saved_url"):
            self.assertIn(col, file_cols)
        for col in ("drive_saved_at", "drive_saved_key", "drive_saved_name", "drive_saved_url"):
            self.assertIn(col, att_cols)


if __name__ == "__main__":
    unittest.main()