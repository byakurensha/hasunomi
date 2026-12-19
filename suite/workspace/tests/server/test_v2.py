"""新規 /api/v2/* のテスト（検索・お気に入り・並べ替え・履歴・system・notes・静的配信）。"""
from __future__ import annotations

import urllib.parse
import unittest

from base import ServerTestCase


class TestSearch(ServerTestCase):
    def test_search_finds_page_and_block(self):
        page_id = self.create_page("検索対象ページ")
        rev = self.page_revision(page_id)
        status, res = self.save_blocks(page_id, [{"type": "text", "text": "京都旅行のしおり了"}], rev)
        self.assertEqual(status, 200)
        q = urllib.parse.quote("京都旅行")
        status, res = self.get(f"/api/v2/search?q={q}")
        self.assertEqual(status, 200)
        self.assertEqual(res["query"], "京都旅行")
        self.assertEqual(len(res["results"]), 1)
        result = res["results"][0]
        self.assertEqual(result["page_id"], page_id)
        self.assertEqual(result["title"], "検索対象ページ")
        self.assertEqual(result["matches"][0]["text"], "京都旅行のしおり了")

    def test_search_short_query_400(self):
        q = urllib.parse.quote("あ")
        status, res = self.get(f"/api/v2/search?q={q}")
        self.assertEqual(status, 400)

    def test_search_no_results(self):
        q = urllib.parse.quote("存在しない語です")
        status, res = self.get(f"/api/v2/search?q={q}")
        self.assertEqual(status, 200)
        self.assertEqual(res["results"], [])

    def test_search_excludes_archived(self):
        page_id = self.create_page("アーカイブ検索")
        rev = self.page_revision(page_id)
        self.save_blocks(page_id, [{"type": "text", "text": "隠したい内容です"}], rev)
        self.post(f"/api/pages/{page_id}/archive", {})
        q = urllib.parse.quote("隠したい内容")
        status, res = self.get(f"/api/v2/search?q={q}")
        self.assertEqual(status, 200)
        self.assertEqual(res["results"], [])

    def test_search_index_updated_on_save(self):
        page_id = self.create_page("索引更新")
        rev = self.page_revision(page_id)
        self.save_blocks(page_id, [{"type": "text", "text": "前にあった語"}], rev)
        rev += 1
        self.save_blocks(page_id, [{"type": "text", "text": "後に来た語"}], rev)
        q = urllib.parse.quote("前にあった語")
        status, res = self.get(f"/api/v2/search?q={q}")
        self.assertEqual(status, 200)
        self.assertEqual(res["results"], [])  # 消えたブロックは索引から消える

    def test_search_finds_title(self):
        page_id = self.create_page("titlespecial 春の山")
        q = urllib.parse.quote("春の山")
        status, res = self.get(f"/api/v2/search?q={q}")
        self.assertEqual(status, 200)
        self.assertEqual([r["page_id"] for r in res["results"]], [page_id])


class TestFavorites(ServerTestCase):
    def test_toggle_and_list(self):
        page_id = self.create_page("お気に入り")
        status, res = self.post(f"/api/v2/pages/{page_id}/favorite", {"favorite": True})
        self.assertEqual(status, 200)
        self.assertEqual(res, {"ok": True, "page_id": page_id, "favorite": True})
        status, res = self.get("/api/v2/favorites")
        self.assertEqual(status, 200)
        self.assertEqual([f["id"] for f in res["favorites"]], [page_id])
        status, res = self.post(f"/api/v2/pages/{page_id}/favorite", {"favorite": False})
        self.assertEqual(status, 200)
        status, res = self.get("/api/v2/favorites")
        self.assertEqual(res["favorites"], [])

    def test_favorite_requires_bool(self):
        page_id = self.create_page("F")
        status, _ = self.post(f"/api/v2/pages/{page_id}/favorite", {"favorite": "yes"})
        self.assertEqual(status, 400)
        status, _ = self.post(f"/api/v2/pages/{page_id}/favorite", {})
        self.assertEqual(status, 400)

    def test_bootstrap_keys_unchanged(self):
        # 8 キー＋ kind。favorite は bootstrap に出さない
        page_id = self.create_page("K")
        self.post(f"/api/v2/pages/{page_id}/favorite", {"favorite": True})
        pages = self.bootstrap()["pages"]
        self.assertEqual(set(pages[0].keys()),
                         {"id", "parent_id", "icon", "title", "sort_order", "archived_at",
                          "source_url", "revision", "kind"})


