// エディタのキー操作拡張のテスト（〜・node --test）。
import test from "node:test";
import assert from "node:assert/strict";
import {
  detectShortcut, shouldMergeBackward, indentDelta, clampIndent, isIndentable, isTextLike,
  caretLineInfo, blockNavigation, newlineAt, toggleWrapSelection, normalizeLinkUrl, makeLink,
  formatKey, splitContinuation, shouldSplitBlock, shouldDeleteEmptyBlock, isImeCommit,
} from "../../web/shortcuts.js";

// --- 行頭近道（新設分） ---

test("### は見出し 3（新設）", () => {
  assert.deepEqual(detectShortcut("### 小々見出し"), { type: "heading", data: { level: 3 }, remainder: "小々見出し" });
  assert.equal(detectShortcut("### ").type, "heading");
  assert.equal(detectShortcut("### ").data.level, 3);
});

test("* は箇条書き・[ ] はチェック", () => {
  assert.deepEqual(detectShortcut("* 項目"), { type: "bulleted_list", data: {}, remainder: "項目" });
  assert.deepEqual(detectShortcut("[ ] やること"), { type: "checklist", data: {}, remainder: "やること" });
});

test("--- は区切り線・``` はコード", () => {
  assert.equal(detectShortcut("---").type, "divider");
  assert.equal(detectShortcut("--- ").type, "divider");
  assert.equal(detectShortcut("```").type, "code");
  assert.equal(detectShortcut("````"), null); // 4 個は近道ではない
});

test("既存の近道は従来どおり（回帰）", () => {
  assert.equal(detectShortcut("# h").data.level, 1);
  assert.equal(detectShortcut("## h").data.level, 2);
  assert.equal(detectShortcut("- x").type, "bulleted_list");
  assert.equal(detectShortcut("1. x").type, "numbered_list");
  assert.equal(detectShortcut("[] x").type, "checklist");
  assert.equal(detectShortcut("> x").type, "quote");
  assert.equal(detectShortcut("----"), null); // 4 本ダッシュは区切りではない
});

// --- 行頭 Backspace 結合判定 ---

test("shouldMergeBackward: 行頭の Backspace のみ候補", () => {
  const ev = { key: "Backspace", isComposing: false };
  assert.equal(shouldMergeBackward(ev, "本文", 0, 0), true);   // キャレット 0・選択なし
  assert.equal(shouldMergeBackward(ev, "", 0, 0), false);       // 空は削除経路（shouldDeleteEmptyBlock）
  assert.equal(shouldMergeBackward(ev, "本文", 1, 1), false);   // 行頭でない
  assert.equal(shouldMergeBackward(ev, "本文", 0, 2), false);   // 選択あり
  assert.equal(shouldMergeBackward({ key: "Backspace", keyCode: 229 }, "本文", 0, 0), false); // IME 中
  assert.equal(shouldMergeBackward({ key: "x" }, "本文", 0, 0), false);
});

test("isTextLike / isIndentable の種判定", () => {
  assert.equal(isTextLike("text"), true);
  assert.equal(isTextLike("bulleted_list"), true);
  assert.equal(isTextLike("image"), false);
  assert.equal(isTextLike("table"), false);
  assert.equal(isIndentable("bulleted_list"), true);
  assert.equal(isIndentable("numbered_list"), true);
  assert.equal(isIndentable("checklist"), true);
  assert.equal(isIndentable("text"), false);
  assert.equal(isIndentable("code"), false);
});

// --- Tab 字下げ ---

test("indentDelta: Tab=+1・Shift+Tab=-1・IME 中は null", () => {
  assert.equal(indentDelta({ key: "Tab", isComposing: false }), 1);
  assert.equal(indentDelta({ key: "Tab", shiftKey: true, isComposing: false }), -1);
  assert.equal(indentDelta({ key: "Tab", keyCode: 229 }), null);
  assert.equal(indentDelta({ key: "Enter" }), null);
});

test("clampIndent: 0〜3 に clamp", () => {
  assert.equal(clampIndent(0), 0);
  assert.equal(clampIndent(3), 3);
  assert.equal(clampIndent(4), 3);
  assert.equal(clampIndent(-1), 0);
  assert.equal(clampIndent("2"), 2);
  assert.equal(clampIndent(undefined), 0);
  assert.equal(clampIndent(1.5), 0); // 整数以外
});

// --- 矢印のブロック間移動判定 ---

test("caretLineInfo: 行と総行数", () => {
  assert.deepEqual(caretLineInfo("abc", 0), { line: 1, total: 1 });
  assert.deepEqual(caretLineInfo("a\nb\nc", 2), { line: 2, total: 3 });
  assert.deepEqual(caretLineInfo("a\nb\nc", 4), { line: 3, total: 3 });
});

test("blockNavigation: 最初の行での ↑・最後の行での ↓ のみ", () => {
  assert.equal(blockNavigation({ key: "ArrowUp" }, "abc", 0), "prev");
  assert.equal(blockNavigation({ key: "ArrowUp" }, "a\nb", 0), "prev");
  assert.equal(blockNavigation({ key: "ArrowUp" }, "a\nb", 2), null);  // 2 行目
  assert.equal(blockNavigation({ key: "ArrowDown" }, "a\nb", 3), "next"); // 最後の行
  assert.equal(blockNavigation({ key: "ArrowDown" }, "a\nb", 1), null);  // 1 行目・総行数 2 → 移動しない
  assert.equal(blockNavigation({ key: "ArrowDown", keyCode: 229 }, "abc", 3), null); // IME 中
});

// --- Shift+Enter 改行 ---

