import urllib.parse
from base import ServerTestCase


class TestWorkspaceGuards(ServerTestCase):
    def test_metadata_conflict_and_history(self):
        pid = self.create_page("元")
        for field, old, new in (("title", "元", "会計"), ("icon", "📄", "🌟")):
            path = f"/api/pages/{pid}/{field}"
            rev = self.page_revision(pid)
            self.assertEqual(self.post(path, {field: new})[0], 400)
            data = {field: new, "expected": old}
            self.assertEqual(self.post(path, data)[0], 200)
            self.assertEqual(self.post(path, data)[0], 200)
            self.assertEqual(self.post(path, {field: "X", "expected": old})[0], 409)
            self.assertEqual(self.page_revision(pid), rev + 1)
        versions = self.get(f"/api/v2/pages/{pid}/versions")[1]["versions"]
        self.assertEqual([(v["title"], v["icon"]) for v in versions],
                         [("会計", "🌟"), ("会計", "📄"), ("元", "📄")])
        self.assertEqual(self.save_blocks(pid, [], 1)[0], 409)

    def test_two_character_search(self):
        pid = self.create_page("会計")
        self.save_blocks(pid, [{"type": "text", "text": "前期の決算"}], self.page_revision(pid))
        def found(q):
            code, data = self.get("/api/v2/search?q=" + urllib.parse.quote(q))
            self.assertEqual(code, 200)
            return pid in [r["page_id"] for r in data["results"]]
        self.assertTrue(found("会計"))
        self.assertTrue(found("決算"))
        self.assertFalse(found("%%"))
        self.assertEqual(self.post(f"/api/pages/{pid}/archive", {})[0], 200)
        self.assertFalse(found("決算"))
