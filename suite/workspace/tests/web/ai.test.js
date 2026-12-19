// AI 機能（web/ai.js・editor.js の適用）のテスト: 結果の適用と Undo・429 表示・変換ロジック。
// editor.js/ai.js は DOM を関数内でだけ使うため、node では localStorage と rAF と document をスタブする。
globalThis.localStorage = { getItem: () => null, setItem: () => {} };
globalThis.requestAnimationFrame = (fn) => fn();
globalThis.document = { querySelector: () => null };
import test from "node:test";
import assert from "node:assert/strict";
import { state } from "../../web/state.js";
import { undoStack, redoStack, undo, redo, resetHistory } from "../../web/editor.js";
import { applyAiReplace, applyAiInsertAfter } from "../../web/editor.js";
import {
  busyMessage, proofreadView, plainView, replaceSelection, pageTextOf,
  SELECTION_ACTIONS, PAGE_ACTIONS, ACTION_LABELS,
} from "../../web/ai.js";

function reset(blocks) {
  resetHistory();
  state.currentBlocks = blocks.map((b) => ({ ...b }));
  state.currentPageId = "p1";
}

test("429 の表示: retry_after 秒付きと秒なし", () => {
  assert.equal(busyMessage({ retry_after: 7 }), "混雑中・7秒後に再試行できます");
  assert.equal(busyMessage({ retry_after: 0 }), "混雑中・少し待ってから再試行してください");
  assert.equal(busyMessage(null), "混雑中・少し待ってから再試行してください");
  assert.equal(busyMessage({ retry_after: "12" }), "混雑中・12秒後に再試行できます");
});

test("proofread は修正点一覧＋修正後、他は本文のみ", () => {
  const proof = proofreadView({ fixed: "今日はいい天気です。", changes: ["きょう→今日"] });
  assert.equal(proof.text, "今日はいい天気です。");
  assert.deepEqual(proof.changes, ["きょう→今日"]);
  assert.deepEqual(proofreadView(null), { changes: [], text: "" });
  assert.deepEqual(plainView({ text: "要約です" }), { text: "要約です" });
  assert.deepEqual(plainView(null), { text: "" });
});

test("action 一覧: 選択 9・ページ 3・ラベルは全 action を持つ", () => {
  assert.equal(SELECTION_ACTIONS.length, 9);
  assert.equal(PAGE_ACTIONS.length, 3);
  for (const item of [...SELECTION_ACTIONS, ...PAGE_ACTIONS]) {
    assert.ok(ACTION_LABELS[item.action], `${item.action} のラベルが無い`);
  }
  assert.equal(ACTION_LABELS.proofread, "校正");
  assert.equal(ACTION_LABELS.summarize, "要約");
});

test("replaceSelection: 選択範囲の置換と端の Clamp", () => {
  assert.equal(replaceSelection("きょうはいいてんきです", 0, 3, "今日"), "今日はいいてんきです");
  assert.equal(replaceSelection("abcdef", 2, 4, "XY"), "abXYef");
  assert.equal(replaceSelection("abc", -5, 99, "Z"), "Z"); // 範囲外は全文置換に Clamp
  assert.equal(replaceSelection("abc", 1, 1, "X"), "aXbc"); // 空選択は挿入
});

test("pageTextOf: 空ブロックを除いて連結", () => {
  const text = pageTextOf([
    { type: "text", text: "一行目" },
    { type: "text", text: "  " },
    { type: "heading", text: "見出し" },
  ]);
  assert.equal(text, "一行目\n見出し");
  assert.equal(pageTextOf(null), "");
});

test("AI 置き換えは通常編集として Undo/Redo できる", () => {
  reset([{ id: "b1", type: "text", text: "きょうはいいてんきです", data: {} }]);
  applyAiReplace(0, "今日はいい天気です。");
  assert.equal(state.currentBlocks[0].text, "今日はいい天気です。");
  assert.equal(undoStack.length, 1);
  assert.equal(undoStack[0].kind, "text");
  assert.equal(undoStack[0].before, "きょうはいいてんきです");
  undo();
  assert.equal(state.currentBlocks[0].text, "きょうはいいてんきです");
  redo();
  assert.equal(state.currentBlocks[0].text, "今日はいい天気です。");
});

test("AI の下に挿入は Undo で消える", () => {
  reset([{ id: "b1", type: "text", text: "本文", data: {} }]);
  applyAiInsertAfter(0, { type: "text", text: "AI の要約", data: {} });
  assert.equal(state.currentBlocks.length, 2);
  assert.equal(state.currentBlocks[1].text, "AI の要約");
  assert.equal(undoStack.length, 1);
  assert.equal(undoStack[0].kind, "insert");
  undo();
  assert.equal(state.currentBlocks.length, 1);
  assert.equal(state.currentBlocks[0].text, "本文");
});

test("選択範囲の置換→Undo で元の選択前文本に戻る", () => {
  reset([{ id: "b1", type: "text", text: "きょうはいいてんきです", data: {} }]);
  const newText = replaceSelection(state.currentBlocks[0].text, 0, 3, "今日");
  applyAiReplace(0, newText);
  assert.equal(state.currentBlocks[0].text, "今日はいいてんきです");
  undo();
  assert.equal(state.currentBlocks[0].text, "きょうはいいてんきです");
});
