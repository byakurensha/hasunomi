"""R 欄の互換テスト（旧 workspace_server.py と同じ入出力になること）。"""
from __future__ import annotations

import json
import re
import unittest

from base import TINY_PDF, TINY_PNG, ServerTestCase, multipart_body

# 8 キー＋ kind（bootstrap に含めてよい・kind で区別）
PAGE_KEYS = {"id", "parent_id", "icon", "title", "sort_order", "archived_at", "source_url", "revision", "kind"}
BLOCK_KEYS = {"id", "type", "text", "data", "sort_order"}
PAGE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


class TestHealth(ServerTestCase):
    def test_health_shape(self):
        status, res = self.get("/api/health")
        self.assertEqual(status, 200)
        self.assertLessEqual({"ok", "db", "database", "ts"}, set(res.keys()))  # service/version が追加される（既存キーは必須）
        self.assertTrue(res["ok"])
        self.assertEqual(res["db"], str(self.db_path))
        self.assertIn("database", res)

    def test_health_deep(self):
        status, res = self.get("/api/health?deep=1")
        self.assertEqual(status, 200)
        database = res["database"]
        self.assertTrue(database["ok"])
        self.assertEqual(database["integrity"], "ok")
        self.assertEqual(database["foreign_key_violations"], 0)

    def test_health_503_on_missing_schema(self):
        # テーブル未作成の空 DB ファイルでは ok=false → 503
        from server import db as dbmod
        empty = self.data_root / "empty.sqlite3"
        dbmod.DB_PATH = empty  # 検査だけ差し替え（他テストには影響しない）
        try:
            info = dbmod.database_health(deep=False)
            self.assertFalse(info["ok"])
        finally:
            dbmod.DB_PATH = self.db_path


class TestBootstrap(ServerTestCase):
    def test_bootstrap_keys(self):
        res = self.bootstrap()
        self.assertIn("pages", res)
        self.assertIn("blocks", res)
        self.assertEqual(len(res["pages"]), 1)
        self.assertEqual(set(res["pages"][0].keys()), PAGE_KEYS)
        self.assertEqual(res["pages"][0]["id"], "workspace")

    def test_bootstrap_includes_blocks_with_keys(self):
        page_id = self.create_page("B")
        res = self.bootstrap()
        blocks = res["blocks"][page_id]
        self.assertEqual(len(blocks), 1)
        self.assertEqual(set(blocks[0].keys()), BLOCK_KEYS)
        self.assertEqual(blocks[0]["type"], "text")


class TestPageBlocksGet(ServerTestCase):
    def test_get_blocks_shape(self):
        page_id = self.create_page("G")
        status, res = self.get(f"/api/pages/{page_id}/blocks")
        self.assertEqual(status, 200)
        self.assertEqual(set(res.keys()), {"ok", "page_id", "revision", "blocks"})
        self.assertTrue(res["ok"])

    def test_unknown_page_404_and_no_create(self):
        status, res = self.get("/api/pages/nothing-here/blocks")
        self.assertEqual(status, 404)
        # GET は作成しない: bootstrap にページが増えない
        ids = {p["id"] for p in self.bootstrap()["pages"]}
        self.assertNotIn("nothing-here", ids)