test("newlineAt: 選択範囲を改行 1 本に置換", () => {
  assert.deepEqual(newlineAt("ab", 1, 1), { text: "a\nb", caret: 2 });
  assert.deepEqual(newlineAt("ab", 0, 2), { text: "\n", caret: 1 });
});

test("shouldSplitBlock: Shift なし Enter のみ分割（回帰）", () => {
  assert.equal(shouldSplitBlock({ key: "Enter", isComposing: false }), true);
  assert.equal(shouldSplitBlock({ key: "Enter", shiftKey: true }), false);
  assert.equal(shouldSplitBlock({ key: "Enter", keyCode: 229 }), false);
});

// --- 分割時の種継続 ---

test("splitContinuation: 番号・箇条書き・チェックの継続と空での text 復帰", () => {
  assert.deepEqual(splitContinuation("numbered_list", { indent: 1 }, "次"),
    { type: "numbered_list", data: { indent: 1 } });
  assert.deepEqual(splitContinuation("numbered_list", {}, "", true), { type: "text", data: {} }); // 空→本文
  assert.deepEqual(splitContinuation("bulleted_list", {}, "", true), { type: "text", data: {} });
  // 行末 Enter（キャレット後が空・ブロックは非空）でもリストは継続する（実機）
  assert.deepEqual(splitContinuation("numbered_list", {}, "", false), { type: "numbered_list", data: {} });
  assert.deepEqual(splitContinuation("bulleted_list", { indent: 1 }, "", false), { type: "bulleted_list", data: { indent: 1 } });
  assert.deepEqual(splitContinuation("checklist", { checked: true }, "次"),
    { type: "checklist", data: { checked: false } }); // 新規項目は未チェック
  assert.deepEqual(splitContinuation("heading", { level: 3 }, "次"), { type: "heading", data: { level: 3 } });
  assert.deepEqual(splitContinuation("text", {}, "x"), { type: "text", data: {} });
});

// --- インライン書式 ---

test("toggleWrapSelection: ** で囲む・もう一度で外す", () => {
  const wrapped = toggleWrapSelection("重要", 0, 2, "**");
  assert.equal(wrapped.text, "**重要**");
  assert.equal(wrapped.start, 2);
  assert.equal(wrapped.end, 4);
  const unwrapped = toggleWrapSelection("**重要**", 2, 4, "**");
  assert.equal(unwrapped.text, "重要");
  assert.equal(unwrapped.start, 0);
  assert.equal(unwrapped.end, 2);
});

test("toggleWrapSelection: マーカー込みの全体選択でも外す（実機）", () => {
  const r = toggleWrapSelection("**abc**", 0, 7, "**");
  assert.equal(r.text, "abc");
  assert.equal(r.start, 0);
  assert.equal(r.end, 3);
});

test("toggleWrapSelection: 選択なしではマーカー 2 本を挿入してキャレットを間に置く", () => {
  // 斜体（"*"）: 「本文**」の 2 本の * の間にキャレット → 続けて打てば *重要* になる
  const r = toggleWrapSelection("本文", 2, 2, "*");
  assert.equal(r.text, "本文**");
  assert.equal(r.start, 3);
  assert.equal(r.end, 3);
  // 太字（"**"）: 「本文****」の間のキャレット → **重要** になる
  const b = toggleWrapSelection("本文", 2, 2, "**");
  assert.equal(b.text, "本文****");
  assert.equal(b.start, 4);
  assert.equal(b.end, 4);
});

test("normalizeLinkUrl / makeLink: http(s)・mailto のみ", () => {
  assert.equal(normalizeLinkUrl("https://example.com"), "https://example.com");
  assert.equal(normalizeLinkUrl("http://例.jp/a?b=1"), "http://例.jp/a?b=1");
  assert.equal(normalizeLinkUrl("mailto:t@example.com"), "mailto:t@example.com");
  assert.equal(normalizeLinkUrl("javascript:alert(1)"), null);
  assert.equal(normalizeLinkUrl("ftp://x"), null);
  assert.equal(normalizeLinkUrl(""), null);
  const r = makeLink("例", 0, 1, "https://example.com");
  assert.equal(r.text, "[例](https://example.com)");
  const noSel = makeLink("", 0, 0, "https://example.com");
  assert.equal(noSel.text, "[https://example.com](https://example.com)");
  assert.equal(makeLink("例", 0, 1, "javascript:x"), null);
});

test("formatKey: Ctrl+B/I/K（IME 中は null）", () => {
  assert.equal(formatKey({ key: "b", ctrlKey: true }), "bold");
  assert.equal(formatKey({ key: "I", ctrlKey: true }), "italic");
  assert.equal(formatKey({ key: "k", metaKey: true }), "link");
  assert.equal(formatKey({ key: "b", keyCode: 229 }), null);
  assert.equal(formatKey({ key: "b" }), null);
});

// --- 既存動作の回帰 ---

test("shouldDeleteEmptyBlock: 空ブロック削除は従来どおり", () => {
  assert.equal(shouldDeleteEmptyBlock({ key: "Backspace" }, "", 2), true);
  assert.equal(shouldDeleteEmptyBlock({ key: "Backspace" }, "", 1), false);
  assert.equal(shouldDeleteEmptyBlock({ key: "Backspace" }, "x", 2), false);
});

test("isImeCommit: isComposing / keyCode 229", () => {
  assert.equal(isImeCommit({ isComposing: true }), true);
  assert.equal(isImeCommit({ keyCode: 229 }), true);
  assert.equal(isImeCommit({ keyCode: 13 }), false);
});