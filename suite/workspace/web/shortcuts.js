// 入力の近道とキー操作の純関数（DOM なしでテスト可能）。
// 行頭プレフィックス: "# " "## " "### " "- " "* " "1. " "[] " "[ ] " "> " "--- " "```"。
// 2026-12-16（〜）: キー操作の判定関数を拡張
// （Backspace 結合・Tab 字下げ・矢印のブロック間移動・Shift+Enter 改行・Ctrl+B/I/K 書式）。
const RULES = [
  { re: /^### (.*)$/s, type: "heading", data: { level: 3 } }, // 見出し 3 を新設（heading.js 参照）
  { re: /^## (.*)$/s, type: "heading", data: { level: 2 } },
  { re: /^# (.*)$/s, type: "heading", data: { level: 1 } },
  { re: /^---\s*$/, type: "divider" },   // 区切り線
  { re: /^```\s*$/, type: "code" },      // コードブロック
  { re: /^- (.*)$/s, type: "bulleted_list" },
  { re: /^\* (.*)$/s, type: "bulleted_list" }, // "* " も箇条書き
  { re: /^\d+\. (.*)$/s, type: "numbered_list" },
  { re: /^\[\] (.*)$/s, type: "checklist" },
  { re: /^\[ ] (.*)$/s, type: "checklist" },   // "[ ] " もチェック
  { re: /^> (.*)$/s, type: "quote" },
];

// テキスト系ブロック（の結合判定 の継続判定で使う）。
export const TEXT_LIKE_TYPES = new Set([
  "text", "heading", "bold_text", "bulleted_list", "numbered_list",
  "checklist", "quote", "callout",
]);
export function isTextLike(type) {
  return TEXT_LIKE_TYPES.has(type);
}

// 字下げできる種類。
export const INDENTABLE_TYPES = new Set(["bulleted_list", "numbered_list", "checklist"]);
export function isIndentable(type) {
  return INDENTABLE_TYPES.has(type);
}

// テキストが行頭プレフィックスに一致したら {type, data, remainder}、否则 null。
// プレフィックスだけ（残りが空）でも変換対象にする（「- 」と打ち終えた瞬間）。
export function detectShortcut(text) {
  if (typeof text !== "string") return null;
  for (const rule of RULES) {
    const match = rule.re.exec(text);
    if (match) {
      return {
        type: rule.type,
        data: rule.data ? { ...rule.data } : {},
        remainder: match[1] ?? "",
      };
    }
  }
  return null;
}

// IME 変換中（isComposing / keyCode 229）はキー処理しない（現行と同じガード）。
export function isImeCommit(event) {
  return Boolean(event?.isComposing) || event?.keyCode === 229;
}

// Enter（Shift なし・IME 変換でない）＝ブロック分割。Shift+Enter はブロック内改行。
export function shouldSplitBlock(event) {
  if (event?.key !== "Enter") return false;
  if (event?.shiftKey) return false;
  return !isImeCommit(event);
}

// 分割時の本文切り出し（現行 handleTextKeydown と同じ作法）。
export function splitAtCaret(value, start, end) {
  const text = String(value ?? "");
  const s = Number.isInteger(start) ? start : text.length;
  const e = Number.isInteger(end) ? end : s;
  const before = text.slice(0, s).replace(/\n$/, "");
  const after = text.slice(e).replace(/^\n/, "");
  return { before, after };
}

// 空ブロックでの Backspace＝削除（現行と同じ条件）。
export function shouldDeleteEmptyBlock(event, value, blockCount) {
  if (event?.key !== "Backspace") return false;
  if (String(value ?? "") !== "") return false;
  return blockCount > 1;
}

// 行頭（キャレット 0・選択なし・IME でない）での Backspace＝前ブロックと結合の候補。
export function shouldMergeBackward(event, value, start, end) {
  if (event?.key !== "Backspace") return false;
  if (isImeCommit(event)) return false;
  if (Number.isInteger(start) && Number.isInteger(end) && start !== end) return false;
  const caret = Number.isInteger(start) ? start : String(value ?? "").length;
  return caret === 0 && String(value ?? "") !== "";
}

// Enter 分割時の次ブロックの種判定（純関数）。
// 見出し・太字は同種継続。番号・箇条書き・チェックは after があれば同種継続（採番は
// 連続 count で続く・字下げ引き継ぎ・チェックは新規項目を未チェック）。
// after が空のリスト＝本文（text）に戻る（Notion 同様）。
export function splitContinuation(sourceType, sourceData, after, beforeEmpty) {
  // after = キャレット後の残り。beforeEmpty = ブロック内容（キャレット前）が空か。
  // リストは「ブロックが空のときだけ」text に戻る（行末 Enter でもリスト継続）。
  const empty = Boolean(beforeEmpty);
  if (after && sourceType === "heading") return { type: "heading", data: { level: sourceData?.level || 1 } };
  if (after && sourceType === "bold_text") return { type: "bold_text", data: {} };
  if (INDENTABLE_TYPES.has(sourceType) && (after || !empty)) {
    const data = { ...(sourceData || {}) };
    if (sourceType === "checklist") data.checked = false;
    return { type: sourceType, data };
  }
  return { type: "text", data: {} };
}

// Tab/Shift+Tab の字下げ増減（+1/-1）。IME 変換中は null。
export function indentDelta(event) {
  if (event?.key !== "Tab") return null;
  if (isImeCommit(event)) return null;
  return event.shiftKey ? -1 : 1;
}

// 字下げの clamp（data.indent 0〜3）。
export function clampIndent(value) {
  const n = Number(value);
  if (!Number.isInteger(n)) return 0;
  return Math.max(0, Math.min(3, n));
}

// キャレットの行番号と総行数（textarea の行判定）。
export function caretLineInfo(value, caret) {
  const text = String(value ?? "");
  const pos = Number.isInteger(caret) ? Math.max(0, Math.min(caret, text.length)) : text.length;
  const line = text.slice(0, pos).split("\n").length;
  const total = text.split("\n").length;
  return { line, total };
}

// 矢印キーのブロック間移動判定。"prev"（最初の行での ↑）/ "next"（最後の行での ↓）/ null。
export function blockNavigation(event, value, caret) {
  if (isImeCommit(event)) return null;
  if (event?.key !== "ArrowUp" && event?.key !== "ArrowDown") return null;
  const { line, total } = caretLineInfo(value, caret);
  if (event.key === "ArrowUp" && line === 1) return "prev";
  if (event.key === "ArrowDown" && line === total) return "next";
  return null;
}

// Shift+Enter のブロック内改行（選択範囲を改行 1 本に置換）。
export function newlineAt(value, start, end) {
  const text = String(value ?? "");
  const s = Number.isInteger(start) ? Math.max(0, start) : text.length;
  const e = Number.isInteger(end) ? Math.max(s, end) : s;
  return { text: text.slice(0, s) + "\n" + text.slice(e), caret: s + 1 };
}

// 選択範囲を marker（"**"・"*"）で囲む。もう一度（両端が既に marker）で外す。
// 選択が空なら marker を挿入してキャレットを間に置く。
export function toggleWrapSelection(value, start, end, marker) {
  const text = String(value ?? "");
  const m = String(marker ?? "*");
  const s = Number.isInteger(start) ? Math.max(0, Math.min(start, text.length)) : text.length;
  const e = Number.isInteger(end) ? Math.max(s, Math.min(end, text.length)) : s;
  // 外す: 選択範囲の両端の外側に既に marker がある
  if (s >= m.length && text.slice(s - m.length, s) === m && text.slice(e, e + m.length) === m) {
    const out = text.slice(0, s - m.length) + text.slice(s, e) + text.slice(e + m.length);
    return { text: out, start: s - m.length, end: e - m.length };
  }
  // 外す: 選択範囲が marker 込みの全体（**abc** を選択して Ctrl+B）でも外す。
  if (e - s >= 2 * m.length + 1 && text.slice(s, s + m.length) === m && text.slice(e - m.length, e) === m) {
    const out = text.slice(0, s) + text.slice(s + m.length, e - m.length) + text.slice(e);
    return { text: out, start: s, end: e - 2 * m.length };
  }
  if (s === e) {
    // 選択なし: 囲みを挿入し、キャレットを間に置く（続けて入力できる）
    const out = text.slice(0, s) + m + m + text.slice(e);
    return { text: out, start: s + m.length, end: s + m.length };
  }
  const out = text.slice(0, s) + m + text.slice(s, e) + m + text.slice(e);
  return { text: out, start: s + m.length, end: e + m.length };
}

// リンク URL の検証（http(s)・mailto のみ）。不合格なら null。
// 空白・引用符・かっこ・山かっこを含む URL も reject（属性インジェクションと曖昧性の回避）。
export function normalizeLinkUrl(raw) {
  const url = String(raw ?? "").trim();
  if (!url || /["'\s<>]/.test(url)) return null;
  if (/^https?:\/\/\S+$/i.test(url)) return url;
  if (/^mailto:[^\s@]+@\S+$/i.test(url)) return url;
  return null;
}

// [選択](URL) への置換。URL 不合格なら null（呼び出し側は何も起きない）。
// ラベルが空なら URL 自身をラベルにする。
export function makeLink(value, start, end, url) {
  const safe = normalizeLinkUrl(url);
  if (!safe) return null;
  const text = String(value ?? "");
  const s = Number.isInteger(start) ? Math.max(0, Math.min(start, text.length)) : text.length;
  const e = Number.isInteger(end) ? Math.max(s, Math.min(end, text.length)) : s;
  const selected = text.slice(s, e) || safe;
  const out = text.slice(0, s) + `[${selected}](${safe})` + text.slice(e);
  return { text: out, start: s + 1, end: s + 1 + selected.length };
}

// Undo/Redo のキー判定。
export function undoKey(event) {
  if (!(event?.ctrlKey || event?.metaKey)) return null;
  const key = String(event.key ?? "").toLowerCase();
  if (key === "z" && !event.shiftKey) return "undo";
  if ((key === "z" && event.shiftKey) || key === "y") return "redo";
  return null;
}

// Ctrl+B / Ctrl+I / Ctrl+K の判定（IME 変換中は null）。
export function formatKey(event) {
  if (isImeCommit(event)) return null;
  if (!(event?.ctrlKey || event?.metaKey)) return null;
  const key = String(event.key ?? "").toLowerCase();
  if (key === "b") return "bold";
  if (key === "i") return "italic";
  if (key === "k") return "link";
  return null;
}

// "/" メニュー開きの判定（行頭の "/" だけ。IME 変換中は開かない）。
export function shouldOpenSlashMenu(event, value) {
  if (event?.key !== "/") return false;
  if (isImeCommit(event)) return false;
  return String(value ?? "") === "/";
}