class TestSort(ServerTestCase):
    def test_sort_up_down(self):
        a = self.create_page("A")
        b = self.create_page("B")
        c = self.create_page("C")
        def order():
            pages = [p for p in self.bootstrap()["pages"] if p["parent_id"] == "workspace"]
            return [p["id"] for p in sorted(pages, key=lambda p: (p["sort_order"], p["title"]))]
        self.assertEqual(order(), [a, b, c])
        status, res = self.post(f"/api/v2/pages/{c}/sort", {"direction": "up"})
        self.assertEqual(status, 200)
        self.assertTrue(res["changed"])
        self.assertEqual(order(), [a, c, b])
        status, res = self.post(f"/api/v2/pages/{c}/sort", {"direction": "down"})
        self.assertTrue(res["changed"])
        self.assertEqual(order(), [a, b, c])

    def test_sort_first_page_up_no_change(self):
        a = self.create_page("First")
        status, res = self.post(f"/api/v2/pages/{a}/sort", {"direction": "up"})
        self.assertEqual(status, 200)
        self.assertFalse(res["changed"])

    def test_sort_invalid_direction(self):
        a = self.create_page("D")
        status, _ = self.post(f"/api/v2/pages/{a}/sort", {"direction": "sideways"})
        self.assertEqual(status, 400)

    def test_sort_before_id(self):
        a = self.create_page("A")
        b = self.create_page("B")
        c = self.create_page("C")
        status, res = self.post(f"/api/v2/pages/{c}/sort", {"before_id": a})
        self.assertEqual(status, 200)
        self.assertTrue(res["changed"])
        pages = [p for p in self.bootstrap()["pages"] if p["parent_id"] == "workspace"]
        ids = [p["id"] for p in sorted(pages, key=lambda p: (p["sort_order"], p["title"]))]
        self.assertEqual(ids, [c, a, b])

    def test_sort_after_id(self):
        a = self.create_page("A")
        b = self.create_page("B")
        status, res = self.post(f"/api/v2/pages/{a}/sort", {"after_id": b})
        self.assertEqual(status, 200)
        self.assertTrue(res["changed"])
        pages = [p for p in self.bootstrap()["pages"] if p["parent_id"] == "workspace"]
        ids = [p["id"] for p in sorted(pages, key=lambda p: (p["sort_order"], p["title"]))]
        self.assertEqual(ids, [b, a])

    def test_sort_no_spec_moves_to_end(self):
        a = self.create_page("A")
        b = self.create_page("B")
        status, res = self.post(f"/api/v2/pages/{a}/sort", {})
        self.assertEqual(status, 200)
        self.assertTrue(res["changed"])
        pages = [p for p in self.bootstrap()["pages"] if p["parent_id"] == "workspace"]
        ids = [p["id"] for p in sorted(pages, key=lambda p: (p["sort_order"], p["title"]))]
        self.assertEqual(ids, [b, a])

    def test_sort_already_last_no_change(self):
        a = self.create_page("A")
        status, res = self.post(f"/api/v2/pages/{a}/sort", {})
        self.assertEqual(status, 200)
        self.assertFalse(res["changed"])

    def test_sort_target_must_be_sibling(self):
        a = self.create_page("A")
        child = self.create_page("CH", parent_id=a)   # 兄弟ではない（子）
        status, _ = self.post(f"/api/v2/pages/{a}/sort", {"before_id": child})
        self.assertEqual(status, 400)
        status, _ = self.post(f"/api/v2/pages/{a}/sort", {"before_id": a})  # 自分自身
        self.assertEqual(status, 400)


