"""公開版の既定無効ガードの検査。

- system 機能（/api/v2/system/*）は WORKSPACE_SYSTEMMAP_ENABLED が無いとき 404。
- AI（Gateway 連携）は WORKSPACE_AI_GATEWAY が無いとき 503（通信しない）。
- Drive ポリシー（WORKSPACE_DRIVE_POLICY）が無いとき drive_folder_url は空。
- Office 連携（COOL_DISCOVERY_URL / COOL_CONVERT_URL）が無いとき接続せず編集 API は 503。

base.py が WORKSPACE_SYSTEMMAP_ENABLED を設定しているため、このテストでは
環境変数を明示的に外して「既定」を再現する。
"""
from __future__ import annotations

import os
import unittest

from pathlib import Path
from unittest import mock

from base import ServerTestCase
from server import files
from server import office


class PublicGuardsTest(ServerTestCase):
    def setUp(self):
        super().setUp()
        self._saved = {k: os.environ.get(k) for k in (
            "WORKSPACE_SYSTEMMAP_ENABLED", "WORKSPACE_AI_GATEWAY", "WORKSPACE_DRIVE_POLICY",
            "COOL_DISCOVERY_URL", "COOL_CONVERT_URL")}

    def tearDown(self):
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        super().tearDown()

    def test_system_endpoints_404_when_disabled(self):
        os.environ.pop("WORKSPACE_SYSTEMMAP_ENABLED", None)
        status, _ = self.get("/api/v2/system/pages")
        self.assertEqual(status, 404)
        status, _ = self.get("/api/v2/system/notes")
        self.assertEqual(status, 404)
        status, _ = self.post("/api/v2/system/pages", {"title": "x"})
        self.assertEqual(status, 404)

    def test_system_endpoints_work_when_enabled(self):
        os.environ["WORKSPACE_SYSTEMMAP_ENABLED"] = "1"
        status, _ = self.get("/api/v2/system/pages")
        self.assertEqual(status, 200)

    def test_ai_not_configured_returns_503(self):
        os.environ.pop("WORKSPACE_AI_GATEWAY", None)
        os.environ.pop("WORKSPACE_AI_GATEWAY_KEY", None)
        os.environ.pop("CREDENTIALS_DIRECTORY", None)
        status, _ = self.post("/api/v2/ai/run", {"action": "proofread", "text": "テスト"})
        self.assertEqual(status, 503)

    def test_drive_policy_disabled_by_default(self):
        os.environ.pop("WORKSPACE_DRIVE_POLICY", None)
        self.assertIsNone(files.DRIVE_POLICY_PATH)
        self.assertEqual(files.drive_folder_url("ANY_KEY"), "")

    def test_office_engine_disabled_by_default(self):
        """Office 連携（Collabora）は既定無効: env 未設定のときは接続しない。"""
        os.environ.pop("COOL_DISCOVERY_URL", None)
        os.environ.pop("COOL_CONVERT_URL", None)
        with mock.patch.object(office, "COOL_DISCOVERY_URL", ""), \
             mock.patch.object(office, "COOL_CONVERT_URL", ""):
            self.assertFalse(office.office_engine_configured())
            # discovery・変換は接続せず None（soffice 予備・422 への自然な流れ）
            self.assertIsNone(office.fetch_discovery_urlsrc("docx"))
            self.assertIsNone(office.convert_via_coolwsd(Path("/nonexistent-file")))
            # 編集 API は 503（通信しない）
            file_id = self.create_office_file()
            status, res = self.post(f"/api/v2/files/{file_id}/edit", {})
            self.assertEqual(status, 503)
            self.assertIn("未設定", res["error"])


if __name__ == "__main__":
    unittest.main()
