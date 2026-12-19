"""手動実行用。書き込み先はServerTestCaseの一時DBのみ。"""
from pathlib import Path
import sys
import subprocess
sys.path.insert(0, str(Path(__file__).resolve().parent / "server"))
from base import ServerTestCase, db

if __name__ == "__main__":
    t = ServerTestCase()
    t.setUp()
    try:
        db.configure(t.db_path, t.data_root, Path("web").resolve())
        pid = t.create_page("会計")
        t.save_blocks(pid, [{"type":"text","text":s} for s in [("例会" if i%12==0 else "記録")+str(i) for i in range(64)]], t.page_revision(pid))
        subprocess.run(["node", "tests/workspace_polish.cjs", str(t.port), pid], check=True, timeout=60)
    finally:
        t.tearDown()
