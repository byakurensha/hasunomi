// 空白クリックの挿入位置（r4・node --test）。
// ルール: 「上端がクリック Y 以下の最も下のブロック」の直後に挿入。
// editor.js は DOM を関数内でだけ使うため、node では最小スタブを置く。
globalThis.localStorage = { getItem: () => null, setItem: () => {} };
globalThis.requestAnimationFrame = (fn) => fn();
globalThis.document = { querySelector: () => null };
import test from "node:test";
import assert from "node:assert/strict";
import { insertIndexFromRects } from "../../web/editor.js";

// 上端 0/32/64・高さ 28 の 3 ブロック（下端 28/60/92・すき間 4px）
const rects = [
  { top: 0, height: 28 },
  { top: 32, height: 28 },
  { top: 64, height: 28 },
];

test("ブロックがないとき 0（末尾）", () => {
  assert.equal(insertIndexFromRects(500, []), 0);
});

test("下端の余白のクリックは末尾に挿入", () => {
  assert.equal(insertIndexFromRects(500, rects), 3);
  assert.equal(insertIndexFromRects(93, rects), 3); // 最後のブロックのすぐ下
  assert.equal(insertIndexFromRects(92, rects), 3); // 最後のブロックの下端ちょうど
});

test("ブロックのすぐ下のすき間クリックは「そのブロックの直後」", () => {
  assert.equal(insertIndexFromRects(30, rects), 1); // 0 番目の下（すき間 28..32）
  assert.equal(insertIndexFromRects(31, rects), 1); // サブピクセルでも上のブロックの後
  assert.equal(insertIndexFromRects(61, rects), 2); // 1 番目の下（すき間 60..64）
});

test("背の高いブロック（表）のすぐ下でも直後に挿入", () => {
  // 高さ 100（100..200）と高さ 28（204..232）
  const tall = [{ top: 100, height: 100 }, { top: 204, height: 28 }];
  assert.equal(insertIndexFromRects(202, tall), 1); // 表の下のすき間 → 表の直後
  assert.equal(insertIndexFromRects(233, tall), 2); // 2 番目の下 → 末尾
});

test("最初のブロックの上端より上は先頭に挿入", () => {
  assert.equal(insertIndexFromRects(-10, rects), 0);
  assert.equal(insertIndexFromRects(0, rects), 1); // 上端ちょうどは 0 番目の後
});

test("ブロック範囲内の Y（右側余白のクリック等高さ）は該当ブロックの後", () => {
  // T2: 最後のブロックの中央の高さでクリック → 末尾に挿入
  assert.equal(insertIndexFromRects(78, rects), 3); // 2 番目（64..92）の中央
  assert.equal(insertIndexFromRects(14, rects), 1); // 0 番目（0..28）の中央
});