class TestDailyNotes(ServerTestCase):
    def test_get_creates_page(self):
        status, res = self.get("/api/daily-notes/2026-12-13")
        self.assertEqual(status, 200)
        self.assertEqual(set(res.keys()), {"ok", "date", "page", "blocks", "updated_at"})
        self.assertEqual(res["page"]["id"], "daily-2026-12-13")
        self.assertEqual(res["blocks"][0]["type"], "heading")
        self.assertEqual(res["blocks"][0]["text"], "今日のノート")
        self.assertEqual(res["blocks"][1]["type"], "text")
        self.assertEqual(res["blocks"][1]["text"], "")

    def test_ensure(self):
        status, res = self.post("/api/daily-notes/ensure", {"date": "2026-12-14"})
        self.assertEqual(status, 200)
        self.assertEqual(res, {"ok": True, "page_id": "daily-2026-12-14", "date": "2026-12-14", "revision": 1})

    def test_invalid_date_400(self):
        # 形式は-match するが実在しない日付 → 400（validate_daily_date）
        status, _ = self.get("/api/daily-notes/2026-13-99")
        self.assertEqual(status, 400)

    def test_append_text(self):
        status, res = self.post("/api/daily-notes/2026-12-13/append", {"text": "メモ"})
        self.assertEqual(status, 200)
        texts = [b["text"] for b in res["blocks"]]
        self.assertIn("メモ", texts)
        block = [b for b in res["blocks"] if b["text"] == "メモ"][0]
        data = block["data"]
        self.assertEqual(data["source"], "secretary-app")
        self.assertEqual(data["source_type"], "legacy_calendar_memo")
        self.assertIn("imported_at", data)

    def test_append_conflict_409(self):
        self.post("/api/daily-notes/2026-12-13/append", {"text": "a"})
        status, res = self.post(
            "/api/daily-notes/2026-12-13/append",
            {"text": "b", "base_updated_at": "2000-01-01T00:00:00.000000+09:00"},
        )
        self.assertEqual(status, 409)
        self.assertEqual(set(res.keys()), {"ok", "error", "updated_at", "page_id"})
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"], "conflict")
        self.assertEqual(res["page_id"], "daily-2026-12-13")

    def test_append_base_revision_ignored(self):
        # base_revision は受け付けない（400 にもしない・無視）
        status, res = self.post(
            "/api/daily-notes/2026-12-13/append",
            {"text": "a", "base_revision": 999},
        )
        self.assertEqual(status, 200)
        self.assertTrue(res["ok"])

    def test_append_same_event_replaces(self):
        self.post("/api/daily-notes/2026-12-13/append",
                  {"text": "old", "source_event_id": "ev-1", "source_updated_at": "2026-12-13T01:00:00Z"})
        status, res = self.post("/api/daily-notes/2026-12-13/append",
                                {"text": "new", "source_event_id": "ev-1", "source_updated_at": "2026-12-13T02:00:00Z"})
        self.assertEqual(status, 200)
        texts = [b["text"] for b in res["blocks"]]
        self.assertNotIn("old", texts)
        self.assertIn("new", texts)

    def test_append_stale_skipped(self):
        self.post("/api/daily-notes/2026-12-13/append",
                  {"text": "new", "source_event_id": "ev-2", "source_updated_at": "2026-12-13T05:00:00Z"})
        status, res = self.post("/api/daily-notes/2026-12-13/append",
                                {"text": "old", "source_event_id": "ev-2", "source_updated_at": "2026-12-13T01:00:00Z"})
        self.assertEqual(status, 200)
        self.assertTrue(res.get("stale_update_skipped"))
        texts = [b["text"] for b in res["blocks"]]
        self.assertIn("new", texts)
        self.assertNotIn("old", texts)

    def test_append_incomparable_skipped(self):
        self.post("/api/daily-notes/2026-12-13/append",
                  {"text": "kept", "source_event_id": "ev-3", "source_updated_at": "2026-12-13T05:00:00Z"})
        # 入力の source_updated_at が無い → 比較不能 → スキップ（既存保持）
        status, res = self.post("/api/daily-notes/2026-12-13/append",
                                {"text": "dropped", "source_event_id": "ev-3"})
        self.assertEqual(status, 200)
        self.assertTrue(res.get("stale_update_skipped"))
        self.assertIn("stale_update_detail", res)
        texts = [b["text"] for b in res["blocks"]]
        self.assertIn("kept", texts)
        self.assertNotIn("dropped", texts)

    def test_append_type_coercion(self):
        status, res = self.post("/api/daily-notes/2026-12-13/append",
                                {"blocks": [{"type": "image", "text": "x"}]})
        self.assertEqual(status, 200)
        types = [b["type"] for b in res["blocks"] if b["text"] == "x"]
        self.assertEqual(types, ["text"])

    def test_append_limits(self):
        status, _ = self.post("/api/daily-notes/2026-12-13/append",
                              {"blocks": [{"type": "text", "text": "x"}] * 81})
        self.assertEqual(status, 400)
        status, _ = self.post("/api/daily-notes/2026-12-13/append", {"text": "x" * 12001})
        self.assertEqual(status, 400)

    def test_append_metadata_preserved(self):
        # json_extract で照会できる形（data_json にメタデータ）
        self.post("/api/daily-notes/2026-12-13/append",
                  {"text": "m", "source_event_id": "ev-9", "source_calendar_id": "cal-1"})
        from server import db as dbmod
        with dbmod.connect() as conn:
            row = conn.execute(
                "SELECT json_extract(data_json, '$.source_event_id') AS eid,"
                " json_extract(data_json, '$.source_calendar_id') AS cid"
                " FROM blocks WHERE page_id = 'daily-2026-12-13' AND text = 'm'"
            ).fetchone()
        self.assertEqual(row["eid"], "ev-9")
        self.assertEqual(row["cid"], "cal-1")


