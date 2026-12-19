// エディタ本体: ブロックごとの入力欄・キー操作・IME ガード・Undo/Redo・ドラッグ並べ替え。
// キー操作の作法: Enter=分割、Shift+Enter=ブロック内改行、コード種は Enter=改行、
// Backspace=空削除・行頭で前と結合、Tab=字下げ、↑↓=ブロック間移動、
// Ctrl+B/I/K=インライン書式、`/`=メニュー、IME 変換確定（isComposing/keyCode 229）は処理しない。
import { state, clone } from "./state.js";
import { getBlockType, blockTypeMap } from "./blocks/index.js";
import { el, button, autoresize } from "./blocks/helpers.js";
import {
  shouldSplitBlock, splitAtCaret, shouldDeleteEmptyBlock, shouldOpenSlashMenu, undoKey, detectShortcut,
  isImeCommit, isTextLike, isIndentable, clampIndent, indentDelta, shouldMergeBackward, splitContinuation,
  blockNavigation, newlineAt, toggleWrapSelection, makeLink, formatKey,
} from "./shortcuts.js";
import { openSlashMenu, slashMenuOpen, handleSlashKey, updateSlashFilter } from "./slash.js";

const undoStack = [];   // {kind, ...} 直前操作
const redoStack = [];

// ウィンドウ幅が変わると折り返し行数が変わるのに
// 自動高さが再実行されず、狭い幅で折り返した行が截断される（390 で実測）。
// resize をデバウンスして全入力欄の自動高さをやり直す。
if (typeof window !== "undefined") {
  let resizeTimer = null;
  window.addEventListener("resize", () => {
    if (resizeTimer) clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => {
      resizeTimer = null;
      document.querySelectorAll("#editor textarea").forEach((ta) => autoresize(ta));
    }, 120);
  });
}

// 第2巡: Chromium はドロップ先によっては drop イベントを dispatch しない実測がある
// （小さなインライン span・file input 領域・img など。アプリ外の単独ページでも再現・決定論的）。
// dragover は必ず届くので、dragend 時に「最後に dragover した座標」から対象ブロックを特定して
// 移動する座標フォールバックを入れる（drop が発火した場合は二重移動しない）。
let dragCtx = null; // { from, dropped, x, y }

export function resetHistory() {
  undoStack.length = 0;
  redoStack.length = 0;
  if (textTimer) clearTimeout(textTimer);
  textTimer = null;
  textSession = null;
}

// --- 編集 Undo---
// 入力欄のテキスト変更を「ブロック単位・入力が 1 秒止まったら 1 手」として undoStack に積む。
// 構造操作（pushUndo）より先に flush するので、履歴は時系列（編集→構造の順に戻せる）になる。
let textSession = null; // {blockId, index, before, after}
let textTimer = null;

function flushTextSession() {
  if (textTimer) { clearTimeout(textTimer); textTimer = null; }
  const session = textSession;
  textSession = null;
  if (!session) return;
  if (session.before !== session.after) {
    undoStack.push({ kind: "text", blockId: session.blockId, index: session.index,
                     before: session.before, after: session.after });
    if (undoStack.length > 100) undoStack.shift();
    redoStack.length = 0;
  }
}

function beginTextSession(block, index) {
  flushTextSession();
  textSession = { blockId: block.id, index, before: block.text || "", after: block.text || "" };
}

function touchTextSession(block, index) {
  if (!textSession || textSession.blockId !== block.id) beginTextSession(block, index);
  if (!textSession.blockId && block.id) textSession.blockId = block.id; // 保存で採番された id を追従
  textSession.after = block.text || "";
  if (textTimer) clearTimeout(textTimer);
  textTimer = setTimeout(flushTextSession, 1000);
}

// 内部再描画（変換・移動・削除・Undo 等）は引数なしで renderEditor() を呼ぶため、
// 直前の ctx を保持する（E2E: ctx 消失で画像アップロード欄・添付 URL・番番号が消えた）。
let lastEditorCtx = {};

