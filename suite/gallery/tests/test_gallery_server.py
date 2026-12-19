"""gallery_server のテスト（MIT）。一時ディレクトリ・一時サーバのみ使用。実データ不使用。"""
import json
import sqlite3
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from http.server import ThreadingHTTPServer
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP_DIR))
import gallery_server as app


class GalleryServerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        app.APP_ROOT = root
        app.DATA_ROOT = root / "data"
        app.ASSET_ROOT = app.DATA_ROOT / "assets"
        app.INBOX_ROOT = app.DATA_ROOT / "inbox"
        app.IMPORTED_ROOT = app.DATA_ROOT / "imported"
        app.BACKUP_ROOT = app.DATA_ROOT / "backups"
        app.RUN_ROOT = app.DATA_ROOT / "run"
        app.DB_PATH = app.DATA_ROOT / "photo_gallery.sqlite3"
        app.ACCESS_LOG = app.RUN_ROOT / "share_access.jsonl"
        app.init_db()

    def tearDown(self):
        self.tmp.cleanup()

    def write_html(self, rows, sub="g1"):
        folder = app.APP_ROOT / "src" / sub
        folder.mkdir(parents=True, exist_ok=True)
        text = "<script>\nconst rows = " + json.dumps(rows, ensure_ascii=False) + ";\n</script>\n"
        path = folder / "index.html"
        path.write_text(text, encoding="utf-8")
        return path, folder

    def make_image(self, *parts):
        path = app.APP_ROOT / "src" / Path(*parts)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"\xff\xd8\xff\xe0fakejpg")
        return path

    def test_import_html_rejects_path_outside_source(self):
        self.make_image("g1", "img", "ok.jpg")
        self.make_image("outside.jpg")
        path, _ = self.write_html([
            {"filename": "a", "image_src": "img/../../outside.jpg", "thumb_src": ""},
        ])
        with self.assertRaises(ValueError) as ctx:
            app.import_gallery_html(path, "t1")
        self.assertIn("元フォルダ", str(ctx.exception))
        path2, _ = self.write_html([
            {"filename": "a", "image_src": "/etc/passwd", "thumb_src": ""},
        ], sub="g2")
        with self.assertRaises(ValueError):
            app.import_gallery_html(path2, "t2")

    def test_import_html_rejects_non_image_extension(self):
        notes = app.APP_ROOT / "src" / "g1" / "notes.txt"
        notes.parent.mkdir(parents=True, exist_ok=True)
        notes.write_text("x")
        path, _ = self.write_html([{"filename": "a", "image_src": "notes.txt", "thumb_src": ""}])
        with self.assertRaises(ValueError) as ctx:
            app.import_gallery_html(path, "t1")
        self.assertIn("画像ファイル", str(ctx.exception))

    def test_import_html_uniquifies_colliding_names(self):
        self.make_image("g1", "a", "001.jpg")
        self.make_image("g1", "b", "001.jpg")
        path, _ = self.write_html([
            {"filename": "a", "image_src": "a/001.jpg", "thumb_src": ""},
            {"filename": "b", "image_src": "b/001.jpg", "thumb_src": ""},
        ])
        result = app.import_gallery_html(path, "t1")
        self.assertEqual(result["photo_count"], 2)
        with app.connect() as conn:
            names = {row["original_name"] for row in conn.execute(
                "SELECT original_name FROM photos WHERE gallery_id = ?", (result["gallery_id"],))}
        self.assertIn("001.jpg", names)
        self.assertIn("0002_001.jpg", names)
        folder = app.ASSET_ROOT / result["gallery_id"] / "original"
        self.assertTrue((folder / "001.jpg").exists())
        self.assertTrue((folder / "0002_001.jpg").exists())

    def test_import_html_reports_missing_images(self):
        self.make_image("g1", "a", "001.jpg")
        path, _ = self.write_html([
            {"filename": "a", "image_src": "a/001.jpg", "thumb_src": ""},
            {"filename": "b", "image_src": "b/gone.jpg", "thumb_src": ""},
        ])
        result = app.import_gallery_html(path, "t1")
        self.assertEqual(result["photo_count"], 1)
        self.assertEqual(len(result["missing"]), 1)
        self.assertIn("gone.jpg", result["missing"][0])

    def test_backup_db_unique_target_and_valid(self):
        first = app.backup_db("t")
        second = app.backup_db("t")
        self.assertTrue(first)
        self.assertNotEqual(first, second)
        for target in (first, second):
            conn = sqlite3.connect(target)
            try:
                conn.execute("SELECT count(*) FROM galleries").fetchone()
            finally:
                conn.close()

    def test_share_record_naive_expiry(self):
        now = datetime.now().astimezone()
        naive_future = (now + timedelta(days=1)).replace(tzinfo=None).isoformat(timespec="seconds")
        naive_past = (now - timedelta(days=1)).replace(tzinfo=None).isoformat(timespec="seconds")
        with app.connect() as conn:
            for gid, expires in [("gA", naive_future), ("gB", naive_past)]:
                conn.execute("INSERT INTO galleries(id,title,created_at,updated_at) VALUES (?,?,?,?)",
                            (gid, gid, now.isoformat(), now.isoformat()))
                conn.execute("INSERT INTO shares(gallery_id,token,enabled,expires_at,created_at,updated_at) VALUES (?,?,?,?,?,?)",
                            (gid, gid + "tok", 1, expires, now.isoformat(), now.isoformat()))
        with app.connect() as conn:
            self.assertIsNotNone(app.share_record(conn, "gAtok"))
            self.assertIsNone(app.share_record(conn, "gBtok"))

    def test_asset_path_unicode_filename(self):
        folder = app.ASSET_ROOT / "tg" / "original"
        folder.mkdir(parents=True)
        name = "写真 one.jpg"
        (folder / name).write_bytes(b"img")
        self.assertEqual(app.asset_path("tg", "original", name), folder / name)

    def test_heic_collision(self):
        from unittest.mock import patch
        folder = app.INBOX_ROOT / "sample"
        folder.mkdir()
        for name in ("a.jpg", "a.heic", "a_2.jpg", "a.heif"):
            (folder / name).write_bytes(name.encode())
        def copy(src, dst):
            dst.write_bytes(src.read_bytes())
        with patch.object(app, "copy_or_convert_image", copy), patch.object(app, "create_thumb", copy):
            result = app.import_image_folder(folder, "test")
        root = app.gallery_asset_dir(result["gallery_id"]) / "original"
        self.assertEqual(len(list(root.iterdir())), 4)
        self.assertEqual((root / "a.jpg").read_bytes(), b"a.jpg")
        self.assertEqual({f.read_bytes() for f in root.iterdir()}, {b"a.heic", b"a.heif", b"a.jpg", b"a_2.jpg"})

    def test_share_update_persists_and_commits(self):
        with app.connect() as conn:
            conn.execute("INSERT INTO galleries(id,title,created_at,updated_at) VALUES ('tg','T','2026-01-01','2026-01-01')")
            conn.execute("INSERT INTO shares(gallery_id,token,enabled,expires_at,created_at,updated_at) VALUES ('tg','tok-orig',1,'','2026-01-01','2026-01-01')")
        server = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            payload = json.dumps({"gallery_id": "tg", "share_version": app.share_version("tg", "2026-01-01"), "enabled": False, "regenerate": True}).encode()
            request = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/share-update", data=payload,
                headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(request) as response:
                result = json.loads(response.read().decode())
            self.assertTrue(result["ok"])
            new_token = result["share_url"].split("/")[-2]
            self.assertNotEqual(new_token, "tok-orig")
            for version in (None, app.share_version("tg", "2026-01-01"), app.share_version("other", "2026-01-01")):
                stale = json.dumps({"gallery_id": "tg", "enabled": True, "share_version": version}).encode()
                with self.assertRaises(urllib.error.HTTPError) as err:
                    urllib.request.urlopen(urllib.request.Request(request.full_url, data=stale, headers=request.headers))
                self.assertEqual(err.exception.code, 409)
            with app.connect() as conn:
                self.assertEqual(conn.execute("SELECT enabled FROM shares WHERE gallery_id='tg'").fetchone()[0], 0)
            with self.assertRaises(urllib.error.HTTPError):
                urllib.request.urlopen(f"http://127.0.0.1:{port}/share/tok-orig/")
        finally:
            server.shutdown()

    def test_health_endpoint(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health") as response:
                result = json.loads(response.read().decode())
            self.assertTrue(result["ok"])
            self.assertEqual(result["service"], "gallery")
            self.assertEqual(result["galleries"], 0)
        finally:
            server.shutdown()


if __name__ == "__main__":
    unittest.main()