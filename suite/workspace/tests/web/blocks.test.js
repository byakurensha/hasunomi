// ブロックの serialize / convert のテスト（node --test）。
import test from "node:test";
import assert from "node:assert/strict";
import { serializeBlock, convertBlockType, createBlock, getBlockType, blockTypeMap } from "../../web/blocks/index.js";

test("全 19 種が登録されている", () => {
  const expected = [
    "text", "heading", "bold_text", "bulleted_list", "numbered_list", "checklist", "quote", "callout",
    "link_card", "image", "pdf", "gallery", "upload", "table", "divider", "page_link", "code",
    "office_file", // ファイル（Office）
    "file", // ファイル（その他・DL のみ）
  ];
  for (const type of expected) {
    assert.ok(blockTypeMap.has(type), `${type} が未登録`);
  }
  assert.equal(blockTypeMap.size, expected.length);
});

test("upload は内部 type のまま表示名が「Drive に保管」", () => {
  const upload = getBlockType("upload");
  assert.equal(upload.type, "upload"); // 互換のため内部名は変えない
  assert.equal(upload.label, "Drive に保管");
});

test("file 種は serialize/convert が従来と同じ形", () => {
  const block = { type: "file", text: "data.zip", data: { file_id: "f1", kind: "other", ext: ".zip" } };
  const serialized = serializeBlock(block);
  assert.equal(serialized.type, "file");
  assert.equal(serialized.text, "data.zip");
  assert.equal(serialized.data.ext, ".zip");
  const converted = convertBlockType(block, "text");
  assert.equal(converted.type, "text");
  assert.equal(converted.text, "data.zip");
});

test("serialize は {type, text, data} のみ（id/sort_order を出さない）", () => {
  const block = { id: "abc", sort_order: 3, type: "text", text: "本文", data: {} };
  const serialized = serializeBlock(block);
  assert.deepEqual(Object.keys(serialized).sort(), ["data", "text", "type"]);
  assert.equal(serialized.type, "text");
  assert.equal(serialized.text, "本文");
});

test("heading は level を 1/2 に正規化する", () => {
  assert.equal(serializeBlock({ type: "heading", text: "h", data: { level: 2 } }).data.level, 2);
  assert.equal(serializeBlock({ type: "heading", text: "h", data: { level: 9 } }).data.level, 1);
  assert.equal(serializeBlock({ type: "heading", text: "h", data: {} }).data.level, 1);
});

test("checklist は checked を boolean にする", () => {
  assert.equal(serializeBlock({ type: "checklist", text: "x", data: { checked: "yes" } }).data.checked, true);
  assert.equal(serializeBlock({ type: "checklist", text: "x", data: {} }).data.checked, false);
});

test("callout は style を許可一覧に丸める", () => {
  assert.equal(serializeBlock({ type: "callout", text: "x", data: { style: "warning" } }).data.style, "warning");
  assert.equal(serializeBlock({ type: "callout", text: "x", data: { style: "bogus" } }).data.style, "note");
});

test("link_card は url を保証する", () => {
  assert.equal(serializeBlock({ type: "link_card", text: "L", data: {} }).data.url, "https://");
  assert.equal(serializeBlock({ type: "link_card", text: "L", data: { url: "https://example.com" } }).data.url, "https://example.com");
});

test("text 系どうしの convert は text を引き継ぐ", () => {
  const block = { type: "text", text: "あいう", data: {} };
  const toHeading = convertBlockType(block, "heading");
  assert.equal(toHeading.type, "heading");
  assert.equal(toHeading.text, "あいう");
  assert.equal(toHeading.data.level, 1);
  const back = convertBlockType(toHeading, "bulleted_list");
  assert.equal(back.type, "bulleted_list");
  assert.equal(back.text, "あいう");
});

test("table は text 以外への変換不可（null）", () => {
  const table = { type: "table", text: "", data: { rows: [["a"]] } };
  assert.equal(convertBlockType(table, "bulleted_list"), null);
  const toText = convertBlockType(table, "text");
  assert.equal(toText.type, "text");
});

test("page_link はリンク先ページ名を text 変換に使う（ページ無いときは text）", () => {
  const converted = convertBlockType({ type: "page_link", text: "", data: { page_id: "missing" } }, "text");
  assert.equal(converted.type, "text");
  assert.equal(typeof converted.text, "string");
});

test("同一種への変換は null", () => {
  assert.equal(convertBlockType({ type: "text", text: "x", data: {} }, "text"), null);
});

test("未知の type は text として扱う（保存拒否はサーバ側・画面は落ちない）", () => {
  assert.equal(getBlockType("bogus").type, "text");
  assert.equal(serializeBlock({ type: "bogus", text: "x" }).type, "text");
});

test("createBlock は各種の初期形を作る", () => {
  assert.deepEqual(createBlock("checklist"), { type: "checklist", text: "", data: { checked: false } });
  assert.deepEqual(createBlock("callout"), { type: "callout", text: "", data: { style: "note" } });
  assert.deepEqual(createBlock("table").data.rows.length, 2);
});