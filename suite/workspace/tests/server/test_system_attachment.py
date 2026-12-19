"""system 専用添付口（G2）のテスト。公開経路 403・SVG 検査・kind 検査。"""
from base import ServerTestCase, multipart_body

SVG_OK = b"<svg><rect/></svg>"
SVG_BAD = b"<svg><script>x()</script></svg>"


class TestSystemAttachment(ServerTestCase):
    def setUp(self) -> None:
        super().setUp()
        status, res = self.post("/api/v2/system/pages",
                                {"id": "system-map-x", "title": "図test", "icon": "🪷", "parent_id": None, "blocks": []})
        assert status == 200, (status, res)
        # system upsert は id を採番する（返った page_id を使う）
        self.sys_id = res["page_id"]

    def test_public_path_403(self):
        body, ctype = multipart_body({}, "file", "d.svg", SVG_OK)
        status, _ = self.request("POST", f"/api/v2/system/pages/{self.sys_id}/attachment",
                                 raw_body=body, content_type=ctype,
                                 extra_headers={"X-Workspace-Public": "1"})
        self.assertEqual(status, 403)

    def test_loopback_svg_200(self):
        body, ctype = multipart_body({}, "file", "d.svg", SVG_OK)
        status, res = self.request("POST", f"/api/v2/system/pages/{self.sys_id}/attachment",
                                   raw_body=body, content_type=ctype)
        self.assertEqual(status, 200, res)
        self.assertTrue(res.get("ok"))
        self.assertTrue(res.get("attachment_id"))

    def test_svg_with_script_400(self):
        body, ctype = multipart_body({}, "file", "d.svg", SVG_BAD)
        status, _ = self.request("POST", f"/api/v2/system/pages/{self.sys_id}/attachment",
                                 raw_body=body, content_type=ctype)
        self.assertEqual(status, 400)

    def test_non_system_page_400(self):
        page = self.create_page()
        body, ctype = multipart_body({}, "file", "d.svg", SVG_OK)
        status, _ = self.request("POST", f"/api/v2/system/pages/{page}/attachment",
                                 raw_body=body, content_type=ctype)
        self.assertEqual(status, 400)