export function renderEditor(ctx) {
  if (ctx) lastEditorCtx = ctx;
  const editor = document.querySelector("#editor");
  if (!editor) return;
  editor.innerHTML = "";
  const blocks = state.currentBlocks;
  let numberedRun = 0;
  blocks.forEach((block, index) => {
    numberedRun = block.type === "numbered_list" ? numberedRun + 1 : 0;
    editor.appendChild(renderBlock(block, index, { ...lastEditorCtx, number: numberedRun }));
  });
  if (!blocks.length) {
    const empty = el("div", "empty-block-hint", "空のページです。/ でブロックを追加できます。");
    editor.appendChild(empty);
  }
  // Notion 同様、ページ下端に常時クリックできる余白を確保する。
  // ホバーで「+」が出る。どこでもクリックで末尾に新しいテキストブロックを作って入力できるようにする。
  const tail = el("div", "editor-tail");
  tail.appendChild(button("+", "tail-add"));
  editor.appendChild(tail);
  renderToc();
}

// 見出しブロックから目次を作り、クリックで該当ブロックへ移動。
function renderToc() {
  const panel = document.querySelector("#tocPanel");
  const list = document.querySelector("#tocList");
  if (!panel || !list) return;
  list.innerHTML = "";
  const headings = state.currentBlocks
    .map((block, index) => ({ block, index }))
    .filter((item) => item.block.type === "heading" && String(item.block.text || "").trim());
  if (!headings.length) { panel.classList.add("hidden"); return; }
  panel.classList.remove("hidden");
  headings.forEach(({ block, index }) => {
    const pill = button(block.text || "（無題）", "toc-pill");
    pill.type = "button";
    pill.addEventListener("click", () => {
      const node = document.querySelector(`#editor [data-index="${index}"]`);
      node?.scrollIntoView({ behavior: "smooth", block: "start" });
      node?.classList.add("toc-target");
      setTimeout(() => node?.classList.remove("toc-target"), 1200);
    });
    list.appendChild(pill);
  });
}

function renderBlock(block, index, ctx) {
  const definition = getBlockType(block.type);
  const article = el("article", "block");
  article.dataset.index = String(index);
  // ドラッグは ⋮⋮ ハンドルの mousedown からのみ開始する。
  // 全種類で ハンドルから draggable になる（内部の img/a/contentEditable は各ブロック側で
  // ネイティブ drag を無効化済み）。旧版は常時 draggable=true のため、表のセルや
  // リンクが dragstart を奪って並べ替えが効かない種類があった（ユーザー報告）。
  article.draggable = false;
  // 字下げは data.indent（0〜3）をブロック全体に反映。
  const indent = isIndentable(block.type) ? clampIndent(block.data?.indent) : 0;
  if (indent > 0) article.classList.add(`indent-${indent}`);

  const handle = el("div", "block-handle", "⋮⋮");
  handle.setAttribute("aria-hidden", "true");
  handle.addEventListener("mousedown", () => { article.draggable = true; });
  article.appendChild(handle);

  const body = el("div", "block-body");
  try {
    body.appendChild(definition.render(block, makeBlockCtx(block, index, ctx)));
  } catch (error) {
    body.appendChild(el("div", "block-error", `描画失敗: ${error.message}`));
  }
  article.appendChild(body);
  article.appendChild(renderActions(block, index, ctx));

  article.addEventListener("dragstart", (event) => {
    // ハンドル経由（draggable=true）のときだけ並べ替えドラッグとして始める。
    // テキスト選択などのネイティブ drag はここで始まらない（preventDefault）。
    if (!article.draggable) { event.preventDefault(); return; }
    article.classList.add("dragging");
    event.dataTransfer.setData("text/plain", String(index));
    event.dataTransfer.effectAllowed = "move";
    dragCtx = { from: index, dropped: false, x: null, y: null };
  });
  article.addEventListener("dragend", () => {
    article.classList.remove("dragging");
    article.draggable = false;
    // 座標フォールバック: drop イベントが発火しなかったとき、最後の dragover 座標から移動する。
    if (dragCtx && !dragCtx.dropped && dragCtx.x !== null) {
      const under = document.elementFromPoint(dragCtx.x, dragCtx.y);
      const target = under?.closest?.(".block");
      if (target && target !== article) {
        const to = Number(target.dataset.index);
        if (Number.isInteger(to) && to !== dragCtx.from) moveBlock(dragCtx.from, to);
      }
    }
    dragCtx = null;
  });
  article.addEventListener("dragover", (event) => {
    event.preventDefault();
    event.dataTransfer.dropEffect = "move";
  });
  article.addEventListener("drop", (event) => {
    event.preventDefault();
    if (dragCtx) dragCtx.dropped = true;
    const from = Number(event.dataTransfer.getData("text/plain"));
    if (Number.isInteger(from) && from !== index) moveBlock(from, index);
  });
  return article;
}