class TestHistory(ServerTestCase):
    def test_versions_created_per_save(self):
        page_id = self.create_page("H")
        rev = self.page_revision(page_id)
        self.save_blocks(page_id, [{"type": "text", "text": "v1"}], rev)
        rev += 1
        self.save_blocks(page_id, [{"type": "text", "text": "v2"}], rev)
        status, res = self.get(f"/api/v2/pages/{page_id}/versions")
        self.assertEqual(status, 200)
        self.assertEqual(len(res["versions"]), 3)  # 作成時の版＋2 回の保存
        self.assertEqual(res["versions"][0]["revision"], rev + 1)  # 新しい順
        self.assertEqual(res["versions"][0]["block_count"], 1)

    def test_version_get_and_restore(self):
        page_id = self.create_page("R")
        rev = self.page_revision(page_id)
        self.save_blocks(page_id, [{"type": "text", "text": "古い本文"}], rev)
        rev += 1
        self.save_blocks(page_id, [{"type": "text", "text": "新しい本文"}], rev)
        status, versions = self.get(f"/api/v2/pages/{page_id}/versions")
        old_version = [v for v in versions["versions"] if v["revision"] == 2][0]
        # 古い版の本文を確認
        status, res = self.get(f"/api/v2/pages/{page_id}/versions/{old_version['id']}")
        self.assertEqual(status, 200)
        self.assertEqual(res["blocks"][0]["text"], "古い本文")
        # 復元（楽観ロック）
        current = self.page_revision(page_id)
        status, res = self.post(f"/api/v2/pages/{page_id}/versions/{old_version['id']}/restore",
                                {"base_revision": current})
        self.assertEqual(status, 200)
        self.assertTrue(res["ok"])
        self.assertEqual(res["blocks"][0]["text"], "古い本文")
        self.assertEqual(res["revision"], current + 1)
        # 復元も新版として残る
        status, versions = self.get(f"/api/v2/pages/{page_id}/versions")
        self.assertEqual(len(versions["versions"]), 4)

    def test_restore_conflict(self):
        page_id = self.create_page("RC")
        rev = self.page_revision(page_id)
        self.save_blocks(page_id, [{"type": "text", "text": "x"}], rev)
        versions = self.get(f"/api/v2/pages/{page_id}/versions")[1]
        vid = versions["versions"][0]["id"]
        status, res = self.post(f"/api/v2/pages/{page_id}/versions/{vid}/restore", {"base_revision": 0})
        self.assertEqual(status, 409)
        self.assertEqual(res["conflict"], "page_revision")

    def test_restore_requires_base_revision(self):
        page_id = self.create_page("RR")
        versions = self.get(f"/api/v2/pages/{page_id}/versions")[1]
        vid = versions["versions"][0]["id"]
        status, _ = self.post(f"/api/v2/pages/{page_id}/versions/{vid}/restore", {})
        self.assertEqual(status, 400)

    def test_version_limit_50(self):
        page_id = self.create_page("L")
        rev = self.page_revision(page_id)
        for i in range(55):
            status, _ = self.save_blocks(page_id, [{"type": "text", "text": f"v{i}"}], rev)
            self.assertEqual(status, 200)
            rev += 1
        status, res = self.get(f"/api/v2/pages/{page_id}/versions")
        self.assertEqual(status, 200)
        self.assertEqual(len(res["versions"]), 50)

    def test_version_not_found(self):
        page_id = self.create_page("NF")
        status, _ = self.get(f"/api/v2/pages/{page_id}/versions/nosuchversion")
        self.assertEqual(status, 404)


class TestSystemPages(ServerTestCase):
    def test_system_upsert_and_list(self):
        status, res = self.post("/api/v2/system/pages",
                                {"page_id": "system-overview", "title": "全体図", "icon": "🪷",
                                 "blocks": [{"type": "text", "text": "全体図です"}]})
        self.assertEqual(status, 200)
        self.assertEqual(res["page_id"], "system-overview")
        self.assertEqual(res["revision"], 1)
        status, res = self.get("/api/v2/system/pages")
        self.assertEqual(status, 200)
        self.assertEqual([p["id"] for p in res["pages"]], ["system-overview"])
        self.assertEqual(res["pages"][0]["kind"], "system")

    def test_system_update_requires_revision(self):
        self.post("/api/v2/system/pages", {"page_id": "system-a", "title": "A", "blocks": []})
        status, _ = self.post("/api/v2/system/pages", {"page_id": "system-a", "title": "B"})
        self.assertEqual(status, 400)
        status, res = self.post("/api/v2/system/pages",
                                {"page_id": "system-a", "title": "B", "base_revision": 0})
        self.assertEqual(status, 200)
        status, res = self.post("/api/v2/system/pages",
                                {"page_id": "system-a", "title": "C", "base_revision": 0})
        self.assertEqual(status, 409)

    def test_system_update_on_normal_page_rejected(self):
        page_id = self.create_page("Normal")
        status, res = self.post("/api/v2/system/pages",
                                {"page_id": page_id, "title": "x", "base_revision": self.page_revision(page_id)})
        self.assertEqual(status, 400)

    def test_legacy_writes_403(self):
        self.post("/api/v2/system/pages", {"page_id": "system-locked", "title": "L",
                                           "blocks": [{"type": "text", "text": "x"}]})
        rev = 1
        for path, body in [
            (f"/api/pages/system-locked/blocks", {"blocks": [], "base_revision": rev}),
            (f"/api/pages/system-locked/title", {"title": "x"}),
            (f"/api/pages/system-locked/icon", {"icon": "x"}),
            (f"/api/pages/system-locked/move", {"parent_id": "workspace"}),
            (f"/api/pages/system-locked/archive", {}),
        ]:
            status, res = self.post(path, body)
            self.assertEqual(status, 403, path)
        # 親が system のときの作成も 403
        status, _ = self.post("/api/pages", {"title": "child", "parent_id": "system-locked"})
        self.assertEqual(status, 403)

    def test_system_reads_allowed(self):
        self.post("/api/v2/system/pages", {"page_id": "system-read", "title": "R",
                                           "blocks": [{"type": "text", "text": "本文"}]})
        status, res = self.get("/api/pages/system-read/blocks")
        self.assertEqual(status, 200)
        self.assertEqual(res["blocks"][0]["text"], "本文")
        ids = [p["id"] for p in self.bootstrap()["pages"]]
        self.assertIn("system-read", ids)


