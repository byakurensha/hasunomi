"""Office ゴミ箱（Notion 型）のテスト。

対象: 参照カウント（全ページの office_file ブロック）/ 複数参照 / ページのアーカイブと復元 /
Undo 相当の再保存でのアーカイブ解除 / ロック中は対象外 / アーカイブ一覧と復元 API /
30 日の境界 / dry-run と apply / _pruned の削除 / 削除ログ / バックアップ失敗時は削除しない。
"""
from __future__ import annotations

import json
import os
import subprocess
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from base import ServerTestCase
from server import db, office, purge

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKUP_SCRIPT = Path(os.environ.get("WORKSPACE_BACKUP_SCRIPT", "workspace-backup.sh"))


def _iso(days: int, minutes: int = 0) -> str:
    base = datetime.now().astimezone() - timedelta(days=days, minutes=minutes)
    return base.isoformat(timespec="microseconds")


def db_http_now() -> str:
    from server.http_util import now_iso
    return now_iso()


class TrashTestBase(ServerTestCase):
    """ゴミ箱テスト共通の道具。"""

    def create_file_on_page(self, page_id: str | None, kind: str = "docx",
                            name: str = "文書") -> str:
        payload = {"kind": kind, "name": name}
        if page_id:
            payload["page_id"] = page_id
        status, res = self.post("/api/v2/files/new", payload)
        self.assertEqual(status, 200, res)
        return res["file"]["id"]

    def office_block(self, file_id: str, name: str = "文書", kind: str = "docx") -> dict:
        return {"type": "office_file", "text": name,
                "data": {"file_id": file_id, "kind": kind, "name": name, "current_version": 1}}

    def file_state(self, file_id: str) -> dict:
        status, res = self.get(f"/api/v2/files/{file_id}")
        self.assertEqual(status, 200, res)
        return res["file"]