function makeBlockCtx(block, index, ctx) {
  return {
    index,
    number: ctx.number,
    drives: ctx.drives || [],
    onEdit: () => onBlockEdited(block, index),
    // 表の行・列追加などが DOM を再構築するための hook（E2E）
    onRerender: () => renderEditor(),
    onOpenPage: ctx.onOpenPage,
    attachmentUrl: ctx.attachmentUrl,
    onUploadFile: ctx.onUploadFile,
    onUploadFiles: ctx.onUploadFiles,
    onUploadSaved: ctx.onUploadSaved,
    uploadSuggest: ctx.uploadSuggest,
    uploadSave: ctx.uploadSave,
    // Office ファイル
    onOfficeEdit: ctx.onOfficeEdit,
    onOfficeRestore: ctx.onOfficeRestore,
    // 2026-12-16: 旧 onOfficeExportToDrive は共通の
    // 「Drive に保管」（web/drive-store.js・blocks 側が api.js を直接使う）へ置き換え。
    // 保管先一覧の読込失敗内容を upload 種へ渡す。
    drivesError: ctx.drivesError,
  };
}

function renderActions(block, index, ctx) {
  const actions = el("div", "block-actions");
  const select = el("select", "block-type-select");
  select.setAttribute("aria-label", "Block type");
  [...blockTypeMap.keys()].forEach((type) => {
    const option = document.createElement("option");
    option.value = type;
    option.textContent = blockTypeMap.get(type).label;
    if (type === block.type) option.selected = true;
    select.appendChild(option);
  });
  select.addEventListener("change", () => {
    const before = state.currentBlocks[index]?.type;
    convertBlock(index, select.value);
    // 変換されなかった場合（page_link 等）はセレクト表示を実態に戻す
    if (state.currentBlocks[index]?.type === before) select.value = before;
  });
  actions.appendChild(select);

  const up = button("↑", "icon-button");
  up.setAttribute("aria-label", "Move up");
  up.addEventListener("click", () => moveBlock(index, index - 1));
  const down = button("↓", "icon-button");
  down.setAttribute("aria-label", "Move down");
  down.addEventListener("click", () => moveBlock(index, index + 1));
  const duplicate = button("⧉", "icon-button");
  duplicate.setAttribute("aria-label", "Duplicate");
  duplicate.addEventListener("click", () => duplicateBlock(index));
  const remove = button("×", "icon-button");
  remove.setAttribute("aria-label", "Delete");
  remove.addEventListener("click", () => deleteBlock(index));
  actions.append(up, down, duplicate, remove);
  return actions;
}

// --- 編集操作（Undo/Redo 対象）。すべて persistCurrent() で保存キューへ流す。 ---

function onBlockEdited(block, index) {
  setUnsavedFlag();
  touchTextSession(block, index);
  persistCurrent();
}

function setUnsavedFlag() {
  state.unsaved = true;
  const chip = document.querySelector("#saveStatus");
  if (chip && chip.textContent === "保存済み") chip.textContent = "未保存";
}

function pushUndo(entry) {
  flushTextSession(); // 編集の手を先に積んでから構造操作を積む（時系列維持）
  undoStack.push(entry);
  if (undoStack.length > 100) undoStack.shift();
  redoStack.length = 0;
}

function deleteBlock(index) {
  if (index < 0 || index >= state.currentBlocks.length) return;
  const block = clone(state.currentBlocks[index]);
  pushUndo({ kind: "delete", index, block });
  state.currentBlocks.splice(index, 1);
  renderEditor();
  focusBlock(Math.max(0, index - 1));
  persistCurrent();
}

function duplicateBlock(index) {
  const block = clone(state.currentBlocks[index]);
  if (!block) return;
  pushUndo({ kind: "insert", index: index + 1, block });
  state.currentBlocks.splice(index + 1, 0, block);
  renderEditor();
  persistCurrent();
}