class TestPageLifecycle(ServerTestCase):
    def test_create_page(self):
        page_id = self.create_page("New")
        self.assertRegex(page_id, PAGE_ID_RE)
        blocks = self.bootstrap()["blocks"][page_id]
        self.assertEqual(len(blocks), 1)
        self.assertEqual(blocks[0]["type"], "text")
        # 親に page_link が自動追加される
        parent_blocks = self.bootstrap()["blocks"]["workspace"]
        linked = [b for b in parent_blocks if b["type"] == "page_link" and b["data"].get("page_id") == page_id]
        self.assertEqual(len(linked), 1)

    def test_title_rules(self):
        status, _ = self.post("/api/pages/workspace/title", {"title": "x"})
        self.assertEqual(status, 400)
        status, _ = self.post("/api/pages/daily-2026-12-13/title", {"title": "x"})
        self.assertEqual(status, 400)
        page_id = self.create_page("T")
        status, res = self.post(f"/api/pages/{page_id}/title", {"title": "New Title", "expected": "T"})
        self.assertEqual(status, 200)
        self.assertEqual(res, {"ok": True, "title": "New Title", "previous_revision": 1, "revision": 2})

    def test_icon(self):
        page_id = self.create_page("I")
        status, res = self.post(f"/api/pages/{page_id}/icon", {"icon": "🌟", "expected": "📄"})
        self.assertEqual(status, 200)
        self.assertEqual(res, {"ok": True, "icon": "🌟", "previous_revision": 1, "revision": 2})

    def test_move_cycle_rejected(self):
        parent = self.create_page("P")
        child = self.create_page("C", parent_id=parent)
        status, res = self.post(f"/api/pages/{parent}/move", {"parent_id": child})
        self.assertEqual(status, 400)
        self.assertIn("child", str(res.get("error", "")))

    def test_move_syncs_links_and_sort_order(self):
        old_parent = self.create_page("OP")
        new_parent = self.create_page("NP")
        page = self.create_page("M", parent_id=old_parent)
        status, res = self.post(f"/api/pages/{page}/move", {"parent_id": new_parent})
        self.assertEqual(status, 200)
        blocks = self.bootstrap()["blocks"]
        old_links = [b for b in blocks[old_parent] if b["type"] == "page_link" and b["data"].get("page_id") == page]
        new_links = [b for b in blocks[new_parent] if b["type"] == "page_link" and b["data"].get("page_id") == page]
        self.assertEqual(old_links, [])
        self.assertEqual(len(new_links), 1)
        # sort_order は新親の末尾（max+10）
        siblings = [p for p in self.bootstrap()["pages"] if p["parent_id"] == new_parent]
        moved = [p for p in siblings if p["id"] == page][0]
        others = [p["sort_order"] for p in siblings if p["id"] != page]
        self.assertEqual(moved["sort_order"], (max(others) if others else 0) + 10)

    def test_move_daily_rejected(self):
        status, _ = self.post("/api/pages/daily-2026-12-13/move", {"parent_id": "workspace"})
        self.assertEqual(status, 400)

    def test_archive_restore(self):
        parent = self.create_page("AP")
        page = self.create_page("A", parent_id=parent)
        status, res = self.post(f"/api/pages/{page}/archive", {})
        self.assertEqual(status, 200)
        self.assertEqual(res, {"ok": True})
        pages = {p["id"]: p for p in self.bootstrap()["pages"]}
        self.assertIsNotNone(pages[page]["archived_at"])
        links = [b for b in self.bootstrap()["blocks"][parent]
                 if b["type"] == "page_link" and b["data"].get("page_id") == page]
        self.assertEqual(links, [])
        status, res = self.post(f"/api/pages/{page}/restore", {})
        self.assertEqual(status, 200)
        pages = {p["id"]: p for p in self.bootstrap()["pages"]}
        self.assertIsNone(pages[page]["archived_at"])
        links = [b for b in self.bootstrap()["blocks"][parent]
                 if b["type"] == "page_link" and b["data"].get("page_id") == page]
        self.assertEqual(len(links), 1)

    def test_archive_workspace_rejected(self):
        status, _ = self.post("/api/pages/workspace/archive", {})
        self.assertEqual(status, 400)