class TestSystemTree(ServerTestCase):
    """全体図は独立ツリー: ルート system-map（parent_id=NULL）。"""

    def test_create_system_map_root(self):
        status, res = self.post("/api/v2/system/pages",
                                {"page_id": "system-map", "title": "全体図", "parent_id": None})
        self.assertEqual(status, 200)
        self.assertEqual(res["page_id"], "system-map")
        pages = {p["id"]: p for p in self.bootstrap()["pages"]}
        self.assertIsNone(pages["system-map"]["parent_id"])
        self.assertEqual(pages["system-map"]["kind"], "system")

    def test_child_system_page_under_system_map(self):
        self.post("/api/v2/system/pages", {"page_id": "system-map", "title": "Map", "parent_id": None})
        status, res = self.post("/api/v2/system/pages",
                                {"page_id": "system-apps", "parent_id": "system-map", "title": "アプリ",
                                 "blocks": [{"type": "text", "text": "アプリの一覧"}]})
        self.assertEqual(status, 200)
        pages = {p["id"]: p for p in self.bootstrap()["pages"]}
        self.assertEqual(pages["system-apps"]["parent_id"], "system-map")
        self.assertEqual(pages["system-apps"]["kind"], "system")

    def test_system_map_legacy_writes_403(self):
        self.post("/api/v2/system/pages", {"page_id": "system-map", "title": "Map", "parent_id": None})
        status, res = self.post("/api/pages/system-map/blocks", {"blocks": [], "base_revision": 0})
        self.assertEqual(status, 403)
        status, _ = self.post("/api/pages", {"title": "child", "parent_id": "system-map"})
        # system-map は system → 子の作成も 403
        self.assertEqual(status, 403)

    def test_normal_page_cannot_move_under_system_map(self):
        self.post("/api/v2/system/pages", {"page_id": "system-map", "title": "Map", "parent_id": None})
        page = self.create_page("N")
        status, _ = self.post(f"/api/pages/{page}/move", {"parent_id": "system-map"})
        self.assertEqual(status, 403)


class TestPublicHeader(ServerTestCase):
    """多層防御: nginx 経由（X-Workspace-Public: 1）からは system 書き込みを 403。"""

    PUBLIC = {"X-Workspace-Public": "1"}

    def test_system_upsert_403_via_public(self):
        status, res = self.request("POST", "/api/v2/system/pages",
                                   body={"page_id": "system-x", "title": "X"}, extra_headers=self.PUBLIC)
        self.assertEqual(status, 403)
        #  ヘッダ无ければ従来どおり作成できる
        status, res = self.post("/api/v2/system/pages", {"page_id": "system-x", "title": "X"})
        self.assertEqual(status, 200)

    def test_note_answer_403_via_public(self):
        status, res = self.post("/api/v2/system/notes", {"body": "質問"})
        note_id = res["note"]["id"]
        status, _ = self.request("POST", f"/api/v2/system/notes/{note_id}/answer",
                                 body={"answer": "回答"}, extra_headers=self.PUBLIC)
        self.assertEqual(status, 403)
        status, res = self.post(f"/api/v2/system/notes/{note_id}/answer", {"answer": "回答"})
        self.assertEqual(status, 200)

    def test_note_create_and_list_allowed_via_public(self):
        status, res = self.request("POST", "/api/v2/system/notes",
                                   body={"body": "外からの質問"}, extra_headers=self.PUBLIC)
        self.assertEqual(status, 200)
        status, res = self.request("GET", "/api/v2/system/notes", extra_headers=self.PUBLIC)
        self.assertEqual(status, 200)
        self.assertEqual(len(res["notes"]), 1)
        status, res = self.request("GET", "/api/v2/system/pages", extra_headers=self.PUBLIC)
        self.assertEqual(status, 200)


