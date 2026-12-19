// 編集 Undoのテスト: 1 秒まとめ・undo/redo・編集→構造の順戻し。
// editor.js は DOM を関数内でだけ使うため、node では localStorage と rAF をスタブする。
globalThis.localStorage = { getItem: () => null, setItem: () => {} };
globalThis.requestAnimationFrame = (fn) => fn();
globalThis.document = { querySelector: () => null };
import test from "node:test";
import assert from "node:assert/strict";
import { state } from "../../web/state.js";
import { undoStack, redoStack, undo, redo, resetHistory,
         beginTextSession, touchTextSession, flushTextSession } from "../../web/editor.js";

function reset(blocks) {
  resetHistory();
  state.currentBlocks = blocks.map((b) => ({ ...b }));
  state.currentPageId = "p1";
}

test("入力は 1 秒止まって 1 手（同一ブロックはまとめられる）", () => {
  reset([{ id: "b1", type: "text", text: "a", data: {} }]);
  const block = state.currentBlocks[0];
  beginTextSession(block, 0);
  block.text = "ab"; touchTextSession(block, 0);
  block.text = "abc"; touchTextSession(block, 0);
  flushTextSession();
  assert.equal(undoStack.length, 1);
  assert.equal(undoStack[0].kind, "text");
  assert.equal(undoStack[0].before, "a");
  assert.equal(undoStack[0].after, "abc");
});

test("編集の Undo/Redo（ブロックは消えない）", () => {
  reset([{ id: "b1", type: "text", text: "a", data: {} }]);
  const block = state.currentBlocks[0];
  beginTextSession(block, 0);
  block.text = "abc"; touchTextSession(block, 0);
  flushTextSession();
  undo();
  assert.equal(state.currentBlocks.length, 1);
  assert.equal(state.currentBlocks[0].text, "a");
  redo();
  assert.equal(state.currentBlocks[0].text, "abc");
});

test("id 未定義の複数ブロックでも正しいブロックだけ戻る", () => {
  reset([{ type: "text", text: "a", data: {} }, { type: "text", text: "b", data: {} }]);
  const block = state.currentBlocks[1];
  beginTextSession(block, 1);
  block.text = "bx"; touchTextSession(block, 1);
  flushTextSession();
  undo();
  assert.equal(state.currentBlocks[0].text, "a");
  assert.equal(state.currentBlocks[1].text, "b");
});

test("編集→構造の順にunde redo で戻る（編集後の Ctrl+Z でブロックが消えない）", () => {
  reset([{ id: "b1", type: "text", text: "a", data: {} },
         { id: "b2", type: "text", text: "b", data: {} }]);
  const block = state.currentBlocks[0];
  beginTextSession(block, 0);
  block.text = "ax"; touchTextSession(block, 0);
  flushTextSession(); // 編集の手を積む
  // 構造操作（削除）が後に来た場合と同じ順序になることを再現
  undoStack.push({ kind: "delete", index: 1, block: { ...state.currentBlocks[1] } });
  state.currentBlocks.splice(1, 1);
  undo(); // 構造の削除を戻す
  assert.equal(state.currentBlocks.length, 2);
  undo(); // 編集を戻す
  assert.equal(state.currentBlocks[0].text, "a");
  redo(); redo(); // 編集の redo→削除の redo（削除が再度適用され 1 塊に戻る）
  assert.equal(state.currentBlocks.length, 1);
  assert.equal(state.currentBlocks[0].text, "ax");
});