function moveBlock(from, to) {
  if (to < 0 || to >= state.currentBlocks.length || from === to) return;
  const block = state.currentBlocks.splice(from, 1)[0];
  pushUndo({ kind: "move", from, to });
  state.currentBlocks.splice(to, 0, block);
  renderEditor();
  focusBlock(to);
  persistCurrent();
}

function convertBlock(index, targetType, shortcutData) {
  const block = state.currentBlocks[index];
  if (!block) return;
  const definition = getBlockType(block.type);
  let converted = definition.convert(block, targetType);
  if (!converted) {
    // E2E: 種類セレクトでテキスト系以外（image/table 等）を選ぶと無音で失效していた。
    // 対象型の新規ブロックで置き換える（id 維持）。page_link はリンク先選択 UI が無いため除外。
    if (targetType === "page_link") return;
    const targetDef = getBlockType(targetType);
    if (!targetDef) return;
    converted = { ...targetDef.create(), id: block.id };
  }
  converted.id = block.id; // サーバ側の id は維持（採番済みブロックの差し替え）
  // 入力の近道: "## " の level などを引き継ぐ（E2E: 捨てており見出し1になっていた）。
  if (shortcutData) converted.data = { ...(converted.data || {}), ...shortcutData };
  pushUndo({ kind: "convert", index, before: clone(block) });
  state.currentBlocks[index] = converted;
  renderEditor();
  focusBlock(index);
  persistCurrent();
}

function splitBlock(index, textarea) {
  const value = textarea.value;
  const start = textarea.selectionStart ?? value.length;
  const end = textarea.selectionEnd ?? start;
  const { before, after } = splitAtCaret(value, start, end);
  state.currentBlocks[index].text = before;
  const source = state.currentBlocks[index];
  // 継続判定は shortcuts.js の純関数（テスト済み）。空の箇条書き/番号/チェックで
  // Enter → 本文（text）に戻る。番号は renderEditor の連続 count で採番が続く。
  const { type: nextType, data: nextData } = splitContinuation(source.type, source.data, after,
    !String(before || "").trim());
  const inserted = { type: nextType, text: after, data: nextData };
  pushUndo({ kind: "insert", index: index + 1, block: clone(inserted) });
  state.currentBlocks.splice(index + 1, 0, inserted);
  renderEditor();
  focusBlock(index + 1);
  persistCurrent();
}

function undo() {
  flushTextSession(); // フォーカス中の編集（1 秒未満）も先に確定して戻す対象にする
  const entry = undoStack.pop();
  if (!entry) return;
  // E2E: 以前は "redo" 方向を渡しており、削除の取り消しが無操作になっていた。
  applyInverse(entry, "undo");
  redoStack.push(entry);
  renderEditor();
  focusBlock(undoFocusIndex(entry));
  persistCurrent();
}

function redo() {
  flushTextSession();
  const entry = redoStack.pop();
  if (!entry) return;
  applyInverse(entry, "redo");
  undoStack.push(entry);
  renderEditor();
  focusBlock(undoFocusIndex(entry));
  persistCurrent();
}

// Undo/Redo 後のフォーカス復元（再描画でフォーカスが body に落ちると連続キーが効かない）。
function undoFocusIndex(entry) {
  const n = state.currentBlocks.length;
  const at = entry.index ?? entry.to ?? entry.from ?? 0;
  return Math.max(0, Math.min(at, n - 1));
}

