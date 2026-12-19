#!/usr/bin/env python3
"""隔離動作テスト（localhost・一時ディレクトリ・架空データのみ）。

外部へは送信しない。実データも触らない。すべて一時ディレクトリ内で完結し、
終了時に後片付けする。

使い方:
  python3 tests/smoke_test.py
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

RELEASE_ROOT = Path(__file__).resolve().parent.parent
SERVER = RELEASE_ROOT / "App" / "customer_admin_ods_server.py"
GENERATOR = RELEASE_ROOT / "tools" / "make-sample-data.py"

FAILURES: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    if condition:
        print(f"  OK  {name}")
    else:
        print(f"  NG  {name} {detail}")
        FAILURES.append(name)


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def request(method: str, url: str, payload: dict | None = None) -> tuple[int, str]:
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=body, method=method)
    if body is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=15) as response:
            return response.status, response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8")


def wait_health(base: str, process: subprocess.Popen, timeout: float = 20.0) -> dict:
    deadline = time.time() + timeout
    last_error = ""
    while time.time() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"サーバーが終了しました（exit={process.returncode}）")
        try:
            status, text = request("GET", f"{base}/api/health")
            if status == 200:
                return json.loads(text)
            last_error = f"HTTP {status}"
        except Exception as exc:  # 起動待ち
            last_error = str(exc)
        time.sleep(0.25)
    raise RuntimeError(f"health 待機タイムアウト: {last_error}")


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="crm-smoke-"))
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    env = dict(os.environ)
    env.update({
        "CRM_HOST": "127.0.0.1",
        "CRM_PORT": str(port),
        "CRM_DATA_DIR": str(tmp / "data"),
        "CRM_AUDIT_USER": "smoke-test",
        # 外部保存連携は意図的に未設定（＝無効）。
    })
    process = None
    try:
        print(f"[隔離テスト] 一時ディレクトリ: {tmp}")
        # 1) 架空サンプルの生成（実データ不使用）
        result = subprocess.run(
            [sys.executable, str(GENERATOR), "--out", str(tmp / "data" / "crm.ods")],
            capture_output=True, text=True, timeout=30,
        )
        check("サンプル生成", result.returncode == 0, result.stderr)
        ods_path = tmp / "data" / "crm.ods"
        check("ODS 存在", ods_path.is_file())
        ods_before = ods_path.read_bytes()

        # 2) サーバー起動（localhost のみ）
        process = subprocess.Popen(
            [sys.executable, str(SERVER)], env=env,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )
        health = wait_health(base, process)
        check("health ok", health.get("ok") is True, str(health))
        check("health service=crm", health.get("service") == "crm")
        check("health rowCount>0", int(health.get("rowCount") or 0) > 0)

        # 3) 画面・生成ファイルの配信
        status, text = request("GET", f"{base}/")
        check("index 配信", status == 200 and "寺院顧客管理" in text)
        status, text = request("GET", f"{base}/app-data.js")
        check("app-data.js 配信", status == 200 and "window.CRM_DATA" in text)
        status, text = request("GET", f"{base}/app-config.js")
        check(
            "app-config.js 配信・外部連携既定無効",
            status == 200 and "window.CRM_CONFIG" in text and '"uploadApiBase": ""' in text,
            text[:120],
        )
        status, text = request("GET", f"{base}/report.json")
        check("report.json 配信", status == 200)

        # 4) パステスト（パス外脱出拒否）
        status, _ = request("GET", f"{base}/Static/../../etc/passwd")
        check("パス外脱出 拒否", status in (400, 404))

        # 5) 検索・詳細（架空データ）
        status, text = request("POST", f"{base}/api/search", {"query": "サンプル"})
        search = json.loads(text) if status == 200 else {}
        check("検索", status == 200 and search.get("count", 0) >= 2, text[:200])
        status, text = request("POST", f"{base}/api/detail", {"id": "R00001"})
        detail = json.loads(text) if status == 200 else {}
        check("詳細", status == 200 and detail.get("customer", {}).get("name") == "サンプル 太郎")

        # 6) 保存（競合検出つき）
        payload = {
            "sheetName": "代表マスター", "rowId": "R00001", "fieldName": "備考",
            "value": "テスト保存", "currentValue": "架空のサンプル代表者です。",
        }
        status, text = request("POST", f"{base}/api/save-field", payload)
        check("save-field", status == 200 and json.loads(text).get("ok") is True, text[:200])
        check("ODS 変更", ods_path.read_bytes() != ods_before)
        backups = list((tmp / "data" / "backups").glob("*.ods"))
        check("バックアップ作成", len(backups) >= 1)
        audit_path = tmp / "Run" / "audit.jsonl"
        check("監査ログ", audit_path.is_file() and "smoke-test" in audit_path.read_text(encoding="utf-8"))

        # 7) 競合（currentValue が古い）→ 409
        payload["currentValue"] = "誤ったベース値"
        status, text = request("POST", f"{base}/api/save-field", payload)
        check("競合 409", status == 409 and json.loads(text).get("conflict") is True, text[:200])

        # 8) 保護項目は直接保存できない
        payload = {
            "sheetName": "代表マスター", "rowId": "R00001", "fieldName": "代表ID",
            "value": "R99999", "currentValue": "R00001",
        }
        status, _ = request("POST", f"{base}/api/save-field", payload)
        check("保護項目 拒否", status == 400)

        print()
        if FAILURES:
            print(f"結果: FAIL（{len(FAILURES)} 件: {', '.join(FAILURES)}）")
            return 1
        print("結果: PASS（全項目 OK）")
        return 0
    finally:
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())