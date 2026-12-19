#!/usr/bin/env python3
"""smoke_test.py — 隔離動作テスト（本体コードの import だけで完結・外部接続なし）。

実行: python3 tests/smoke_test.py
一時ディレクトリに空 DB を作し、架空データで CRUD・証憑・締め・整合性を確認する。
本番・実データ・ネットワークには一切触れない。
"""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import server  # noqa: E402

PASS = 0
FAIL = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok  {name}")
    else:
        FAIL += 1
        print(f"  FAIL {name} {detail}")


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="accounting-smoke-") as tmp:
        server.CONFIG["data_dir"] = Path(tmp)
        server.DB_PATH = Path(tmp) / "accounting.sqlite3"
        server.RECEIPTS_ROOT = Path(tmp) / "receipts"
        server.CLOSINGS_ROOT = Path(tmp) / "closings"
        server._READY = False
        server.CONFIG["demo_seed"] = True
        server.ensure_ready()

        # --- DB 直接チェック ---
        with server.connect() as conn:
            n_tx = conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0]
            check("demo seed が入る", n_tx == 4, f"got {n_tx}")
            check("整合性 ok", server.api_integrity(conn)["ok"])

            # 取引作成 → 更新 → soft delete → 監査に残る
            server.api_create_transaction(conn, {
                "account_id": 1, "transacted_on": "2026-04-10",
                "direction": "expense", "amount": 500, "description": "test",
            })
            conn.commit()
            row = conn.execute("SELECT * FROM transactions ORDER BY id DESC LIMIT 1").fetchone()
            server.api_update_transaction(conn, row["id"], {"memo": "updated"})
            conn.commit()
            server.api_delete_transaction(conn, row["id"])
            conn.commit()
            deleted = conn.execute("SELECT deleted FROM transactions WHERE id = ?",
                                   (row["id"],)).fetchone()["deleted"]
            audit_n = conn.execute("SELECT COUNT(*) FROM audit_events").fetchone()[0]
            check("soft delete", deleted == 1)
            check("監査ログに残る", audit_n >= 4, f"got {audit_n}")

            # 負金額・不正日付は拒否
            for bad in ({"amount": -1}, {"transacted_on": "2026-13-99"}):
                try:
                    payload = {"account_id": 1, "transacted_on": "2026-04-11",
                               "direction": "expense", "amount": 100}
                    payload.update(bad)
                    server.api_create_transaction(conn, payload)
                    check(f"拒否: {bad}", False)
                except server.ApiError:
                    check(f"拒否: {bad}", True)

            # 現金実査と期首残高
            server.api_set_cash_count(conn, {"fiscal_year": 2026, "counted_on": "2027-03-31",
                                             "count_amount": 12345})
            server.api_set_opening_balance(conn, {"account_id": 1, "fiscal_year": 2026,
                                                  "amount": 9999})
            conn.commit()

            # 証憑アップロード（架空の 1x1 PNG）と取引登録ガード
            png = bytes.fromhex(
                "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
                "0000000d49444154789c626001000000ffff0300000600005409be"
                "0000000049454e44ae426082")
            res = server.api_upload_receipt(conn, "test.png", png, "image/png",
                                            {"payment_method": "card",
                                             "document_date": "2026-05-01"})
            conn.commit()
            # カード証憑は取引登録拒否（現金のみ登録可）
            try:
                server.api_register_receipt_transaction(conn, res["id"],
                                                        {"amount": 100, "account_id": 1})
                check("カード証憑の登録拒否", False)
            except server.ApiError:
                check("カード証憑の登録拒否", True)
            # 現金に修正して登録
            conn.execute("UPDATE receipts SET payment_method='cash' WHERE id = ?", (res["id"],))
            conn.commit()
            reg = server.api_register_receipt_transaction(
                conn, res["id"], {"amount": 300, "account_id": 1,
                                  "transacted_on": "2026-05-02"})
            conn.commit()
            check("現金証憑 → 取引登録", reg["transaction_id"] > 0)
            # 重複 sha256 は拒否
            try:
                server.api_upload_receipt(conn, "test2.png", png, "image/png", {})
                check("重複ファイル拒否", False)
            except server.ApiError:
                check("重複ファイル拒否", True)

            # 年度締め → 締め年度の変更拒否 → 理由付き再開
            server.api_generate_closing(conn, {"fiscal_year": 2026})
            conn.commit()
            try:
                server.api_create_transaction(conn, {
                    "account_id": 1, "transacted_on": "2026-06-01",
                    "direction": "expense", "amount": 1})
                check("締め年度の新規作成拒否", False)
            except server.ApiError:
                check("締め年度の新規作成拒否", True)
            server.api_reopen_closing(conn, {"fiscal_year": 2026, "reason": "test"})
            conn.commit()
            check("整合性 ok（締め後）", server.api_integrity(conn)["ok"])

            # CSV 出力
            csv_text = server.api_export_csv(conn)
            check("CSV 出力に列がある", csv_text.startswith("id,transacted_on"))

        # --- HTTP レイヤー（localhost のみ・一時ポート） ---
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        port = httpd.server_address[1]
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()
        base = f"http://127.0.0.1:{port}"
        try:
            health = json.load(urllib.request.urlopen(f"{base}/api/health", timeout=5))
            check("health ok", health["ok"] and health["databases"]["main"]["ok"])
            state = json.load(urllib.request.urlopen(f"{base}/api/state", timeout=5))
            check("state に取引がある", len(state["transactions"]) >= 4)
            integrity = json.load(urllib.request.urlopen(f"{base}/api/integrity", timeout=5))
            check("integrity ok", integrity["ok"])
            index = urllib.request.urlopen(f"{base}/", timeout=5).read()
            check("index 配信", b"<title>Accounting" in index)
            # 外部送信なし: バインドは 127.0.0.1 のみ
            check("localhost バインドのみ", httpd.server_address[0] == "127.0.0.1")
        finally:
            httpd.shutdown()
            httpd.server_close()

    print(f"\nresult: {PASS} passed, {FAIL} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