function applyInverse(entry, direction) {
  const blocks = state.currentBlocks;
  if (entry.kind === "outline") {
    if (direction === "undo") blocks.splice(entry.index,entry.items.length);
    else blocks.splice(entry.index,0,...clone(entry.items));
  } else if (entry.kind === "delete") {
    if (direction === "undo") blocks.splice(Math.min(entry.index, blocks.length), 0, clone(entry.block));
    else {
      const at = blocks.findIndex((b, i) => i === entry.index);
      if (at >= 0) blocks.splice(at, 1);
    }
  } else if (entry.kind === "insert") {
    if (direction === "undo") blocks.splice(Math.min(entry.index, blocks.length), 1);
    else blocks.splice(Math.min(entry.index, blocks.length), 0, clone(entry.block));
  } else if (entry.kind === "move") {
    const from = direction === "undo" ? entry.to : entry.from;
    const to = direction === "undo" ? entry.from : entry.to;
    const block = blocks.splice(from, 1)[0];
    if (block) blocks.splice(to, 0, block);
  } else if (entry.kind === "convert") {
    if (direction === "undo") blocks[entry.index] = clone(entry.before);
  } else if (entry.kind === "merge") {
    // 結合（prev.text += cur.text・cur 削除）の取り消しとやり直し。
    if (direction === "undo") {
      if (blocks[entry.index - 1]) blocks[entry.index - 1].text = entry.prevBefore;
      blocks.splice(Math.min(entry.index, blocks.length), 0, clone(entry.cur));
    } else {
      if (blocks[entry.index - 1]) blocks[entry.index - 1].text = entry.prevBefore + (entry.cur.text || "");
      blocks.splice(entry.index, 1);
    }
  } else if (entry.kind === "indent") {
    // 字下げの取り消しとやり直し。
    if (blocks[entry.index]) {
      blocks[entry.index].data = clone(direction === "undo" ? entry.before : entry.after);
    }
  } else if (entry.kind === "text") {
    // サーバ割当前の新規ブロックは id が未定義で、複数あると findIndex が
    // 別の未定義 id ブロックに当たりWrong block を書き換えていた（E2E で検出）。
    // id が確定しているときだけ照合し、それ以外は index を使う。
    let at = entry.blockId ? blocks.findIndex((b) => b.id === entry.blockId) : -1;
    if (at < 0) at = entry.index;
    if (blocks[at]) blocks[at].text = direction === "undo" ? entry.before : entry.after;
  }
}

function focusBlock(index) {
  requestAnimationFrame(() => {
    const textarea = document.querySelector(`#editor [data-block-index="${index}"]`);
    textarea?.focus();
  });
}

// キャレット位置つきフォーカス（の結合境目 のブロック間移動で使用）。
function focusBlockAt(index, caret) {
  requestAnimationFrame(() => {
    const textarea = document.querySelector(`#editor [data-block-index="${index}"]`);
    if (!textarea) return;
    textarea.focus();
    if (Number.isInteger(caret)) {
      const pos = Math.max(0, Math.min(caret, textarea.value.length));
      textarea.setSelectionRange(pos, pos);
    }
    autoresize(textarea);
  });
}

// 行頭 Backspace。前がテキスト系なら本文を連結してキャレットを境目へ。
// 前がテキスト系でない（画像・表等）なら、空なら削除（shouldDeleteEmptyBlock で処理済み・
// ここには到達しない）、空でなければ前のブロックを選択状態にする。
function mergeBackward(index) {
  const blocks = state.currentBlocks;
  const prev = blocks[index - 1];
  const cur = blocks[index];
  if (!prev || !cur) return;
  if (isTextLike(prev.type)) {
    const prevBefore = prev.text || "";
    pushUndo({ kind: "merge", index, prevBefore, cur: clone(cur) });
    prev.text = prevBefore + (cur.text || "");
    blocks.splice(index, 1);
    renderEditor();
    focusBlockAt(index - 1, prevBefore.length);
    persistCurrent();
  } else {
    const node = document.querySelector(`#editor [data-index="${index - 1}"]`);
    const focusTarget = node?.querySelector("textarea, input, button, [contenteditable='true']");
    if (focusTarget && typeof focusTarget.focus === "function") focusTarget.focus();
  }
}

// 字下げ（data.indent 0〜3）。Undo/Redo 対象。
function indentBlock(index, delta) {
  const block = state.currentBlocks[index];
  if (!block) return;
  const current = clampIndent(block.data?.indent);
  const next = clampIndent(current + delta);
  if (next === current) return;
  const before = clone(block.data || {});
  const after = { ...(block.data || {}), indent: next };
  pushUndo({ kind: "indent", index, before, after });
  block.data = after;
  renderEditor();
  focusBlock(index);
  persistCurrent();
}

