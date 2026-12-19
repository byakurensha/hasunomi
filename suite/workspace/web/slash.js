// / スラッシュメニュー。
// "/" の後の文字で絞り込み（ラベル・別名: h1/見出し1/heading・bullet/箇条書き・todo/チェック 等）。
// ↑↓ で選択・Enter で決定・Esc で閉じる・該当なしで「該当なし」表示。
// 決定時は打った "/…" 文字列を消す。IME 変換中の Enter では決定しない。
import { el } from "./blocks/helpers.js";
import { blockMenuItems, blockTypeMap } from "./blocks/index.js";
import { isImeCommit } from "./shortcuts.js";
import { state } from "./state.js";

let menuEl = null;
let selectionIndex = 0;
let onSelect = null;
let anchorIndex = 0;
let filtered = [];

export function slashMenuOpen() {
  return Boolean(menuEl && !menuEl.classList.contains("hidden"));
}

// AI に書いてもらう（/ai.js の下書きフロー）。ブロック種ではない特殊項目。
export const AI_MENU_ITEM = { type: "ai_draft", icon: "✨", title: "AI に書いてもらう" };

// Office ファイルの項目。ブロック種そのものではなく
// 「新規作成」（kind 付き）と「ファイルを追加」（picker）の 4 項目。app.js の
// __wsSlashHook が office_new_* / office_add を処理する。
export const OFFICE_MENU_ITEMS = [
  { type: "office_new_docx", icon: "📄", title: "新規 文書" },
  { type: "office_new_xlsx", icon: "📊", title: "新規 表計算" },
  { type: "office_new_pptx", icon: "📽️", title: "新規 プレゼン" },
  { type: "office_add", icon: "📎", title: "Office ファイルを追加" },
];

// ファイルの項目: その他のファイル（zip/txt/csv/mp3 等）を
// Workspace に保存して「ファイル」ブロックを挿入する（app.js が file_add を処理）。
export const FILE_MENU_ITEMS = [
  { type: "file_add", icon: "📁", title: "ファイルを追加" },
];

// 第2巡: メニュー経由でも見出し 2・3 を選べる（Notion 基準）。
// blockMenuItems の「見出し」の直後に差し込む（app.js の __wsSlashHook が level 付き heading にする）。
export const HEADING_MENU_ITEMS = [
  { type: "heading_2", icon: "H2", title: "見出し 2" },
  { type: "heading_3", icon: "H3", title: "見出し 3" },
];

// menuHidden のブロック種（office_file・file 等）は / メニューに出さない。
const menuItems = () => {
  const items = [
    ...blockMenuItems.filter((item) => !blockTypeMap.get(item.type)?.menuHidden),
    ...OFFICE_MENU_ITEMS,
    ...FILE_MENU_ITEMS,
    AI_MENU_ITEM,
  ];
  const headingIndex = items.findIndex((item) => item.type === "heading");
  if (headingIndex >= 0) items.splice(headingIndex + 1, 0, ...HEADING_MENU_ITEMS);
  return items;
};

// 別名表（ラベル・type・別名で絞り込む。すべて小文字比較）。
export const SLASH_ALIASES = {
  text: ["text", "p", "本文", "ふつう", "normal", "plain"],
  heading: ["h", "h1", "heading", "header", "見出し", "見出し1", "みだし"],
  heading_2: ["h2", "heading2", "h-2", "見出し2", "見出し 2"],
  heading_3: ["h3", "heading3", "h-3", "見出し3", "見出し 3"],
  bold_text: ["b", "bold", "太字", "ふとじ"],
  bulleted_list: ["bullet", "ul", "list", "箇条書き", "リスト", "こうじょうがき"],
  numbered_list: ["number", "numbered", "ol", "番号", "順序付き", "ばんごう"],
  checklist: ["todo", "check", "checkbox", "task", "チェック", "やること", "てっく"],
  quote: ["quote", "blockquote", "引用", "いよう"],
  callout: ["callout", "コールアウト", "注意", "ちゅうい"],
  link_card: ["card", "link_card", "リンクカード", "かりふ"],
  page_link: ["page", "pagelink", "ページ", "ページリンク", "ぺーじりんく"],
  image: ["image", "img", "picture", "画像", "がぞう"],
  pdf: ["pdf", "pdfファイル"],
  gallery: ["gallery", "ギャラリー", "ぞういちらん"],
  upload: ["upload", "drive", "drive_save", "アップロード", "保管", "ほかん"],
  table: ["table", "grid", "表", "ひょう"],
  divider: ["divider", "hr", "horizontal", "区切り", "区切り線", "くぎり"],
  code: ["code", "codeblock", "コード", "こーど"],
  office_new_docx: ["docx", "word", "文書", "ぶんしょ"],
  office_new_xlsx: ["xlsx", "excel", "表計算", "ひょうけいさん"],
  office_new_pptx: ["pptx", "powerpoint", "プレゼン", "プレゼンテーション"],
  office_add: ["office", "オフィス"],
  file_add: ["file", "ファイル", "ふぁいる"],
  ai_draft: ["ai", "えーあい", "aiに書いてもらう"],
};

