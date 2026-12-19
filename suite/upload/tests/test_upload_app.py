#!/usr/bin/env python3
"""汎用アップロードアプリの回帰テスト（隔離済み・外部接続なし）。

実行: python3 tests/test_upload_app.py
テストは一時ディレクトリと 127.0.0.1 の空きポートだけで動く
（外部接続・実データ・秘密への参照なし）。
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import uuid
from pathlib import Path

# config は import 時に env を読むため、import 前に隔離環境を設定する
_TMP = Path(tempfile.mkdtemp(prefix="upload-test-"))
os.environ["UPLOAD_DATA_DIR"] = str(_TMP / "data")
os.environ["UPLOAD_POLICY_PATH"] = str(_TMP / "policy.json")
os.environ["UPLOAD_OCR_URL"] = ""
os.environ["UPLOAD_OCR_CMD"] = ""
os.environ["UPLOAD_SEARCHABLE_PDF_CMD"] = ""
os.environ["UPLOAD_ENABLE_RCLONE"] = "0"

_TMP.joinpath("policy.json").write_text(
    json.dumps(
        {
            "destinations": {
                "local": {"name": "テスト保存先", "backend": "local", "path": str(_TMP / "saved"), "enabled": True},
                "cloud-example": {"name": "無効なクラウド例", "backend": "rclone", "remote": "", "enabled": False},
            },
            "org_names": [],
        },
        ensure_ascii=False,
    ),
    encoding="utf-8",
)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

import config  # noqa: E402
import naming  # noqa: E402
import upload_server  # noqa: E402


def _post_json(url: str, payload: dict) -> tuple[int, dict]:
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def _get(url: str) -> tuple[int, dict]:
    try:
        with urllib.request.urlopen(url, timeout=10) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def _post_multipart(url: str, filename: str, data: bytes, fields: dict[str, str]) -> tuple[int, dict]:
    boundary = f"test-{uuid.uuid4().hex}"
    parts = []
    for key, value in fields.items():
        parts.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{key}\"\r\n\r\n{value}\r\n".encode()
        )
    parts.append(
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{filename}\"\r\n"
        f"Content-Type: text/plain\r\n\r\n".encode()
    )
    parts.append(data)
    parts.append(f"\r\n--{boundary}--\r\n".encode())
    body = b"".join(parts)
    request = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


class TestNaming(unittest.TestCase):
    def test_compose_filename_basic(self):
        self.assertEqual(naming.compose_filename("260914", "支部", "議事録", ".pdf"), "260914支部_議事録.pdf")

    def test_compose_filename_no_group(self):
        self.assertEqual(naming.compose_filename("260914", "", "資料", ".pdf"), "260914資料.pdf")

    def test_compose_filename_old_date_uses_8_digits(self):
        self.assertEqual(naming.compose_filename("19220402", "", "記録", ".pdf"), "19220402記録.pdf")

    def test_compose_filename_empty_date_is_today(self):
        name = naming.compose_filename("", "", "資料", ".pdf")
        self.assertRegex(name, r"^\d{6}資料\.pdf$")

    def test_parse_date_input_variants(self):
        self.assertEqual(naming.parse_date_input("260914"), (2026, 9, 14))
        self.assertEqual(naming.parse_date_input("2026-09-14"), (2026, 9, 14))
        self.assertEqual(naming.parse_date_input("令和8年9月14日"), (2026, 9, 14))
        self.assertEqual(naming.parse_date_input("19220402"), (1922, 4, 2))
        self.assertIsNone(naming.parse_date_input(""))
        with self.assertRaises(ValueError):
            naming.parse_date_input("2026-13-45")

    def test_normalize_user_filename(self):
        self.assertEqual(naming.normalize_user_filename("2026-09-14_議事録.pdf"), "260914議事録.pdf")
        self.assertEqual(naming.normalize_user_filename("名前だけ", ".txt").count("."), 1)

    def test_validate_filename(self):
        self.assertEqual(naming.validate_filename("260914支部_議事録.pdf"), "260914支部_議事録.pdf")
        with self.assertRaises(ValueError):
            naming.validate_filename("議事録.pdf")
        with self.assertRaises(ValueError):
            naming.validate_filename("260914../議事録.pdf")
        with self.assertRaises(ValueError):
            naming.validate_filename("260914[議事録].pdf")

    def test_extract_date_candidates(self):
        candidates = naming.extract_date_candidates("2026年12月18日 例会")
        self.assertIn("2026/12/18", candidates)

    def test_build_suggestion_from_text(self):
        suggestion = naming.build_suggestion("sample.txt", "2026年12月18日 議事録\n出席者: 代表")
        self.assertTrue(str(suggestion["filename"]).startswith("261218"))
        self.assertEqual(suggestion["content"], "議事録")


class TestHttpFlow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = upload_server.create_server("127.0.0.1", 0)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def test_health(self):
        status, payload = _get(f"{self.base}/api/health")
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["ready"])
        self.assertEqual(payload["destination_count"], 1)
        self.assertFalse(payload["dependencies"]["rclone"])
        self.assertFalse(payload["dependencies"]["ocr"])

    def test_destinations(self):
        status, payload = _get(f"{self.base}/api/destinations")
        self.assertEqual(status, 200)
        self.assertEqual(len(payload["destinations"]), 1)
        self.assertEqual(payload["destinations"][0]["key"], "local")

    def test_disabled_destination_rejected(self):
        # 無効（enabled:false）の保存先は選べない
        with self.assertRaises(ValueError):
            config.destination_by_key("cloud-example")

    def test_analyze_save_status_discard(self):
        content = "2026年12月18日 議事録\n出席者: 代表\n".encode("utf-8")
        status, payload = _post_multipart(
            f"{self.base}/api/analyze", "sample.txt", content, {"destination_key": "local"}
        )
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        upload_id = payload["upload_id"]
        self.assertRegex(payload["suggested_name"], r"^\d{6,8}.+\.(txt|pdf)$")
        self.assertEqual(payload["extension"], ".txt")

        # 保存（非同期）→ 完了を待つ
        status, payload = _post_json(
            f"{self.base}/api/save",
            {"upload_id": upload_id, "destination_key": "local", "async": True,
             "parts": {"date": "261218", "group": "", "content": "議事録"}},
        )
        self.assertEqual(status, 202)
        job_id = payload["job_id"]

        result = None
        for _ in range(50):
            status, job = _get(f"{self.base}/api/save/status?job_id={job_id}")
            self.assertEqual(status, 200)
            if job["state"] == "done":
                result = job["result"]
                break
            if job["state"] == "error":
                self.fail(f"保存が失敗した: {job['error']}")
            time.sleep(0.1)
        self.assertIsNotNone(result, "保存が時間内に完了しませんでした")
        # 団体名が空のときは区切りなし（日付＋内容名）
        self.assertEqual(result["filename"], "261218議事録.txt")
        self.assertFalse(result["unverified"])

        saved = Path(_TMP / "saved" / result["filename"])
        self.assertTrue(saved.is_file(), f"保存先に見つからない: {saved}")
        self.assertEqual(saved.read_bytes(), content)

        # 同名の再保存は拒否（一時ファイルは復元されていないため 404）
        status, payload = _post_json(
            f"{self.base}/api/save",
            {"upload_id": upload_id, "destination_key": "local", "filename": "261218_議事録.txt"},
        )
        self.assertIn(status, (404, 409))

    def test_duplicate_name_rejected(self):
        # 保存済みの名前は上書きしない
        saved_dir = _TMP / "saved"
        saved_dir.mkdir(parents=True, exist_ok=True)
        duplicate = saved_dir / "261218議事録.txt"
        duplicate.write_text("既存", encoding="utf-8")
        content = "2026年12月18日 議事録\n".encode("utf-8")
        status, payload = _post_multipart(
            f"{self.base}/api/analyze", "sample2.txt", content, {"destination_key": "local"}
        )
        self.assertEqual(status, 200)
        status, payload = _post_json(
            f"{self.base}/api/save",
            {"upload_id": payload["upload_id"], "destination_key": "local",
             "parts": {"date": "261218", "group": "", "content": "議事録"}},
        )
        self.assertEqual(status, 409)
        duplicate.unlink(missing_ok=True)

    def test_discard(self):
        content = b"test"
        status, payload = _post_multipart(
            f"{self.base}/api/analyze", "discard-me.txt", content, {"destination_key": "local"}
        )
        self.assertEqual(status, 200)
        upload_id = payload["upload_id"]
        staging = config.STAGING_ROOT / upload_id
        self.assertTrue(staging.is_dir())
        status, payload = _post_json(f"{self.base}/api/discard", {"upload_id": upload_id})
        self.assertEqual(status, 200)
        self.assertFalse(staging.exists())

    def test_static_and_traversal(self):
        with urllib.request.urlopen(f"{self.base}/", timeout=10) as response:
            self.assertEqual(response.status, 200)
            body = response.read().decode("utf-8")
            self.assertIn("資料のアップロード", body)
        # path traversal は拒否
        try:
            with urllib.request.urlopen(f"{self.base}/../policy.json", timeout=10) as response:
                body = response.read().decode("utf-8")
                self.assertNotIn("destinations", body)
        except urllib.error.HTTPError as exc:
            self.assertIn(exc.code, (400, 404))

    def test_unknown_api_404(self):
        status, payload = _get(f"{self.base}/api/nope")
        self.assertEqual(status, 404)
        self.assertFalse(payload["ok"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
