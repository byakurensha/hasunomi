// / メニューの絞り込みテスト（node --test）。
import test from "node:test";
import assert from "node:assert/strict";
import { filterSlashItems, SLASH_ALIASES } from "../../web/slash.js";

const types = (query) => filterSlashItems(query).map((item) => item.type);

test("空クエリは全項目（回帰）", () => {
  assert.ok(filterSlashItems("").length >= 15);
  assert.ok(types("").includes("text"));
  assert.ok(types("").includes("ai_draft"));
});

test("別名 h1 / 見出し1 / heading で見出し（ユーザー報告の本体）", () => {
  assert.deepEqual(types("h1"), ["heading"]);
  assert.deepEqual(types("見出し1"), ["heading"]);
  // 第2巡: 「heading」は level 付き見出しすべて（heading_2/heading_3 の type 部分一致）。
  assert.deepEqual(types("heading"), ["heading", "heading_2", "heading_3"]);
  assert.deepEqual(types("H1"), ["heading"]); // 大文字小文字を区別しない
  assert.deepEqual(types("見出し"), ["heading", "heading_2", "heading_3"]); // ラベル部分一致
});

test("見出し 2・見出し 3 の別名（第2巡・Q: /h2 /h3・見出し2・見出し3）", () => {
  assert.deepEqual(types("h2"), ["heading_2"]);
  assert.deepEqual(types("h3"), ["heading_3"]);
  assert.deepEqual(types("H2"), ["heading_2"]);
  assert.deepEqual(types("見出し2"), ["heading_2"]);
  assert.deepEqual(types("見出し3"), ["heading_3"]);
  assert.deepEqual(types("heading2"), ["heading_2"]);
  assert.deepEqual(types("heading3"), ["heading_3"]);
  // メニューに項目があること（表示順: 見出しの直後）
  const all = types("");
  assert.ok(all.includes("heading_2") && all.includes("heading_3"));
  assert.equal(all.indexOf("heading_2"), all.indexOf("heading") + 1);
  assert.equal(all.indexOf("heading_3"), all.indexOf("heading") + 2);
});

test("別名 bullet / todo / チェック", () => {
  assert.deepEqual(types("bullet"), ["bulleted_list"]);
  assert.deepEqual(types("箇条書き"), ["bulleted_list"]);
  assert.deepEqual(types("todo"), ["checklist"]);
  assert.deepEqual(types("チェック"), ["checklist"]);
  assert.deepEqual(types("todo").length, 1);
});

test("type 部分一致・ラベル部分一致も絞り込む", () => {
  assert.ok(types("code").includes("code"));
  assert.ok(types("コード").includes("code"));
  assert.ok(types("table").includes("table"));
  assert.ok(types("表").includes("table"));
  assert.ok(types("pdf").includes("pdf"));
  assert.ok(types("office").length >= 3); // office_add・office_new_docx/xlsx/pptx（type 部分一致）
});

test("番号リスト・区切り・画像・ページリンク・Drive に保管", () => {
  assert.deepEqual(types("number"), ["numbered_list"]);
  assert.deepEqual(types("番号"), ["numbered_list"]);
  assert.deepEqual(types("divider"), ["divider"]);
  assert.deepEqual(types("区切り"), ["divider"]);
  assert.deepEqual(types("image"), ["image"]);
  assert.deepEqual(types("画像"), ["image"]);
  assert.deepEqual(types("page"), ["page_link"]);
  assert.deepEqual(types("ページ"), ["page_link"]);
  assert.ok(types("drive").includes("upload"));
  assert.ok(types("保管").includes("upload"));
});

test("Office・ファイル・AI 項目の別名", () => {
  assert.deepEqual(types("docx"), ["office_new_docx"]);
  assert.deepEqual(types("文書"), ["office_new_docx"]);
  assert.deepEqual(types("xlsx"), ["office_new_xlsx"]);
  assert.deepEqual(types("ファイルを追加").length >= 1, true);
  assert.deepEqual(types("ai"), ["ai_draft"]);
});

test("該当なしは空配列（「該当なし」表示の判定材料）", () => {
  assert.deepEqual(types("zzznothing"), []);
  assert.deepEqual(types("存在しない種類"), []);
});

test("別名表の全項目に定義があり、重複なし（テストの自己検査）", () => {
  for (const [type, aliases] of Object.entries(SLASH_ALIASES)) {
    assert.ok(Array.isArray(aliases) && aliases.length > 0, `${type} の別名がない`);
    const lower = aliases.map((a) => a.toLowerCase());
    assert.equal(new Set(lower).size, lower.length, `${type} に重複別名`);
  }
});