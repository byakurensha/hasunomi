// インライン書式の表示用変換テスト（node --test）。
// 保存される本文は記号のまま。ここでは表示時（フォーカスが外れているとき）の整形のみをテストする。
import test from "node:test";
import assert from "node:assert/strict";
import { renderInlineMarkdown, containsInlineMarkdown, renderPlainHtml } from "../../web/blocks/helpers.js";

test("**太字**・*斜体*・`コード`・[文字](URL) を整形する", () => {
  assert.equal(renderInlineMarkdown("**太字**"), "<strong>太字</strong>");
  assert.equal(renderInlineMarkdown("*斜体*"), "<em>斜体</em>");
  assert.equal(renderInlineMarkdown("`コード`"), "<code>コード</code>");
  assert.equal(renderInlineMarkdown("[example](https://example.com)"),
    '<a href="https://example.com" rel="noopener" target="_blank">example</a>');
  assert.equal(renderInlineMarkdown("[mail](mailto:t@example.com)"),
    '<a href="mailto:t@example.com" rel="noopener" target="_blank">mail</a>');
});

test("HTML エスケープを必ず通す（XSS 対策）", () => {
  assert.equal(renderInlineMarkdown("**<img src=x onerror=alert(1)>**"),
    "<strong>&lt;img src=x onerror=alert(1)&gt;</strong>");
  assert.equal(renderInlineMarkdown("<script>alert(1)</script>"),
    "&lt;script&gt;alert(1)&lt;/script&gt;");
});

test("リンクは http(s)/mailto のみ。他スキームは整形しない", () => {
  assert.equal(renderInlineMarkdown("[x](javascript:alert(1))"), "[x](javascript:alert(1))");
  assert.equal(renderInlineMarkdown("[x](ftp://a)"), "[x](ftp://a)");
  assert.equal(renderInlineMarkdown("[x](data:text/html,<script>)"), "[x](data:text/html,&lt;script&gt;)");
  // URL に空白や引用符を含むものもリンクにしない
  assert.equal(renderInlineMarkdown("[x](https://e.com/a b)"), "[x](https://e.com/a b)");
  assert.equal(renderInlineMarkdown('[x](https://e.com/"q")'), '[x](https://e.com/&quot;q&quot;)');
});

test("日本語中の * 誤判定を避ける（単語境界規則）", () => {
  // 乗算: 英数字に挟まれた * は強調しない
  assert.equal(renderInlineMarkdown("3*4*5"), "3*4*5");
  // CJK 表意文字に挟まれた単一 * は強調しない（誤判定回避）
  assert.equal(renderInlineMarkdown("重要*点*確認"), "重要*点*確認");
  // 空白・句読点・文字列端では成立する
  assert.equal(renderInlineMarkdown("*斜体* です"), "<em>斜体</em> です");
  assert.equal(renderInlineMarkdown("あ *bold* い"), "あ <em>bold</em> い");
  assert.equal(renderInlineMarkdown("**太字**、次"), "<strong>太字</strong>、次"); // 「、」は境界（CJK 句読点）
  assert.equal(renderInlineMarkdown("（**補足**）"), "（<strong>補足</strong>）");
  // 太字（**）は日本語の隣接文字を許す（実機検証で決定・Notion 基準）
  assert.equal(renderInlineMarkdown("**太字**です"), "<strong>太字</strong>です");
  assert.equal(renderInlineMarkdown("a**b**c"), "a<strong>b</strong>c");
  // 閉じ側がかな（境界でない）なら単一 * は成立しない（斜体は境界規則を守る）
  assert.equal(renderInlineMarkdown("*印*です"), "*印*です");
  // 空マーカー・先頭末尾の空白・3 重マーカーは成立しない
  assert.equal(renderInlineMarkdown("** **"), "** **");
  assert.equal(renderInlineMarkdown("***"), "***");
});

test("containsInlineMarkdown: 整形が必要なときだけ true", () => {
  assert.equal(containsInlineMarkdown("**太字**"), true);
  assert.equal(containsInlineMarkdown("[x](https://e.com)"), true);
  assert.equal(containsInlineMarkdown("`c`"), true);
  assert.equal(containsInlineMarkdown("ただの本文"), false);
  assert.equal(containsInlineMarkdown("3*4*5"), false); // 誤判定防止規則により整形されない
  assert.equal(containsInlineMarkdown("重要*点*確認"), false);
});

test("改行は <br>（プレビューでの表示）", () => {
  assert.equal(renderInlineMarkdown("1行目\n2行目"), "1行目<br>2行目");
  assert.equal(renderPlainHtml("a<b"), "a&lt;b");
});

test("**太字** の内部に * を含む場合は成立しない（決定論的規則）", () => {
  assert.equal(renderInlineMarkdown("**a*b**"), "**a*b**");
});