"""Office ゴミ箱 purge: アーカイブから 30 日以上たった文書の完全削除。

既存の日次仕組みに相乗りする: workspace-backup.sh daily（cron 2:30）が**成功した後**に呼ぶ
（削除前の状態は必ずその日のバックアップに入っている）。新しい cron は作らない。
バックアップが失敗した日はここに至らない（スクリプト側で success 時のみ実行）。

使い方:
  python3 -m server.purge --days 30            # dry-run（対象一覧のみ・削除しない・既定）
  python3 -m server.purge --days 30 --apply    # 実削除
  --db / --data / --log でパス指定可（既定は server.app と同じ Data/・ログはカレントディレクトリ）。

削除対象（編集中＝有効な WOPI ロックのある文書は対象外・ロックが外れてから）:
  1) files: archived=1 かつ archived_at が --days 日より前（境界は「以上」＝厳密には
     archived_at < cutoff）→ Data/files/<id>/（全版・プレビュー）と Data/files/_pruned/<id>/
     を丸ごと削除し、DB 行（files・file_versions・wopi_locks）を削除。
  2) file_versions で archived=1（50 版超えで _pruned/ へ退避した古い版）:
     退避（pruned_at・無い場合は created_at）から --days 日より前 → 実体と行を削除
     （単純な方＝行も削除。文書全体の purge 対象のものは dir 削除で兼ねる）。

記録: 削除ログ（既定はカレントディレクトリの workspace-purge.log・--log で変更可・
Data 外・JSON 1 行 1 件）と DB 監査（purge_audit テーブル・文書削除のみ）。
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from datetime import datetime, timedelta
from pathlib import Path

from . import db
from .http_util import now_iso

APP_ROOT = Path(__file__).resolve().parents[1]
PURGE_LOG_DEFAULT = "workspace-purge.log"


def _cutoff_iso(days: int, ts: str) -> str:
    base = datetime.fromisoformat(ts)
    return (base - timedelta(days=days)).isoformat(timespec="microseconds")


def _active_lock_ids(conn: db.sqlite3.Connection, ts: str) -> set[str]:
    return {
        str(row["file_id"])
        for row in conn.execute("SELECT file_id, expires_at FROM wopi_locks")
        if str(row["expires_at"]) > ts
    }


def collect_targets(conn: db.sqlite3.Connection, days: int, ts: str | None = None) -> dict:
    """削除対象を集める（削除しない・dry-run/apply 共通）。"""
    ts = ts or now_iso()
    cutoff = _cutoff_iso(days, ts)
    locked = _active_lock_ids(conn, ts)
    file_rows = [
        dict(row) for row in conn.execute(
            "SELECT * FROM files WHERE archived = 1 AND archived_at IS NOT NULL "
            "AND archived_at < ? ORDER BY archived_at",
            (cutoff,),
        ) if str(row["id"]) not in locked
    ]
    # _pruned の古い版（文書全体の purge 対象は dir 削除で兼ねるので除外）
    pruned_rows = [
        dict(row) for row in conn.execute(
            "SELECT fv.* FROM file_versions fv "
            "WHERE fv.archived = 1 AND COALESCE(fv.pruned_at, fv.created_at) < ? "
            "AND fv.file_id NOT IN ("
            "  SELECT id FROM files WHERE archived = 1 AND archived_at IS NOT NULL AND archived_at < ?"
            ")",
            (cutoff, cutoff),
        ) if str(row["file_id"]) not in locked
    ]
    return {"ts": ts, "days": days, "cutoff": cutoff, "files": file_rows,
            "pruned_versions": pruned_rows, "locked": sorted(locked)}


def _dir_size(path: Path) -> int:
    total = 0
    if path.is_dir():
        for item in path.rglob("*"):
            if item.is_file():
                try:
                    total += item.stat().st_size
                except OSError:
                    pass
    return total


def _log(log_path: Path, record: dict) -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with open(log_path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def purge_document(conn: db.sqlite3.Connection, row: dict, ts: str) -> dict:
    """文書 1 件を完全削除（実体 + DB 行）。監査行を返す（ログ書き込みは呼び出し側）。"""
    file_id = str(row["id"])
    versions = int(conn.execute(
        "SELECT COUNT(*) FROM file_versions WHERE file_id = ?", (file_id,)).fetchone()[0])
    main_dir = db.FILES_ROOT / file_id
    pruned_dir = db.FILES_ROOT / "_pruned" / file_id
    size = _dir_size(main_dir) + _dir_size(pruned_dir)
    for directory in (main_dir, pruned_dir):
        if directory.exists():
            if not db.contained_in(directory, db.DATA_ROOT):
                raise RuntimeError(f"削除先がデータ領域の外を指しています: {directory}")
            shutil.rmtree(directory)
    conn.execute("DELETE FROM file_versions WHERE file_id = ?", (file_id,))
    conn.execute("DELETE FROM wopi_locks WHERE file_id = ?", (file_id,))
    conn.execute("DELETE FROM files WHERE id = ?", (file_id,))
    conn.execute(
        "INSERT INTO purge_audit (file_id, name, kind, versions, size, archived_at, purged_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (file_id, row["name"], row["kind"], versions, size, row["archived_at"], ts),
    )
    return {"event": "purged", "file_id": file_id, "name": row["name"], "kind": row["kind"],
            "versions": versions, "size": size, "archived_at": row["archived_at"],
            "purged_at": ts}


def purge_pruned_version(conn: db.sqlite3.Connection, vrow: dict, ts: str) -> dict:
    """_pruned/ の退避版 1 件を削除（実体 + 行・単純な方）。"""
    file_id = str(vrow["file_id"])
    name = Path(vrow["storage_path"]).name
    entity = db.FILES_ROOT / "_pruned" / file_id / name
    size = 0
    if entity.exists():
        if not db.contained_in(entity, db.DATA_ROOT):
            raise RuntimeError(f"削除先がデータ領域の外を指しています: {entity}")
        size = entity.stat().st_size
        entity.unlink()
    conn.execute("DELETE FROM file_versions WHERE file_id = ? AND version = ?",
                 (file_id, int(vrow["version"])))
    return {"event": "pruned_version", "file_id": file_id, "version": int(vrow["version"]),
            "size": size, "pruned_at": vrow["pruned_at"] or vrow["created_at"],
            "purged_at": ts}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Office ゴミ箱 purge（既定は dry-run）")
    parser.add_argument("--days", type=int, default=30, help="アーカイブからの日数（既定 30）")
    parser.add_argument("--apply", action="store_true", help="実削除（既定は対象一覧のみ）")
    parser.add_argument("--db", default=None, help="SQLite DB のパス")
    parser.add_argument("--data", default=None, help="データディレクトリ（既定はリポジトリの Data/）")
    parser.add_argument("--log", default=PURGE_LOG_DEFAULT, help="削除ログ（Data 外）")
    args = parser.parse_args(argv)
    if args.days < 0:
        print("--days は 0 以上です。", file=sys.stderr)
        return 2
    data_root = Path(args.data) if args.data else APP_ROOT / "Data"
    db_path = Path(args.db) if args.db else data_root / "workspace.sqlite3"
    db.configure(db_path, data_root)
    log_path = Path(args.log)
    ts = now_iso()
    with db.connect() as conn:
        tables = {str(row[0]) for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        if "files" not in tables or "purge_audit" not in tables:
            print("DB が未初期化です（files / purge_audit が無い）。", file=sys.stderr)
            return 1
        targets = collect_targets(conn, args.days, ts)
        records: list[dict] = []
        if not args.apply:
            for row in targets["files"]:
                print(f"[dry-run] 削除対象: {row['id']} {row['name']}（{row['kind']}）"
                      f"アーカイブ {row['archived_at']}")
            for vrow in targets["pruned_versions"]:
                print(f"[dry-run] _pruned 版削除対象: {vrow['file_id']} 版{vrow['version']}"
                      f"（{vrow['pruned_at'] or vrow['created_at']}）")
            print(f"dry-run: 文書 {len(targets['files'])} 件・_pruned 版 "
                  f"{len(targets['pruned_versions'])} 件（days={args.days}・cutoff={targets['cutoff']}）")
            return 0
        conn.execute("BEGIN IMMEDIATE")
        for row in targets["files"]:
            records.append(purge_document(conn, row, ts))
        for vrow in targets["pruned_versions"]:
            records.append(purge_pruned_version(conn, vrow, ts))
    # ログはコミット後に書く（ロールバック済みなら書かない）
    for record in records:
        _log(log_path, record)
    print(f"purge 実行: 文書 {len(targets['files'])} 件・_pruned 版 "
          f"{len(targets['pruned_versions'])} 件を削除（days={args.days}・log={log_path}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())