// インライン書式。保存される本文は記号のまま（データ形式は変えない）。
function applyFormat(textarea, index, marker) {
  const block = state.currentBlocks[index];
  if (!block) return;
  const result = toggleWrapSelection(textarea.value, textarea.selectionStart, textarea.selectionEnd, marker);
  const before = block.text || "";
  textarea.value = result.text;
  block.text = result.text;
  textarea.setSelectionRange(result.start, result.end);
  autoresize(textarea);
  setUnsavedFlag();
  pushUndo({ kind: "text", blockId: block.id, index, before, after: result.text });
  persistCurrent();
}

function applyLink(textarea, index) {
  const block = state.currentBlocks[index];
  if (!block) return;
  const url = window.prompt("リンクの URL（http://・https://・mailto: のみ）");
  if (url === null) return; // キャンセル
  const result = makeLink(textarea.value, textarea.selectionStart, textarea.selectionEnd, url);
  if (!result) {
    window.alert("URL が不正です（http://・https://・mailto: で始まる URL を入力してください）");
    return;
  }
  const before = block.text || "";
  textarea.value = result.text;
  block.text = result.text;
  textarea.setSelectionRange(result.start, result.end);
  autoresize(textarea);
  setUnsavedFlag();
  pushUndo({ kind: "text", blockId: block.id, index, before, after: result.text });
  persistCurrent();
}

// Shift+Enter のブロック内改行（既定動作に頼らず明示的に挿入する。
// CDP 合成キーでも確実に改行される）。
function insertNewlineAt(textarea) {
  const start = textarea.selectionStart ?? textarea.value.length;
  const end = textarea.selectionEnd ?? start;
  textarea.setRangeText("\n", start, end, "end");
  textarea.dispatchEvent(new Event("input", { bubbles: true })); // ブロック側の block.text 更新・保存へ流す
}

// 空白クリックの挿入位置（純関数・テスト可能）。
// rects はブロックの getBoundingClientRect（上から順）。クリック Y が最初のブロックの上端より
// 上なら先頭（0）。それ以外は「上端がクリック Y より上（または一致）である最も下のブロック」の
// 直後（index+1）に挿入する。ブロックの範囲内のクリックは同じくそのブロックの直後。
// 全ブロックより下（下端の余白）なら末尾。
// 距離計算だと、すき間（4px）のクリックでサブピクセルの丸めにより下のブロックが選ばれ
// 「押したブロックの直後」ではなくなる（実測: 画像の下のクリックが PDF の後へ挿入）。
// このルールではすき間のクリックは常に上のブロック（＝クリックした位置の上にあるブロック）の後になる。
export function insertIndexFromRects(clientY, rects) {
  if (!rects.length) return 0;
  if (clientY < rects[0].top) return 0;
  let i = 0;
  for (let k = 0; k < rects.length; k++) {
    if (rects[k].top <= clientY) i = k;
  }
  return i + 1;
}

function whitespaceInsertIndex(clientY) {
  const rects = Array.from(document.querySelectorAll("#editor .block"))
    .map((node) => node.getBoundingClientRect());
  return insertIndexFromRects(clientY, rects);
}

// --- キー操作（#editor への委譲。ブロック側が生成する textarea に届く） ---

let keysAttached = false;