class TestOfficeTrash(TrashTestBase):
    """ブロック参照に基づくアーカイブ同期（ゴミ箱方式）。"""

    def test_unreferenced_sync_archives(self):
        """参照のない文書は sync でアーカイブされる（archived_at 付き）。"""
        file_id = self.create_file_on_page(None)
        self.assertFalse(self.file_state(file_id)["archived"])
        with db.connect() as conn:
            result = office.sync_office_archive(conn)
        self.assertEqual(result["archived"], 1)
        state = self.file_state(file_id)
        self.assertTrue(state["archived"])
        self.assertIsNotNone(state["archived_at"])

    def test_block_removal_archives_document(self):
        """ブロックを消した保存 → 文書が自動アーカイブ。"""
        page_id = self.create_page("ゴミ箱試験")
        file_id = self.create_file_on_page(page_id)
        rev = self.page_revision(page_id)
        status, res = self.save_blocks(page_id, [self.office_block(file_id)], rev)
        self.assertEqual(status, 200, res)
        self.assertFalse(self.file_state(file_id)["archived"])
        # ブロックを消して保存 → アーカイブ
        rev = self.page_revision(page_id)
        status, res = self.save_blocks(page_id, [{"type": "text", "text": "本文"}], rev)
        self.assertEqual(status, 200, res)
        state = self.file_state(file_id)
        self.assertTrue(state["archived"])
        self.assertIsNotNone(state["archived_at"])

    def test_multiple_references_not_archived(self):
        """複数参照: 1 件消えてもアーカイブしない。全部消えて初めてアーカイブ。"""
        page_a = self.create_page("参照A")
        page_b = self.create_page("参照B")
        file_id = self.create_file_on_page(page_a)
        rev = self.page_revision(page_a)
        status, res = self.save_blocks(page_a, [self.office_block(file_id)], rev)
        self.assertEqual(status, 200, res)
        rev = self.page_revision(page_b)
        status, res = self.save_blocks(page_b, [self.office_block(file_id)], rev)
        self.assertEqual(status, 200, res)
        # page_a 側を消す → page_b が参照するのでアーカイブしない
        rev = self.page_revision(page_a)
        status, res = self.save_blocks(page_a, [{"type": "text", "text": "x"}], rev)
        self.assertEqual(status, 200, res)
        self.assertFalse(self.file_state(file_id)["archived"])
        # page_b 側も消す → アーカイブ
        rev = self.page_revision(page_b)
        status, res = self.save_blocks(page_b, [{"type": "text", "text": "x"}], rev)
        self.assertEqual(status, 200, res)
        self.assertTrue(self.file_state(file_id)["archived"])

    def test_page_archive_and_restore(self):
        """ページをアーカイブ → 中の文書もアーカイブ。ページ復元 → 文書も復元。"""
        page_id = self.create_page("親ページ")
        file_id = self.create_file_on_page(page_id)
        rev = self.page_revision(page_id)
        status, res = self.save_blocks(page_id, [self.office_block(file_id)], rev)
        self.assertEqual(status, 200, res)
        status, res = self.post(f"/api/pages/{page_id}/archive")
        self.assertEqual(status, 200, res)
        self.assertTrue(self.file_state(file_id)["archived"])
        status, res = self.post(f"/api/pages/{page_id}/restore")
        self.assertEqual(status, 200, res)
        state = self.file_state(file_id)
        self.assertFalse(state["archived"])
        self.assertIsNone(state["archived_at"])

    def test_blocks_on_archived_page_not_counted(self):
        """アーカイブ済みページのブロックは参照として数えない。"""
        page_id = self.create_page("参照元")
        file_id = self.create_file_on_page(page_id)
        rev = self.page_revision(page_id)
        status, res = self.save_blocks(page_id, [self.office_block(file_id)], rev)
        self.assertEqual(status, 200, res)
        status, res = self.post(f"/api/pages/{page_id}/archive")
        self.assertEqual(status, 200, res)
        # ページはアーカイブ済みなので参照なし → 文書はアーカイブ維持
        with db.connect() as conn:
            office.sync_office_archive(conn)
        self.assertTrue(self.file_state(file_id)["archived"])

    def test_undo_resave_unarchives(self):
        """Undo 相当: 消したブロックが再保存で戻ったらアーカイブが自動解除される。"""
        page_id = self.create_page("Undo 試験")
        file_id = self.create_file_on_page(page_id)
        rev = self.page_revision(page_id)
        status, res = self.save_blocks(page_id, [self.office_block(file_id)], rev)
        self.assertEqual(status, 200, res)
        rev = self.page_revision(page_id)
        status, res = self.save_blocks(page_id, [{"type": "text", "text": "消した"}], rev)
        self.assertEqual(status, 200, res)
        self.assertTrue(self.file_state(file_id)["archived"])
        # Ctrl+Z 相当: ブロックが戻った保存 → 解除
        rev = self.page_revision(page_id)
        status, res = self.save_blocks(page_id, [self.office_block(file_id)], rev)
        self.assertEqual(status, 200, res)
        state = self.file_state(file_id)
        self.assertFalse(state["archived"])
        self.assertIsNone(state["archived_at"])

    def test_locked_file_not_archived(self):
        """編集中（WOPI ロックあり）の文書はアーカイブしない。"""
        page_id = self.create_page("ロック試験")
        file_id = self.create_file_on_page(page_id)
        rev = self.page_revision(page_id)
        status, res = self.save_blocks(page_id, [self.office_block(file_id)], rev)
        self.assertEqual(status, 200, res)
        expires = (datetime.now().astimezone() + timedelta(minutes=30)).isoformat(
            timespec="microseconds")
        with db.connect() as conn:
            conn.execute(
                "INSERT INTO wopi_locks (file_id, lock_value, locked_by, created_at, expires_at) "
                "VALUES (?, 'lock1', 'user', ?, ?)",
                (file_id, db_http_now(), expires),
            )
        # ブロックを消して保存 → ロック中なのでアーカイブされない
        rev = self.page_revision(page_id)
        status, res = self.save_blocks(page_id, [{"type": "text", "text": "x"}], rev)
        self.assertEqual(status, 200, res)
        self.assertFalse(self.file_state(file_id)["archived"])
        # ロックが外れてからの保存でアーカイブされる
        with db.connect() as conn:
            conn.execute("DELETE FROM wopi_locks WHERE file_id = ?", (file_id,))
        rev = self.page_revision(page_id)
        status, res = self.save_blocks(page_id, [{"type": "text", "text": "x"}], rev)
        self.assertEqual(status, 200, res)
        self.assertTrue(self.file_state(file_id)["archived"])

    def test_archive_api_records_archived_at_and_lock_423(self):
        """手動アーカイブ API は archived_at を記録。ロック中は 423。"""
        file_id = self.create_file_on_page(None)
        status, res = self.post(f"/api/v2/files/{file_id}/archive", {"archived": True})
        self.assertEqual(status, 200, res)
        self.assertTrue(res["file"]["archived"])
        self.assertIsNotNone(res["file"]["archived_at"])
        with db.connect() as conn:
            conn.execute(
                "INSERT INTO wopi_locks (file_id, lock_value, locked_by, created_at, expires_at) "
                "VALUES (?, 'lock2', 'user', ?, ?)",
                (file_id, _iso(0), _iso(-1)),  # 期限は未来（_iso(-1) = 1 日後）
            )
        status, res = self.post(f"/api/v2/files/{file_id}/archive", {"archived": True})
        self.assertEqual(status, 423, res)
        status, res = self.post(f"/api/v2/files/{file_id}/archive", {"archived": False})
        self.assertEqual(status, 200, res)
        self.assertFalse(res["file"]["archived"])