class TestSystemNotes(ServerTestCase):
    def test_note_flow(self):
        status, res = self.post("/api/v2/system/notes", {"body": "質問です"})
        self.assertEqual(status, 200)
        note = res["note"]
        self.assertIsNone(note["page_id"])
        self.assertEqual(set(note.keys()), {"id", "page_id", "body", "created_at", "answer", "answered_at",
                                            "ai_answer", "ai_answered_at"})
        self.assertIsNone(note["answer"])
        self.assertIsNone(note["ai_answer"])  # AI 回答案とは別の欄（AI 機能追加）
        status, res = self.get("/api/v2/system/notes")
        self.assertEqual(len(res["notes"]), 1)
        status, res = self.post(f"/api/v2/system/notes/{note['id']}/answer", {"answer": "答えです"})
        self.assertEqual(status, 200)
        self.assertEqual(res["note"]["answer"], "答えです")
        self.assertIsNotNone(res["note"]["answered_at"])

    def test_note_without_page(self):
        status, res = self.post("/api/v2/system/notes", {"body": "全体への質問"})
        self.assertEqual(status, 200)
        self.assertIsNone(res["note"]["page_id"])

    def test_note_empty_body_400(self):
        status, _ = self.post("/api/v2/system/notes", {"body": "  "})
        self.assertEqual(status, 400)

    def test_note_list_filter_and_limit(self):
        page = self.create_page("N")
        self.post("/api/v2/system/notes", {"body": "a"})
        self.post("/api/v2/system/notes", {"page_id": page, "body": "b"})
        status, res = self.get(f"/api/v2/system/notes?page_id={page}")
        self.assertEqual(len(res["notes"]), 1)
        self.assertEqual(res["notes"][0]["body"], "b")
        status, res = self.get("/api/v2/system/notes?limit=999")
        self.assertEqual(status, 400)

    def test_note_answer_404(self):
        status, _ = self.post("/api/v2/system/notes/nosuch/answer", {"answer": "x"})
        self.assertEqual(status, 404)


class TestStatic(ServerTestCase):
    def test_index_served(self):
        status, raw = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(b"index", raw)

    def test_css_served(self):
        status, raw = self.request("GET", "/style.css")
        self.assertEqual(status, 200)
        self.assertIn(b"body", raw)

    def test_missing_file_404(self):
        status, _ = self.request("GET", "/nope.js")
        self.assertEqual(status, 404)

    def test_traversal_404(self):
        status, _ = self.request("GET", "/../server/db.py")
        self.assertEqual(status, 404)


class TestNoteDelete(ServerTestCase):
    """system notes の削除口（loopback のみ・公開経路は 403）。"""

    PUBLIC = {"X-Workspace-Public": "1"}

    def test_delete_note_loopback(self):
        status, res = self.post("/api/v2/system/notes", {"body": "削除テスト"})
        note_id = res["note"]["id"]
        status, _ = self.request("DELETE", f"/api/v2/system/notes/{note_id}")
        self.assertEqual(status, 200)
        status, res = self.request("GET", "/api/v2/system/notes")
        self.assertNotIn(note_id, [n["id"] for n in res["notes"]])

    def test_delete_note_public_denied(self):
        status, res = self.post("/api/v2/system/notes", {"body": "公開経路テスト"})
        note_id = res["note"]["id"]
        status, _ = self.request("DELETE", f"/api/v2/system/notes/{note_id}",
                                extra_headers=self.PUBLIC)
        self.assertEqual(status, 403)
        status, res = self.request("GET", "/api/v2/system/notes")
        self.assertIn(note_id, [n["id"] for n in res["notes"]])

    def test_delete_note_missing_404(self):
        status, _ = self.request("DELETE", "/api/v2/system/notes/no-such-id")
        self.assertEqual(status, 404)


if __name__ == "__main__":
    unittest.main()