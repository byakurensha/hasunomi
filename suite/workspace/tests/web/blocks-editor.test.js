// ブロック側の保存形式テスト（字下げ 見出し3）。
import test from "node:test";
import assert from "node:assert/strict";
import { serializeBlock, getBlockType, createBlock } from "../../web/blocks/index.js";
import { clampIndent } from "../../web/shortcuts.js";

test("見出し 3 が serialize に残る（新設）", () => {
  const block = { type: "heading", text: "小見出し", data: { level: 3 } };
  const serialized = serializeBlock(block);
  assert.equal(serialized.data.level, 3);
  // 不正な level は 1 に正規化（従来動作）
  assert.equal(serializeBlock({ type: "heading", text: "", data: { level: 9 } }).data.level, 1);
  assert.equal(serializeBlock({ type: "heading", text: "", data: {} }).data.level, 1);
});

test("createBlock('heading') は level を引き継ぐ", () => {
  assert.equal(createBlock("heading").data.level, 1);
  assert.equal(getBlockType("heading").create(3).data.level, 3);
});

test("字下げ data.indent が serialize に残る", () => {
  assert.equal(serializeBlock({ type: "bulleted_list", text: "a", data: { indent: 2 } }).data.indent, 2);
  assert.equal(serializeBlock({ type: "numbered_list", text: "a", data: { indent: 1 } }).data.indent, 1);
  assert.equal(serializeBlock({ type: "checklist", text: "a", data: { checked: true, indent: 3 } }).data.indent, 3);
  // checklist は checked も従来どおり残る
  const checked = serializeBlock({ type: "checklist", text: "a", data: { checked: true } });
  assert.equal(checked.data.checked, true);
  assert.equal(checked.data.indent, undefined); // 0 段では書かない
});

test("箇条書きの表示マーカーは字下げ段で変わる（種定義の契約）", () => {
  // render は DOM が要るため、マーカー選定の材料である indent の clamp 動作を確認する。
  assert.equal(clampIndent(0), 0); // •
  assert.equal(clampIndent(1), 1); // ◦
  assert.equal(clampIndent(2), 2); // ▪
  assert.equal(clampIndent(9), 3); // ▪（clamp 後）
});

test("コード種は serialize が従来どおり（データ形式は変えない）", () => {
  const serialized = serializeBlock({ type: "code", text: "a\nb", data: {} });
  assert.equal(serialized.text, "a\nb");
  assert.equal(serialized.type, "code");
});