export function attachEditorKeys() {
  const editor = document.querySelector("#editor");
  if (!editor || keysAttached) return;
  keysAttached = true;
  // 座標フォールバック用: ドラッグ中の dragover 座標を記録する（capture・一度だけ）。
  document.addEventListener("dragover", (event) => {
    if (dragCtx) { dragCtx.x = event.clientX; dragCtx.y = event.clientY; }
  }, true);
  editor.addEventListener("keydown", (event) => {
    const textarea = event.target.closest?.("textarea.block-input, textarea.code-input");
    if (!textarea) return;
    const index = Number(textarea.dataset.blockIndex);
    if (!Number.isInteger(index)) return;
    const block = state.currentBlocks[index];
    if (!block) return;
    // IME 変換中は処理しない（変換確定キーの誤作動防止）。
    if (isImeCommit(event)) return;
    if (slashMenuOpen() && handleSlashKey(event)) return;
    if (shouldOpenSlashMenu(event, textarea.value)) {
      event.preventDefault();
      openSlashMenu(textarea, index);
      return;
    }
    if (shouldDeleteEmptyBlock(event, textarea.value, state.currentBlocks.length)) {
      event.preventDefault();
      deleteBlock(index);
      return;
    }
    // インライン書式（Ctrl+B / Ctrl+I / Ctrl+K）。コード種では適用しない。
    // Ctrl+K は選択があるときだけリンクとして扱う。選択なしはグローバル検索へ通す。
    const format = formatKey(event);
    if (format && block.type !== "code") {
      if (format === "bold" || format === "italic") {
        event.preventDefault();
        applyFormat(textarea, index, format === "bold" ? "**" : "*");
        return;
      }
      if (format === "link") {
        const hasSelection = (textarea.selectionStart ?? 0) !== (textarea.selectionEnd ?? 0);
        if (hasSelection) {
          event.preventDefault();
          event.stopPropagation(); // グローバル検索の window ハンドラへ渡さない
          applyLink(textarea, index);
          return;
        }
        // 選択なし: 既定のまま（window の検索ハンドラが開く）
      }
    }
    // 行頭 Backspace → 前ブロックと結合（または前を選択）。
    if (shouldMergeBackward(event, textarea.value, textarea.selectionStart, textarea.selectionEnd)) {
      event.preventDefault();
      mergeBackward(index);
      return;
    }
    // Tab/Shift+Tab。ブラウザ既定のフォーカス移動を必ず止める。
    // 箇条書き・番号・チェックは字下げ。それ以外（テキスト・コード等）は無視。
    const delta = indentDelta(event);
    if (delta !== null) {
      event.preventDefault();
      if (block.type !== "code" && isIndentable(block.type)) indentBlock(index, delta);
      return;
    }
    // キャレットが最初の行での ↑ → 前のブロック末尾、最後の行での ↓ → 次のブロック先頭。
    const nav = blockNavigation(event, textarea.value, textarea.selectionStart);
    if (nav) {
      const target = nav === "prev" ? index - 1 : index + 1;
      if (target >= 0 && target < state.currentBlocks.length) {
        event.preventDefault();
        const targetBlock = state.currentBlocks[target];
        const caret = nav === "prev" ? String(targetBlock.text || "").length : 0;
        focusBlockAt(target, caret);
        return;
      }
    }
    // Enter: コード種は分割せず改行（既定動作）。Shift+Enter はブロック内改行。
    if (event.key === "Enter") {
      if (block.type === "code") return;
      if (event.shiftKey) {
        event.preventDefault();
        insertNewlineAt(textarea);
        return;
      }
      // 空の箇条書き/番号/チェックで Enter → その項目を本文（text）に就地変換
      // （Notion 基準: 空リスト項目で Enter はリストを抜ける。分割はしない）。
      if (isIndentable(block.type)) {
        const { before: bBefore, after: bAfter } = splitAtCaret(textarea.value,
          textarea.selectionStart ?? 0, textarea.selectionEnd ?? 0);
        if (!String(bBefore || "").trim() && !String(bAfter || "").trim()) {
          event.preventDefault();
          convertBlock(index, "text", null);
          return;
        }
      }
      if (shouldSplitBlock(event)) {
        event.preventDefault();
        splitBlock(index, textarea);
        return;
      }
    }
    const undoAction = undoKey(event);
    if (undoAction === "undo") { event.preventDefault(); undo(); return; }
    if (undoAction === "redo") { event.preventDefault(); redo(); return; }
  });
  // 空白クリックで入力開始（Notion 同様）。
  // #editor のブロックに属さない領域すべて（右側の余白・ブロック間のすき間・下端の余白）が
  // クリック対象。クリック位置に最も近いブロックの下（またはページ末尾）に新しいテキスト
  // ブロックを作ってフォーカスする。ブロック内のクリックは従来どおりブロック側の操作
  // （本文クリック＝キャレット配置・ボタン操作）のまま。全体図の読み取り専用ビューでは無効。
  editor.addEventListener("click", (event) => {
    if (editor.classList.contains("readonly")) return; // 全体図ビュー（systemmap.js）では作らない
    const blockNode = event.target.closest?.(".block");
    if (blockNode && event.target !== blockNode) return; // ブロックの子要素のクリックはブロック側の操作
    const blocks = state.currentBlocks;
    const at = whitespaceInsertIndex(event.clientY);
    const existing = blocks[at];
    if (existing && isTextLike(existing.type) && !(existing.text || "")) {
      focusBlock(at); // 挿入位置が既存の空テキストブロックなら新規を作らずフォーカス
      return;
    }
    const inserted = { type: "text", text: "", data: {} };
    pushUndo({ kind: "insert", index: at, block: clone(inserted) });
    blocks.splice(at, 0, inserted);
    renderEditor();
    focusBlock(at);
    persistCurrent();
  });
  // ハンドル離脱で draggable を戻す（ドラッグで終わらなかったクリック対策）。
  document.addEventListener("mouseup", () => {
    document.querySelectorAll("#editor .block[draggable='true']").forEach((node) => {
      node.draggable = false;
    });
  });
  // 編集 Undo: フォーカス開始で基準テキスト、離脱で確定（1 秒タイマと二重だが安全側に）。
  editor.addEventListener("focusin", (event) => {
    const textarea = event.target.closest?.("textarea.block-input");
    if (!textarea) return;
    const index = Number(textarea.dataset.blockIndex);
    const block = state.currentBlocks[index];
    if (block) beginTextSession(block, index);
  });
  editor.addEventListener("focusout", (event) => {
    if (event.target.closest?.("textarea.block-input")) flushTextSession();
  });
  // 入力の近道（行頭プレフィックス）。IME 変換中は発動しない。
  editor.addEventListener("input", (event) => {
    const textarea = event.target.closest?.("textarea.block-input, textarea.code-input");
    if (!textarea || event.isComposing) return;
    const index = Number(textarea.dataset.blockIndex);
    if (!Number.isInteger(index)) return;
    // / メニューを開いたまま打った文字で絞り込む（行頭近道は発動させない）。
    if (slashMenuOpen()) {
      updateSlashFilter(String(textarea.value ?? ""));
      return;
    }
    const block = state.currentBlocks[index];
    if (!block || block.type === "code") return; // コード種では近道・/ メニューを適用しない
    // "/" メニュー: 現行と同じく文字挿入後の input で開く。keydown ではまだ
    // 文字が入っておらず value が空なので開かない（E2E で検出・修正）。
    if (String(textarea.value ?? "").trim() === "/") {
      openSlashMenu(textarea, index);
      return;
    }
    const shortcut = detectShortcut(textarea.value);
    if (!shortcut) return;
    // 残りを block.text にも反映してから変換する。convertBlock の textConvert は
    // block.text を引き継ぐため、記号付きのまま変換されると「記号が本文に残る」（実測）。
    textarea.value = shortcut.remainder;
    if (block) block.text = shortcut.remainder;
    convertBlock(index, shortcut.type, shortcut.data);
  });
}