class TestOfficeTrashApi(TrashTestBase):
    """アーカイブ一覧（?archived=1）と復元 API（POST /api/v2/files/<id>/restore）。"""

    def test_archived_list_and_restore(self):
        page_id = self.create_page("復元試験")
        status, res = self.post("/api/v2/files/new",
                                {"kind": "docx", "name": "ゴミ箱文書", "page_id": page_id})
        self.assertEqual(status, 200, res)
        file_id = res["file"]["id"]
        rev = self.page_revision(page_id)
        status, res = self.post(f"/api/pages/{page_id}/blocks", {
            "blocks": [{"type": "office_file", "text": "ゴミ箱文書",
                        "data": {"file_id": file_id, "kind": "docx", "name": "ゴミ箱文書"}}],
            "base_revision": rev,
        })
        self.assertEqual(status, 200, res)
        # ブロックを消す → アーカイブ
        rev = self.page_revision(page_id)
        status, res = self.post(f"/api/pages/{page_id}/blocks",
                                {"blocks": [{"type": "text", "text": "x"}], "base_revision": rev})
        self.assertEqual(status, 200, res)
        # 既定一覧には出ない
        status, res = self.get("/api/v2/files")
        self.assertEqual(status, 200)
        self.assertNotIn(file_id, [f["id"] for f in res["files"]])
        # ?archived=1 には出る（名前・種類・元のページ・アーカイブ日時）
        status, res = self.get("/api/v2/files?archived=1")
        self.assertEqual(status, 200)
        listed = [f for f in res["files"] if f["id"] == file_id]
        self.assertEqual(len(listed), 1)
        entry = listed[0]
        self.assertEqual(entry["name"], "ゴミ箱文書")
        self.assertEqual(entry["kind"], "docx")
        self.assertEqual(entry["page_title"], "復元試験")
        self.assertTrue(entry["archived_at"])
        # 復元 → 元のページの末尾にブロックが戻る・アーカイブ解除
        status, res = self.post(f"/api/v2/files/{file_id}/restore")
        self.assertEqual(status, 200, res)
        self.assertFalse(res["file"]["archived"])
        status, blocks = self.get(f"/api/pages/{page_id}/blocks")
        self.assertEqual(status, 200)
        kinds = [b["type"] for b in blocks["blocks"]]
        self.assertEqual(kinds, ["text", "office_file"])
        self.assertEqual(blocks["blocks"][-1]["data"]["file_id"], file_id)

    def test_restore_errors(self):
        # アーカイブしていない文書は 400
        file_id = self.create_file_on_page(None)
        status, res = self.post(f"/api/v2/files/{file_id}/restore")
        self.assertEqual(status, 400, res)
        # 元のページがアーカイブ済みは 400
        page_id = self.create_page("消えた親")
        status, res = self.post("/api/v2/files/new",
                                {"kind": "docx", "name": "文書", "page_id": page_id})
        file_id = res["file"]["id"]
        status, res = self.post(f"/api/pages/{page_id}/archive")
        self.assertEqual(status, 200, res)
        status, res = self.post(f"/api/v2/files/{file_id}/restore")
        self.assertEqual(status, 400, res)

    def test_archive_lock_423_via_sync_path(self):
        """ロック中は sync もアーカイブしない（復元 API の 423 は別途）。"""
        page_id = self.create_page("ロック2")
        status, res = self.post("/api/v2/files/new", {"kind": "docx", "name": "文書"})
        file_id = res["file"]["id"]
        rev = self.page_revision(page_id)
        status, res = self.post(f"/api/pages/{page_id}/blocks", {
            "blocks": [{"type": "office_file", "text": "文書",
                        "data": {"file_id": file_id}}],
            "base_revision": rev,
        })
        self.assertEqual(status, 200, res)
        with db.connect() as conn:
            conn.execute("DELETE FROM blocks WHERE page_id = ?", (page_id,))
            expires = (datetime.now().astimezone() + timedelta(minutes=30)).isoformat(
                timespec="microseconds")
            conn.execute(
                "INSERT INTO wopi_locks (file_id, lock_value, locked_by, created_at, expires_at) "
                "VALUES (?, 'l', 'u', ?, ?)", (file_id, db_http_now(), expires))
            result = office.sync_office_archive(conn)
        self.assertEqual(result["archived"], 0)
        self.assertEqual(result["skipped_locked"], 1)


