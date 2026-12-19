"""GET /api/version: 配备先 web/app.js の APP_VERSION を返す。"""
from __future__ import annotations

from base import ServerTestCase


class VersionApiTest(ServerTestCase):
    def test_version_reads_deployed_app_version(self):
        (self.web_root / "app.js").write_text(
            '// test\nexport const APP_VERSION = "20261216-2";\n', encoding="utf-8"
        )
        status, res = self.get("/api/version")
        self.assertEqual(status, 200)
        self.assertTrue(res["ok"])
        self.assertEqual(res["version"], "20261216-2")

    def test_version_without_app_js_is_null(self):
        # web_root に app.js が無い（配备が途中等）でも 200・version=None（バナーは出ない）
        status, res = self.get("/api/version")
        self.assertEqual(status, 200)
        self.assertTrue(res["ok"])
        self.assertIsNone(res["version"])

    def test_version_ignores_unrelated_constant(self):
        (self.web_root / "app.js").write_text(
            'export const OTHER = "1";\nexport const APP_VERSION = "20270101-9";\n',
            encoding="utf-8",
        )
        status, res = self.get("/api/version")
        self.assertEqual(status, 200)
        self.assertEqual(res["version"], "20270101-9")