class TestSaveBlocksLock(ServerTestCase):
    def test_base_revision_required(self):
        page_id = self.create_page("L")
        status, _ = self.post(f"/api/pages/{page_id}/blocks", {"blocks": []})
        self.assertEqual(status, 400)
        status, _ = self.post(f"/api/pages/{page_id}/blocks", {"blocks": [], "base_revision": True})
        self.assertEqual(status, 400)
        status, _ = self.post(f"/api/pages/{page_id}/blocks", {"blocks": [], "base_revision": "abc"})
        self.assertEqual(status, 400)

    def test_conflict_409(self):
        page_id = self.create_page("C")
        rev = self.page_revision(page_id)
        status, res = self.save_blocks(page_id, [{"type": "text", "text": "a"}], rev)
        self.assertEqual(status, 200)
        self.assertEqual(res["revision"], rev + 1)
        # 古い版での再保存 → 409（キーは  どおり）
        status, res = self.save_blocks(page_id, [{"type": "text", "text": "b"}], rev)
        self.assertEqual(status, 409)
        self.assertEqual(set(res.keys()), {"ok", "error", "conflict", "page_id", "server_revision", "base_revision"})  # ok:false が追加
        self.assertEqual(res["conflict"], "page_revision")
        self.assertEqual(res["server_revision"], rev + 1)
        self.assertEqual(res["base_revision"], rev)

    def test_save_returns_confirmed_blocks_with_ids(self):
        page_id = self.create_page("S")
        rev = self.page_revision(page_id)
        status, res = self.save_blocks(page_id, [{"type": "text", "text": "x"}], rev)
        self.assertEqual(status, 200)
        self.assertTrue(res["ok"])
        block = res["blocks"][0]
        self.assertEqual(set(block.keys()), BLOCK_KEYS)
        self.assertRegex(block["id"], PAGE_ID_RE)

    def test_unknown_page_404(self):
        status, _ = self.save_blocks("no-such-page", [], 0)
        self.assertEqual(status, 404)

    def test_limits(self):
        page_id = self.create_page("X")
        rev = self.page_revision(page_id)
        status, _ = self.save_blocks(page_id, [{"type": "text", "text": "x"}] * 1001, rev)
        self.assertEqual(status, 400)
        status, _ = self.save_blocks(page_id, [{"type": "not_a_type", "text": "x"}], rev)
        self.assertEqual(status, 400)
        status, _ = self.save_blocks(page_id, [{"type": "text", "text": "x" * 12001}], rev)
        self.assertEqual(status, 400)

    def test_new_block_types_allowed(self):
        # の 5 種が許可一覧にあること
        page_id = self.create_page("N")
        rev = self.page_revision(page_id)
        blocks = [{"type": t, "text": "x"} for t in
                  ("bulleted_list", "numbered_list", "checklist", "quote", "callout")]
        status, res = self.save_blocks(page_id, blocks, rev)
        self.assertEqual(status, 200)
        self.assertEqual([b["type"] for b in res["blocks"]],
                         ["bulleted_list", "numbered_list", "checklist", "quote", "callout"])