// 絞り込み（純関数・テスト可能）。空クエリは全項目。
// 一致条件: 別名と完全一致・type の部分一致・title（ラベル）の部分一致。
export function filterSlashItems(query) {
  const q = String(query ?? "").trim().toLowerCase();
  const items = menuItems();
  if (!q) return items;
  return items.filter((item) => {
    const aliases = SLASH_ALIASES[item.type] || [];
    if (aliases.some((alias) => alias.toLowerCase() === q)) return true;
    if (String(item.type).toLowerCase().includes(q)) return true;
    if (String(item.title).toLowerCase().includes(q)) return true;
    return false;
  });
}

export function openSlashMenu(anchor, index, query = "") {
  menuEl = document.querySelector("#slashMenu");
  if (!menuEl) return;
  anchorIndex = index;
  renderMenu(filterSlashItems(query));
  onSelect = (command) => applySlashCommand(anchorIndex, command);
  menuEl.classList.remove("hidden");
  positionMenu(anchor);
}

// メニュー開いたままの文字で絞り込み直す（editor の input ハンドラから呼ぶ）。
export function updateSlashFilter(text) {
  if (!slashMenuOpen()) return;
  const query = String(text ?? "").startsWith("/") ? String(text).slice(1) : String(text ?? "");
  renderMenu(filterSlashItems(query));
  positionMenuAtAnchor();
}

function renderMenu(items) {
  if (!menuEl) return;
  filtered = items;
  menuEl.innerHTML = "";
  if (!items.length) {
    const none = el("div", "command-item no-match", "該当なし");
    menuEl.appendChild(none);
    selectionIndex = 0;
    return;
  }
  items.forEach((item, position) => {
    const entry = el("button", "command-item");
    entry.type = "button";
    entry.dataset.position = String(position);
    const icon = el("span", "command-icon", item.icon);
    const title = el("span", "command-title", item.title);
    entry.append(icon, title);
    entry.addEventListener("click", () => selectCommand(position));
    menuEl.appendChild(entry);
  });
  selectionIndex = 0;
  updateSelection();
}

export function closeSlashMenu() {
  if (menuEl) menuEl.classList.add("hidden");
  onSelect = null;
  filtered = [];
}

export function handleSlashKey(event) {
  if (!slashMenuOpen()) return false;
  if (event.key === "ArrowDown" || event.key === "ArrowUp") {
    event.preventDefault();
    moveSelection(event.key === "ArrowDown" ? 1 : -1);
    return true;
  }
  // IME 変換確定の Enter では選択しない（現行と同じガード）。
  if (event.key === "Enter" && !isImeCommit(event)) {
    event.preventDefault();
    if (!filtered.length) return true; // 該当なし: 何も確定しない（メニューは開いたまま）
    selectCommand(selectionIndex);
    return true;
  }
  if (event.key === "Escape") {
    event.preventDefault();
    closeSlashMenu();
    return true;
  }
  return false;
}

export function applySlashCommand(index, command) {
  const hook = window.__wsSlashHook;
  if (typeof hook === "function") hook(index, command);
  closeSlashMenu();
}

function selectCommand(position) {
  const command = filtered[position];
  if (!command || typeof onSelect !== "function") return;
  stripSlashText(); // 決定時に打った "/…" 文字列を消す
  onSelect(command);
  closeSlashMenu();
}

// 打った "/…" を本文から消す。app.js の applySlashCommand は text が "/" または "" のとき
// その場で種類変換するため、空にしてからフックを呼ぶ（置換経路がそのまま効く）。
function stripSlashText() {
  const block = state.currentBlocks[anchorIndex];
  if (!block) return;
  if (typeof block.text === "string" && block.text.trim() === "/" ) return; // 記号のみのまま（従来経路）
  if (typeof block.text === "string" && block.text.startsWith("/")) {
    block.text = "";
    const textarea = document.querySelector(`#editor [data-block-index="${anchorIndex}"]`);
    if (textarea) textarea.value = "";
  }
}

function moveSelection(direction) {
  const count = filtered.length;
  if (!count) return;
  selectionIndex = (selectionIndex + direction + count) % count;
  updateSelection();
}

function updateSelection() {
  if (!menuEl) return;
  [...menuEl.querySelectorAll(".command-item")].forEach((item, position) => {
    item.classList.toggle("active", position === selectionIndex);
  });
  menuEl.querySelector(".command-item.active")?.scrollIntoView({ block: "nearest" });
}

function positionMenuAtAnchor() {
  const textarea = document.querySelector(`#editor [data-block-index="${anchorIndex}"]`);
  if (textarea) positionMenu(textarea);
}

function positionMenu(anchor) {
  const rect = anchor.getBoundingClientRect();
  const margin = 12;
  const gap = 6;
  const menuWidth = menuEl.offsetWidth || 260;
  const menuHeight = menuEl.offsetHeight || 320;
  const below = rect.bottom + gap;
  const above = rect.top - menuHeight - gap;
  const top = below + menuHeight > window.innerHeight - margin && above >= margin
    ? above
    : Math.min(below, window.innerHeight - menuHeight - margin);
  const left = Math.min(rect.left, window.innerWidth - menuWidth - margin);
  menuEl.style.left = `${Math.max(margin, left)}px`;
  menuEl.style.top = `${Math.max(margin, top)}px`;
}