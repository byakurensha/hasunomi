"""server/ai.py のテスト（Gateway はローカルのモックサーバ・実 Gateway は叩かない）。"""
from __future__ import annotations

import io
import json
import os
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from base import ServerTestCase

# モック Gateway の挙動（クラス属性で各テストが制御する）
MOCK_STATE = {
    "mode": "ok",            # ok | busy | err500 | err401 | empty | slow
    "content": "モック応答です。",
    "retry_after": "7",
    "requests": [],          # 受け取った JSON 本文（検証用）
}


class MockGatewayHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):  # 出力しない
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0") or "0")
        body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
        MOCK_STATE["requests"].append({"path": self.path, "headers": dict(self.headers), "body": body})
        mode = MOCK_STATE["mode"]
        if mode == "slow":
            time.sleep(2.0)
        if mode == "busy":
            payload = {"detail": {"error": {"message": "lane busy"}}}
            self.send_response(429)
            self.send_header("Content-Type", "application/json")
            self.send_header("Retry-After", MOCK_STATE["retry_after"])
            data = json.dumps(payload).encode()
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if mode in ("err500", "err401"):
            code = 500 if mode == "err500" else 401
            payload = {"detail": {"error": {"message": "mock failure"}}}
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            data = json.dumps(payload).encode()
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        content = "" if mode == "empty" else MOCK_STATE["content"]
        payload = {"choices": [{"message": {"role": "assistant", "content": content}}]}
        data = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class AiTestCase(ServerTestCase):
    def setUp(self):
        super().setUp()
        self.mock = ThreadingHTTPServer(("127.0.0.1", 0), MockGatewayHandler)
        self.mock_thread = threading.Thread(target=self.mock.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.mock_thread.start()
        MOCK_STATE["mode"] = "ok"
        MOCK_STATE["content"] = "モック応答です。"
        MOCK_STATE["retry_after"] = "7"
        MOCK_STATE["requests"] = []
        self._env_backup = {
            key: os.environ.get(key)
            for key in ("WORKSPACE_AI_GATEWAY", "WORKSPACE_AI_MODEL", "WORKSPACE_AI_TIMEOUT", "CREDENTIALS_DIRECTORY")
        }
        os.environ["WORKSPACE_AI_GATEWAY"] = f"http://127.0.0.1:{self.mock.server_address[1]}"
        os.environ["WORKSPACE_AI_MODEL"] = "test-model"
        os.environ["WORKSPACE_AI_TIMEOUT"] = "10"
        os.environ.pop("CREDENTIALS_DIRECTORY", None)

    def tearDown(self):
        for key, value in self._env_backup.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self.mock.shutdown()
        self.mock_thread.join(timeout=5)
        self.mock.server_close()
        super().tearDown()

    def last_request(self) -> dict:
        self.assertGreater(len(MOCK_STATE["requests"]), 0, "モック Gateway への要求が無い")
        return MOCK_STATE["requests"][-1]

    def create_system_page(self, body_text: str = "サンプルのページ本文です。") -> str:
        status, res = self.post("/api/v2/system/pages", {
            "page_id": "system-test", "parent_id": None, "title": "全体図",
            "blocks": [{"type": "text", "text": body_text}],
        })
        assert status == 200, (status, res)
        return "system-test"

    def wait_ai_answer(self, note_id: str, timeout: float = 10.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            status, res = self.get("/api/v2/system/notes")
            assert status == 200
            for note in res["notes"]:
                if note["id"] == note_id and note.get("ai_answer"):
                    return note
            time.sleep(0.1)
        return None


PLAIN_ACTIONS = ["polish", "shorter", "longer", "polite", "casual", "bullets",
                 "translate_en", "translate_ja", "explain", "summarize", "action_items", "continue"]


class TestAiRun(AiTestCase):
    def test_plain_actions_return_text(self):
        for action in PLAIN_ACTIONS:
            MOCK_STATE["requests"] = []
            status, res = self.post("/api/v2/ai/run", {"action": action, "text": "きょうはいいてんきです"})
            self.assertEqual(status, 200, (action, status, res))
            self.assertTrue(res["ok"])
            self.assertEqual(res["action"], action)
            self.assertEqual(res["result"]["text"], "モック応答です。")
            req = self.last_request()
            self.assertEqual(req["path"], "/v1/chat/completions")
            self.assertEqual(req["body"]["model"], "test-model")
            messages = req["body"]["messages"]
            self.assertEqual(messages[0]["role"], "system")
            self.assertTrue(messages[0]["content"])
            self.assertEqual(messages[1]["content"], "きょうはいいてんきです")
            self.assertIn("前置き", messages[0]["content"])  # 前置き禁止プロンプト

    def test_proofread_json(self):
        MOCK_STATE["content"] = json.dumps({"fixed": "今日はいい天気です。", "changes": ["きょう→今日"]}, ensure_ascii=False)
        status, res = self.post("/api/v2/ai/run", {"action": "proofread", "text": "きょうはいいてんきです"})
        self.assertEqual(status, 200, res)
        self.assertEqual(res["result"]["fixed"], "今日はいい天気です。")
        self.assertEqual(res["result"]["changes"], ["きょう→今日"])

    def test_proofread_broken_json_falls_back(self):
        MOCK_STATE["content"] = "今日はいい天気です。"
        status, res = self.post("/api/v2/ai/run", {"action": "proofread", "text": "きょうはいいてんきです"})
        self.assertEqual(status, 200, res)
        self.assertEqual(res["result"]["fixed"], "今日はいい天気です。")
        self.assertEqual(res["result"]["changes"], [])

    def test_draft_requires_instruction(self):
        status, res = self.post("/api/v2/ai/run", {"action": "draft", "text": ""})
        self.assertEqual(status, 400)
        status, res = self.post("/api/v2/ai/run", {"action": "draft", "instruction": "天気メモ的下書き"})
        self.assertEqual(status, 200, res)
        self.assertEqual(self.last_request()["body"]["messages"][1]["content"], "天気メモ的下書き")

    def test_unknown_action_400(self):
        status, res = self.post("/api/v2/ai/run", {"action": "cook", "text": "x"})
        self.assertEqual(status, 400)

    def test_missing_text_400(self):
        status, res = self.post("/api/v2/ai/run", {"action": "polish"})
        self.assertEqual(status, 400)

    def test_input_over_limit_400(self):
        status, res = self.post("/api/v2/ai/run", {"action": "polish", "text": "あ" * 8001})
        self.assertEqual(status, 400)
        self.assertEqual(MOCK_STATE["requests"], [])  # Gateway は叩かれていない

    def test_instruction_over_limit_400(self):
        status, res = self.post("/api/v2/ai/run", {"action": "draft", "instruction": "い" * 2001})
        self.assertEqual(status, 400)

    def test_busy_429_with_retry_after(self):
        MOCK_STATE["mode"] = "busy"
        req = urllib.request.Request(
            self.url("/api/v2/ai/run"),
            data=json.dumps({"action": "polish", "text": "x"}).encode(),
            headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                self.fail(f"429 のはず: {resp.status}")
        except urllib.error.HTTPError as exc:
            self.assertEqual(exc.code, 429)
            self.assertEqual(exc.headers.get("Retry-After"), "7")
            body = json.loads(exc.read().decode())
            self.assertIn("混雑", body["error"])
            self.assertEqual(body["retry_after"], 7)
            self.assertTrue(body["retryable"])

    def test_gateway_500_maps_to_502(self):
        MOCK_STATE["mode"] = "err500"
        status, res = self.post("/api/v2/ai/run", {"action": "polish", "text": "x"})
        self.assertEqual(status, 502)

    def test_gateway_401_maps_to_503(self):
        MOCK_STATE["mode"] = "err401"
        status, res = self.post("/api/v2/ai/run", {"action": "polish", "text": "x"})
        self.assertEqual(status, 503)

    def test_gateway_empty_maps_to_502(self):
        MOCK_STATE["mode"] = "empty"
        status, res = self.post("/api/v2/ai/run", {"action": "polish", "text": "x"})
        self.assertEqual(status, 502)

    def test_page_id_uses_page_text(self):
        page_id = self.create_page("メモのページ")
        rev = self.page_revision(page_id)
        status, res = self.save_blocks(page_id, [{"type": "text", "text": "ページ本文です。"}], rev)
        self.assertEqual(status, 200, res)
        status, res = self.post("/api/v2/ai/run", {"action": "summarize", "page_id": page_id})
        self.assertEqual(status, 200, res)
        user_content = self.last_request()["body"]["messages"][1]["content"]
        self.assertIn("ページ本文です。", user_content)
        self.assertIn("メモのページ", user_content)

    def test_page_id_not_found_404(self):
        status, res = self.post("/api/v2/ai/run", {"action": "summarize", "page_id": "nosuchpage"})
        self.assertEqual(status, 404)

    def test_system_page_403(self):
        self.create_system_page()
        status, res = self.post("/api/v2/ai/run", {"action": "summarize", "page_id": "system-test"})
        self.assertEqual(status, 403)
        self.assertEqual(MOCK_STATE["requests"], [])

    def test_body_not_logged(self):
        marker = "ひみつの本文マーカー42"
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            status, res = self.post("/api/v2/ai/run", {"action": "polish", "text": marker})
        self.assertEqual(status, 200, res)
        output = buffer.getvalue()
        self.assertNotIn(marker, output)
        self.assertIn("action=polish", output)
        self.assertIn("elapsed_ms=", output)

    def test_credential_key_used_when_present(self):
        with tempfile.TemporaryDirectory() as tmp:
            key_path = os.path.join(tmp, "gateway.key")
            with open(key_path, "w", encoding="utf-8") as fh:
                fh.write("test-key-not-real\n")
            os.environ["CREDENTIALS_DIRECTORY"] = tmp
            status, res = self.post("/api/v2/ai/run", {"action": "polish", "text": "x"})
            self.assertEqual(status, 200, res)
            headers = self.last_request()["headers"]
            self.assertEqual(headers.get("Authorization"), "Bearer test-key-not-real")

    def test_no_authorization_without_credential(self):
        status, res = self.post("/api/v2/ai/run", {"action": "polish", "text": "x"})
        self.assertEqual(status, 200, res)
        self.assertNotIn("Authorization", self.last_request()["headers"])


class TestAiAnswerNote(AiTestCase):
    def test_note_post_triggers_async_ai_answer(self):
        self.create_system_page("毎朝 6 時に日次診断を行います。")
        status, res = self.post("/api/v2/system/notes", {"body": "日次診断は何时？"})
        self.assertEqual(status, 200, res)
        note_id = res["note"]["id"]
        self.assertIsNone(res["note"]["ai_answer"])  # 応答時点ではまだ空（非同期）
        note = self.wait_ai_answer(note_id)
        self.assertIsNotNone(note, "ai_answer が入らない")
        self.assertEqual(note["ai_answer"], "モック応答です。")
        self.assertIsNotNone(note["ai_answered_at"])
        self.assertIsNone(note["answer"])  # 正式回答とは別欄
        # 文脈に system ページ本文が入っている
        user_content = self.last_request()["body"]["messages"][1]["content"]
        self.assertIn("日次診断", user_content)
        self.assertIn("管理者が確認します", self.last_request()["body"]["messages"][0]["content"])

    def test_note_post_succeeds_when_gateway_fails(self):
        MOCK_STATE["mode"] = "busy"
        status, res = self.post("/api/v2/system/notes", {"body": "質問です"})
        self.assertEqual(status, 200, res)  # 失敗しても投稿は成功
        note_id = res["note"]["id"]
        # 非同期スレッドが片付くのを少し待ってから確認（ai_answer は空のまま）
        time.sleep(0.5)
        status, res = self.get("/api/v2/system/notes")
        note = next(n for n in res["notes"] if n["id"] == note_id)
        self.assertIsNone(note["ai_answer"])

    def test_answer_note_endpoint(self):
        self.create_system_page("文脈です。")
        status, res = self.post("/api/v2/system/notes", {"body": "質問"})
        note_id = res["note"]["id"]
        status, res = self.post("/api/v2/ai/answer-note", {"note_id": note_id})
        self.assertEqual(status, 200, res)
        self.assertEqual(res["note"]["ai_answer"], "モック応答です。")

    def test_answer_note_missing_404(self):
        status, res = self.post("/api/v2/ai/answer-note", {"note_id": "nosuchnote"})
        self.assertEqual(status, 404)

    def test_answer_note_requires_note_id(self):
        status, res = self.post("/api/v2/ai/answer-note", {})
        self.assertEqual(status, 400)

    def test_answer_note_public_path_403(self):
        status, res = self.request("POST", "/api/v2/ai/answer-note", {"note_id": "x"},
                                   extra_headers={"X-Workspace-Public": "1"})
        self.assertEqual(status, 403)

    def test_auto_answer_disabled_without_gateway_or_credential(self):
        # 自動回答案のゲート: 設定が無いときは本物の Gateway を叩かない
        os.environ.pop("WORKSPACE_AI_GATEWAY")
        os.environ.pop("CREDENTIALS_DIRECTORY", None)
        status, res = self.post("/api/v2/system/notes", {"body": "質問"})
        self.assertEqual(status, 200, res)
        time.sleep(0.3)
        self.assertEqual(MOCK_STATE["requests"], [])  # モックにも本物にも届いていない


if __name__ == "__main__":
    unittest.main()
