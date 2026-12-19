// 共通「Drive に保管」の純粋ロジックのテスト（node --test・DOM なし）。
// 実保存は行わない（モックのみ・実保存は未試験を報告）。
import test from "node:test";
import assert from "node:assert/strict";
import {
  pickDriveKey, driveNameOf, buildDriveRecord, formatDriveSaved, runDriveSave,
} from "../../web/drive-store.js";

test("pickDriveKey は先頭ドライブのキー（無ければ空）", () => {
  assert.equal(pickDriveKey([{ key: "01_BYAKURENSHA", name: "サンプル寺院" }]), "01_BYAKURENSHA");
  assert.equal(pickDriveKey([{ name: "only-name" }]), "only-name");
  assert.equal(pickDriveKey([]), "");
  assert.equal(pickDriveKey(null), "");
});

test("driveNameOf はキー对应的 name を返す（無ければキー）", () => {
  const drives = [{ key: "a", name: "A ドライブ" }, { key: "b", name: "B ドライブ" }];
  assert.equal(driveNameOf(drives, "b"), "B ドライブ");
  assert.equal(driveNameOf(drives, "missing"), "missing");
});

test("buildDriveRecord は save 応答を記録形にする（fallback 補完）", () => {
  const record = buildDriveRecord(
    { drive_key: "01_BYAKURENSHA", drive_name: "サンプル寺院", filename: "261216サンプル寺院_議事.txt", web_view_link: "https://drive.google.com/file/x" },
    { drive_key: "01_BYAKURENSHA", drive_name: "サンプル寺院", filename: "fallback" },
  );
  assert.equal(record.drive_key, "01_BYAKURENSHA");
  assert.equal(record.filename, "261216サンプル寺院_議事.txt");
  assert.equal(record.url, "https://drive.google.com/file/x");
  const empty = buildDriveRecord({}, { drive_key: "k", drive_name: "n", filename: "f" });
  assert.equal(empty.drive_key, "k");
  assert.equal(empty.filename, "f");
  assert.equal(empty.url, "");
});

test("formatDriveSaved は「Drive に保管済み（日時・保管先）」の文を作る", () => {
  const line = formatDriveSaved({ at: "2026-12-16T09:00:00+09:00", name: "サンプル寺院", key: "01_BYAKURENSHA" });
  assert.equal(line, "Drive に保管済み（2026-12-16 09:00・サンプル寺院）");
  assert.equal(formatDriveSaved({ at: "2026-12-16T09:00:00Z", key: "00_COMMON" }),
    "Drive に保管済み（2026-12-16 09:00・00_COMMON）");
  assert.equal(formatDriveSaved(null), "Drive に保管済み（）");
});

test("runDriveSave は suggest→確認→save の順で動く（モック・実保存なし）", async () => {
  const calls = [];
  const deps = {
    drives: async () => { calls.push("drives"); return { drives: [{ key: "00_COMMON", name: "共通" }] }; },
    suggest: async (file, driveKey) => {
      calls.push(`suggest:${driveKey}:${file.name}`);
      return { upload_id: "u1", suggested_name: "261216_test_メモ.txt", drive_name: "共通" };
    },
    save: async (uploadId, driveKey, filename) => {
      calls.push(`save:${uploadId}:${driveKey}:${filename}`);
      return { ok: true, drive_key: driveKey, drive_name: "共通", filename, web_view_link: "https://drive.google.com/file/u1" };
    },
  };
  const record = await runDriveSave(new File(["x"], "メモ.txt"), {
    ...deps,
    confirm: async (proposal) => { calls.push(`confirm:${proposal.filename}`); return true; },
  });
  assert.deepEqual(calls, [
    "drives",
    "suggest:00_COMMON:メモ.txt",
    "confirm:261216_test_メモ.txt",
    "save:u1:00_COMMON:261216_test_メモ.txt",
  ]);
  assert.equal(record.drive_key, "00_COMMON");
  assert.equal(record.url, "https://drive.google.com/file/u1");
});

test("runDriveSave は確認でキャンセルされたら null（保存しない）", async () => {
  let saved = false;
  const record = await runDriveSave(new File(["x"], "a.txt"), {
    drives: async () => ({ drives: [{ key: "k", name: "n" }] }),
    suggest: async () => ({ upload_id: "u1", suggested_name: "a.txt" }),
    save: async () => { saved = true; return { ok: true }; },
    confirm: async () => false,
  });
  assert.equal(record, null);
  assert.equal(saved, false);
});

test("runDriveSave は suggest 失敗・save 失敗・ドライブ不在で Error", async () => {
  await assert.rejects(
    () => runDriveSave(new File(["x"], "a.txt"), { drives: async () => ({ drives: [] }) }),
    /共有ドライブが選べません/,
  );
  await assert.rejects(
    () => runDriveSave(new File(["x"], "a.txt"), {
      drives: async () => ({ drives: [{ key: "k" }] }),
      suggest: async () => ({ error: "suggest 失敗" }),
    }),
    /suggest 失敗/,
  );
  await assert.rejects(
    () => runDriveSave(new File(["x"], "a.txt"), {
      drives: async () => ({ drives: [{ key: "k" }] }),
      suggest: async () => ({ upload_id: "u1" }),
      save: async () => ({ ok: false, error: "save 失敗" }),
    }),
    /save 失敗/,
  );
});