class TestAttachments(ServerTestCase):
    def test_image_upload_and_serve(self):
        page_id = self.create_page("IMG")
        body, ctype = multipart_body({}, "file", "photo.png", TINY_PNG)
        status, res = self.request("POST", f"/api/pages/{page_id}/image", raw_body=body, content_type=ctype)
        self.assertEqual(status, 200)
        att = res["attachment"]
        self.assertEqual(set(att.keys()), {"id", "filename", "original_name", "mime_type", "size", "url"})
        self.assertEqual(att["url"], f"/workspace/api/attachments/{att['id']}")
        self.assertEqual(att["mime_type"], "image/png")
        self.assertEqual(att["size"], len(TINY_PNG))
        # 実体は DATA_ROOT 相対 attachments/<page_id>/<uuid>.<ext>
        stored = self.data_root / "attachments" / page_id / att["filename"]
        self.assertTrue(stored.is_file())
        # 配信（Content-Type・nosniff）
        status2, raw = self.request("GET", f"/api/attachments/{att['id']}")
        self.assertEqual(status2, 200)
        self.assertEqual(raw, TINY_PNG)

    def test_pdf_upload_rules(self):
        page_id = self.create_page("PDF")
        body, ctype = multipart_body({}, "file", "doc.pdf", TINY_PDF)
        status, res = self.request("POST", f"/api/pages/{page_id}/pdf", raw_body=body, content_type=ctype)
        self.assertEqual(status, 200)
        self.assertEqual(res["attachment"]["mime_type"], "application/pdf")
        # 先頭 %PDF- でなければ拒否
        body, ctype = multipart_body({}, "file", "fake.pdf", b"not a pdf")
        status, _ = self.request("POST", f"/api/pages/{page_id}/pdf", raw_body=body, content_type=ctype)
        self.assertEqual(status, 400)
        # .pdf 以外は拒否
        body, ctype = multipart_body({}, "file", "doc.txt", TINY_PDF)
        status, _ = self.request("POST", f"/api/pages/{page_id}/pdf", raw_body=body, content_type=ctype)
        self.assertEqual(status, 400)

    def test_image_extension_rejected(self):
        page_id = self.create_page("E")
        body, ctype = multipart_body({}, "file", "script.sh", b"#!/bin/sh")
        status, _ = self.request("POST", f"/api/pages/{page_id}/image", raw_body=body, content_type=ctype)
        self.assertEqual(status, 400)

    def test_unknown_attachment_404(self):
        status, _ = self.request("GET", "/api/attachments/deadbeef")
        self.assertEqual(status, 404)

    def test_unknown_page_404(self):
        body, ctype = multipart_body({}, "file", "photo.png", TINY_PNG)
        status, _ = self.request("POST", "/api/pages/no-such/image", raw_body=body, content_type=ctype)
        self.assertEqual(status, 404)


class TestRetiredEndpoints(ServerTestCase):
    def test_drive_files_gone(self):
        # drive-files API は廃止（404）
        status, _ = self.post("/api/drive-files", {"page_id": "x"})
        self.assertEqual(status, 404)

    def test_unknown_api_404(self):
        status, _ = self.get("/api/nothing")
        self.assertEqual(status, 404)


if __name__ == "__main__":
    unittest.main()