// AI 提案の適用（/ai.js 用）。通常の編集操作として Undo できる。
// 置き換え: テキスト編集の手として積む（Ctrl+Z で戻る）。
export function applyAiReplace(index, newText) {
  const block = state.currentBlocks[index];
  if (!block) return;
  pushUndo({ kind: "text", blockId: block.id, index, before: block.text || "", after: newText });
  block.text = newText;
  renderEditor();
  persistCurrent();
}

// 下に挿入: 新しい text ブロックを index の次に挿入（Undo で消える）。
export function applyAiInsertAfter(index, block) {
  const inserted = clone(block);
  pushUndo({ kind: "insert", index: index + 1, block: clone(inserted) });
  state.currentBlocks.splice(index + 1, 0, inserted);
  renderEditor();
  focusBlock(index + 1);
  persistCurrent();
}

// 保存は editor から呼ぶ（app.js が persistCurrent を注入する）。
let persistCurrent = () => {};
export function setPersist(fn) {
  persistCurrent = fn;
}

export { undoStack, redoStack, undo, redo, beginTextSession, touchTextSession, flushTextSession };

export function appendOutline(titles) {
  if (state.currentView !== "page" || state.currentPageId === "workspace") return;
  const items = titles.flatMap(title => [
    {type:"heading",text:title,data:{level:2}},
    {type:title==="次の作業" ? "checklist" : "text",text:"",data:{}}
  ]);
  const index = state.currentBlocks.length;
  pushUndo({kind:"outline",index,items:clone(items)});
  state.currentBlocks.push(...items);
  renderEditor();
  focusBlock(index+1);
  persistCurrent();
}