class TestOfficePurge(TrashTestBase):
    """30 日の purge（dry-run・apply・境界・_pruned・ログ・監査）。"""

    def make_old_archived(self, file_id: str, days: int, minutes: int = 0) -> None:
        with db.connect() as conn:
            conn.execute(
                "UPDATE files SET archived = 1, archived_at = ? WHERE id = ?",
                (_iso(days, minutes), file_id),
            )

    def run_purge(self, apply: bool) -> subprocess.CompletedProcess:
        args = ["--days", "30", "--db", str(self.db_path), "--data", str(self.data_root),
                "--log", str(self.data_root.parent / "purge-test.log")]
        if apply:
            args.append("--apply")
        return subprocess.run(["python3", "-m", "server.purge", *args],
                              capture_output=True, text=True, cwd=str(REPO_ROOT))

    def test_dry_run_lists_and_apply_deletes(self):
        file_id = self.create_file_on_page(None, name="古い文書")
        self.make_old_archived(file_id, days=31)
        # dry-run: 対象一覧のみ・実体は残る
        proc = self.run_purge(apply=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn(file_id, proc.stdout)
        self.assertTrue((db.FILES_ROOT / file_id).is_dir())
        with db.connect() as conn:
            self.assertIsNotNone(conn.execute(
                "SELECT id FROM files WHERE id = ?", (file_id,)).fetchone())
        # apply: 実体・DB 行・監査・ログ
        proc = self.run_purge(apply=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertFalse((db.FILES_ROOT / file_id).exists())
        self.assertFalse((db.FILES_ROOT / "_pruned" / file_id).exists())
        with db.connect() as conn:
            self.assertIsNone(conn.execute(
                "SELECT id FROM files WHERE id = ?", (file_id,)).fetchone())
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) FROM file_versions WHERE file_id = ?", (file_id,)).fetchone()[0], 0)
            audit = conn.execute(
                "SELECT * FROM purge_audit WHERE file_id = ?", (file_id,)).fetchone()
        self.assertIsNotNone(audit)
        self.assertEqual(audit["name"], "古い文書")
        self.assertGreaterEqual(audit["versions"], 1)
        self.assertGreater(audit["size"], 0)
        log_path = self.data_root.parent / "purge-test.log"
        lines = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines()]
        purged = [r for r in lines if r.get("event") == "purged" and r["file_id"] == file_id]
        self.assertEqual(len(purged), 1)
        self.assertIn("purged_at", purged[0])

    def test_boundary_30_days(self):
        """境界: archived_at が cutoff とちょうど等しい（30 日ちょうど）は対象外。
        cutoff より 1 分古い（30 日超）は対象。"""
        f_exact = self.create_file_on_page(None, name="ちょうど30日")
        f_old = self.create_file_on_page(None, name="30日超")
        ts = db_http_now()
        cutoff = (datetime.fromisoformat(ts) - timedelta(days=30)).isoformat(
            timespec="microseconds")
        one_minute_older = (datetime.fromisoformat(cutoff) - timedelta(minutes=1)).isoformat(
            timespec="microseconds")
        with db.connect() as conn:
            conn.execute("UPDATE files SET archived = 1, archived_at = ? WHERE id = ?",
                         (cutoff, f_exact))
            conn.execute("UPDATE files SET archived = 1, archived_at = ? WHERE id = ?",
                         (one_minute_older, f_old))
            targets = purge.collect_targets(conn, 30, ts)
        ids = {row["id"] for row in targets["files"]}
        self.assertNotIn(f_exact, ids)
        self.assertIn(f_old, ids)

    def test_locked_file_not_purged(self):
        file_id = self.create_file_on_page(None, name="編集中")
        self.make_old_archived(file_id, days=31)
        with db.connect() as conn:
            expires = (datetime.now().astimezone() + timedelta(minutes=30)).isoformat(
                timespec="microseconds")
            conn.execute(
                "INSERT INTO wopi_locks (file_id, lock_value, locked_by, created_at, expires_at) "
                "VALUES (?, 'l', 'u', ?, ?)", (file_id, db_http_now(), expires))
            targets = purge.collect_targets(conn, 30)
        self.assertNotIn(file_id, {row["id"] for row in targets["files"]})
        proc = self.run_purge(apply=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue((db.FILES_ROOT / file_id).is_dir())  # 削除されない

    def test_pruned_version_deleted_after_30_days(self):
        """_pruned/ の退避版は退避から 30 日で実体と行を削除（文書本体は据え置き）。"""
        file_id = self.create_file_on_page(None, name="本文書")
        # MAX_VERSIONS=2 として版を保存し v1 を _pruned/ へ退避させる
        blank = (REPO_ROOT / "server" / "templates" / "blank-docx.docx").read_bytes()
        from base import multipart_body
        with mock.patch.object(office, "MAX_VERSIONS", 2):
            for i in range(2, 4):  # v2, v3 → 計 3 版 > 2 → v1 退避
                body, ctype = multipart_body({"base_version": str(i - 1)}, "file",
                                             f"v{i}.docx", blank + f"-v{i}".encode())
                status, res = self.request("POST", f"/api/v2/files/{file_id}/versions",
                                           raw_body=body, content_type=ctype)
                self.assertEqual(status, 200, res)
        pruned_entity = db.FILES_ROOT / "_pruned" / file_id / "1.docx"
        self.assertTrue(pruned_entity.is_file())
        with db.connect() as conn:
            row = conn.execute(
                "SELECT pruned_at FROM file_versions WHERE file_id = ? AND version = 1",
                (file_id,)).fetchone()
        self.assertIsNotNone(row["pruned_at"])  # 退避時刻が記録される
        # 退避を 31 日前に作り直し、文書本体は今日アーカイブ（本体は削除対象外）
        with db.connect() as conn:
            conn.execute(
                "UPDATE file_versions SET pruned_at = ? WHERE file_id = ? AND version = 1",
                (_iso(31), file_id))
            conn.execute("UPDATE files SET archived = 1, archived_at = ? WHERE id = ?",
                         (_iso(0), file_id))
        proc = self.run_purge(apply=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertFalse(pruned_entity.exists())
        with db.connect() as conn:
            self.assertIsNone(conn.execute(
                "SELECT version FROM file_versions WHERE file_id = ? AND version = 1",
                (file_id,)).fetchone())
            # 文書本体は残る（30 日未満）
            self.assertIsNotNone(conn.execute(
                "SELECT id FROM files WHERE id = ?", (file_id,)).fetchone())
        log_path = self.data_root.parent / "purge-test.log"
        lines = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines()]
        pruned_events = [r for r in lines
                         if r.get("event") == "pruned_version" and r["file_id"] == file_id]
        self.assertEqual(len(pruned_events), 1)


@unittest.skipUnless(BACKUP_SCRIPT.is_file(), "workspace-backup.sh が無い環境ではスキップ")
class TestBackupScriptPurgeGate(unittest.TestCase):
    """スクリプト側: バックアップが失敗した日は削除しない（purge は成功後のみ）。"""

    def test_backup_failure_does_not_purge(self):
        import tempfile
        with tempfile.TemporaryDirectory(prefix="ws-purge-gate-") as tmp:
            log_dir = Path(tmp) / "logs"
            log_dir.mkdir()
            env = dict(os.environ)
            env.update({
                "WORKSPACE_APP": str(Path(tmp) / "app"),   # DB の無いダミー APP → backup 失敗
                "WORKSPACE_LOG_DIR": str(log_dir),
                "WORKSPACE_BACKUP_DRY_RUN": "1",           # 試運転（本物の通知を出さない）
            })
            proc = subprocess.run(["bash", str(BACKUP_SCRIPT), "daily"],
                                  capture_output=True, text=True, env=env, timeout=60)
            self.assertNotEqual(proc.returncode, 0)
            self.assertFalse((log_dir / "workspace-purge.log").exists())


if __name__ == "__main__":
    unittest.main()