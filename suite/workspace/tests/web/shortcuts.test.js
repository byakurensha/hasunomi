// 入力の近道とキー操作判定のテスト（node --test）。
import test from "node:test";
import assert from "node:assert/strict";
import {
  detectShortcut, shouldSplitBlock, splitAtCaret, shouldDeleteEmptyBlock,
  shouldOpenSlashMenu, isImeCommit, undoKey,
} from "../../web/shortcuts.js";

test("行頭プレフィックスの判定", () => {
  assert.deepEqual(detectShortcut("# 見出し"), { type: "heading", data: { level: 1 }, remainder: "見出し" });
  assert.deepEqual(detectShortcut("## 小見出し"), { type: "heading", data: { level: 2 }, remainder: "小見出し" });
  assert.deepEqual(detectShortcut("- 項目"), { type: "bulleted_list", data: {}, remainder: "項目" });
  assert.deepEqual(detectShortcut("1. 最初"), { type: "numbered_list", data: {}, remainder: "最初" });
  assert.deepEqual(detectShortcut("12. .twelve"), { type: "numbered_list", data: {}, remainder: ".twelve" });
  assert.deepEqual(detectShortcut("[] やること"), { type: "checklist", data: {}, remainder: "やること" });
  assert.deepEqual(detectShortcut("> 引用"), { type: "quote", data: {}, remainder: "引用" });
});

test("プレフィックスだけ（打ち終えた瞬間）も変換対象", () => {
  assert.equal(detectShortcut("- ").type, "bulleted_list");
  assert.equal(detectShortcut("# ").type, "heading");
  assert.equal(detectShortcut("[] ").type, "checklist");
});

test("プレフィックスに該当しない文本は null（IME 中の仮名なども含めて誤発動しない）", () => {
  assert.equal(detectShortcut("#"), null);          // スペース未入力
  assert.equal(detectShortcut("あ # い"), null);    // 行頭でない
  assert.equal(detectShortcut("-だ"), null);
  assert.equal(detectShortcut(""), null);
  assert.equal(detectShortcut(null), null);
});

test("Enter 分割: IME 変換確定（isComposing / keyCode 229）では分割しない", () => {
  assert.equal(shouldSplitBlock({ key: "Enter", shiftKey: false, isComposing: false }), true);
  assert.equal(shouldSplitBlock({ key: "Enter", shiftKey: false, isComposing: true }), false);
  assert.equal(shouldSplitBlock({ key: "Enter", shiftKey: false, keyCode: 229 }), false);
  assert.equal(shouldSplitBlock({ key: "Enter", shiftKey: true }), false); // Shift+Enter はブロック内改行
  assert.equal(shouldSplitBlock({ key: "a" }), false);
});

test("分割時の本文切り出し（caret 前後・先頭末尾の改行除去）", () => {
  assert.deepEqual(splitAtCaret("ab|cd".replace("|", ""), 2, 2), { before: "ab", after: "cd" });
  assert.deepEqual(splitAtCaret("ab\ncd", 2, 3), { before: "ab", after: "cd" });
  assert.deepEqual(splitAtCaret("", 0, 0), { before: "", after: "" });
});

test("空ブロックの Backspace 削除（1 個以上のときだけ）", () => {
  assert.equal(shouldDeleteEmptyBlock({ key: "Backspace" }, "", 2), true);
  assert.equal(shouldDeleteEmptyBlock({ key: "Backspace" }, "", 1), false); // 最後の 1 個は残す
  assert.equal(shouldDeleteEmptyBlock({ key: "Backspace" }, "x", 2), false);
  assert.equal(shouldDeleteEmptyBlock({ key: "Enter" }, "", 2), false);
});

test("/ メニューは行頭の / のみ・IME 変換中は開かない", () => {
  assert.equal(shouldOpenSlashMenu({ key: "/" }, "/"), true);
  assert.equal(shouldOpenSlashMenu({ key: "/", isComposing: true }, "/"), false);
  assert.equal(shouldOpenSlashMenu({ key: "/", keyCode: 229 }, "/"), false);
  assert.equal(shouldOpenSlashMenu({ key: "/" }, "a/"), false);
  assert.equal(shouldOpenSlashMenu({ key: "a" }, "/"), false);
});

test("Undo/Redo キー（Ctrl/Cmd+Z・Shift+Z・Y）", () => {
  assert.equal(undoKey({ key: "z", ctrlKey: true }), "undo");
  assert.equal(undoKey({ key: "Z", ctrlKey: true, shiftKey: true }), "redo");
  assert.equal(undoKey({ key: "z", metaKey: true }), "undo");
  assert.equal(undoKey({ key: "y", ctrlKey: true }), "redo");
  assert.equal(undoKey({ key: "z" }), null); // 修飾なしでは発動しない
});

test("IME 判定ヘルパ", () => {
  assert.equal(isImeCommit({ isComposing: true }), true);
  assert.equal(isImeCommit({ keyCode: 229 }), true);
  assert.equal(isImeCommit({ isComposing: false, keyCode: 13 }), false);
});