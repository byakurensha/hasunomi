// AI 機能（提案・既定は無効・WORKSPACE_AI_GATEWAY で有効化）。
// 結果は右側の小パネル（スマホは下）に表示するだけ。**自動では本文に書かない**。
// 置き換え/下に挿入は editor.js の applyAiReplace / applyAiInsertAfter 経由＝通常編集として Undo できる。
// 429 は「混雑中・○秒後に再試行できます」と表示（Retry-After に従い即時再試行しない）。
import { state } from "./state.js";
import { v2Endpoints } from "./api.js";
import { el } from "./blocks/helpers.js";
import { applyAiReplace, applyAiInsertAfter } from "./editor.js";

export const SELECTION_ACTIONS = [
  { action: "proofread", label: "校正" },
  { action: "polish", label: "整える" },
  { action: "shorter", label: "短く" },
  { action: "longer", label: "詳しく" },
  { action: "polite", label: "丁寧に" },
  { action: "bullets", label: "箇条書き" },
  { action: "translate_en", label: "英訳" },
  { action: "translate_ja", label: "和訳" },
  { action: "explain", label: "説明" },
];

export const PAGE_ACTIONS = [
  { action: "summarize", label: "要約" },
  { action: "action_items", label: "やること抽出" },
  { action: "continue", label: "続きを書く" },
];

export const ACTION_LABELS = Object.fromEntries(
  [...SELECTION_ACTIONS, ...PAGE_ACTIONS].map((item) => [item.action, item.label]),
);

// --- 純粋ロジック（node テスト用・DOM 触らない） ---

export function busyMessage(payload) {
  const seconds = Number(payload?.retry_after);
  if (Number.isFinite(seconds) && seconds > 0) {
    return `混雑中・${Math.ceil(seconds)}秒後に再試行できます`;
  }
  return "混雑中・少し待ってから再試行してください";
}

export function proofreadView(result) {
  return {
    changes: Array.isArray(result?.changes) ? result.changes.map(String) : [],
    text: String(result?.fixed ?? ""),
  };
}

export function plainView(result) {
  return { text: String(result?.text ?? "") };
}

export function replaceSelection(text, start, end, replacement) {
  const value = String(text ?? "");
  const from = Math.max(0, Math.min(Number(start) || 0, value.length));
  const to = Math.max(from, Math.min(Number(end) || 0, value.length));
  return value.slice(0, from) + String(replacement ?? "") + value.slice(to);
}

export function pageTextOf(blocks) {
  return (Array.isArray(blocks) ? blocks : [])
    .map((block) => String(block?.text ?? "").trim())
    .filter(Boolean)
    .join("\n");
}

// --- DOM 部（initAi 以降はブラウザでのみ動く） ---

let selectionBar = null;
let selectionMenu = null;
let pageButton = null;
let pageMenu = null;
let panel = null;
let selectionSource = null; // {kind:"selection", blockIndex, start, end, text}
let lastRun = null;         // {action, source, body}
let currentResult = null;

export function initAi() {
  ensurePanel();
  initPageButton();
  initSelectionBar();
}

function ensurePanel() {
  if (panel) return panel;
  panel = el("section", "ai-panel hidden");
  panel.id = "aiPanel";
  panel.setAttribute("aria-label", "AI の提案");
  document.body.appendChild(panel);
  return panel;
}

function panelTitle(text) {
  let title = panel.querySelector(".ai-panel-title");
  if (!title) {
    title = el("div", "ai-panel-title");
    panel.insertBefore(title, panel.firstChild);
  }
  title.textContent = text;
  return title;
}

function clearPanelBody() {
  panel.querySelectorAll(".ai-panel-body, .ai-panel-actions, .ai-panel-status").forEach((node) => node.remove());
}

function renderBusy() {
  clearPanelBody();
  const status = el("div", "ai-panel-status");
  const spinner = el("span", "ai-spinner");
  spinner.setAttribute("aria-hidden", "true");
  status.append(spinner, el("span", "", "AI が考えています…"));
  panel.appendChild(status);
}

function renderError(message) {
  clearPanelBody();
  panel.appendChild(el("div", "ai-panel-body ai-error", message));
  const actions = el("div", "ai-panel-actions");
  const retry = el("button", "soft-button compact", "やり直し");
  retry.type = "button";
  retry.addEventListener("click", () => { if (lastRun) runAction(lastRun.action, lastRun.source); });
  const close = el("button", "soft-button compact", "閉じる");
  close.type = "button";
  close.addEventListener("click", closePanel);
  actions.append(retry, close);
  panel.appendChild(actions);
  panel.classList.remove("hidden");
}

function renderResult(action, result) {
  clearPanelBody();
  const view = action === "proofread" ? proofreadView(result) : plainView(result);
  if (action === "proofread" && view.changes.length) {
    const list = el("ul", "ai-changes");
    view.changes.forEach((change) => list.appendChild(el("li", "", change)));
    panel.appendChild(list);
  }
  panel.appendChild(el("div", "ai-panel-body ai-result-text", view.text));
  const actions = el("div", "ai-panel-actions");
  const source = lastRun?.source;
  if (source && source.kind !== "page") {
    const replace = el("button", "soft-button compact", "置き換え");
    replace.type = "button";
    replace.addEventListener("click", () => applyReplace(view.text));
    actions.appendChild(replace);
  }
  const insert = el("button", "soft-button compact", "下に挿入");
  insert.type = "button";
  insert.addEventListener("click", () => applyInsert(view.text));
  const copy = el("button", "soft-button compact", "コピー");
  copy.type = "button";
  copy.addEventListener("click", () => copyText(view.text));
  const retry = el("button", "soft-button compact", "やり直し");
  retry.type = "button";
  retry.addEventListener("click", () => { if (lastRun) runAction(lastRun.action, lastRun.source); });
  const close = el("button", "soft-button compact", "閉じる");
  close.type = "button";
  close.addEventListener("click", closePanel);
  actions.append(insert, copy, retry, close);
  panel.appendChild(actions);
  panel.classList.remove("hidden");
}

export function closePanel() {
  panel?.classList.add("hidden");
}

function applyReplace(text) {
  const source = lastRun?.source;
  if (!source) return;
  if (source.kind === "selection") {
    const block = state.currentBlocks[source.blockIndex];
    if (!block) return;
    applyAiReplace(source.blockIndex, replaceSelection(block.text || "", source.start, source.end, text));
  } else if (source.kind === "draft") {
    applyAiReplace(source.blockIndex, text);
  }
  closePanel();
}

function applyInsert(text) {
  const source = lastRun?.source;
  const at = source && source.kind === "selection"
    ? source.blockIndex
    : Math.max(0, state.currentBlocks.length - 1);
  applyAiInsertAfter(at, { type: "text", text, data: {} });
  closePanel();
}

async function copyText(text) {
  try {
    await navigator.clipboard?.writeText(text);
  } catch {
    // クリップボード不可の環境では何もしない（提案は画面上で読める）
  }
}

async function runAction(action, source) {
  ensurePanel();
  panelTitle(`AI: ${ACTION_LABELS[action] || action}`);
  renderBusy();
  panel.classList.remove("hidden");
  const body = action === "draft"
    ? { action, instruction: source.instruction }
    : { action, text: source.kind === "selection" ? source.text : pageTextOf(state.currentBlocks) };
  lastRun = { action, source, body };
  currentResult = null;
  try {
    const payload = await v2Endpoints.aiRun(body);
    currentResult = payload?.result || null;
    if (!currentResult) throw new Error("結果が空でした");
    renderResult(action, currentResult);
  } catch (error) {
    if (error.status === 429) {
      renderError(busyMessage(error.payload));
    } else {
      renderError(error.message || "AI 呼び出しに失敗しました");
    }
  }
}

// --- ページ右上の「AI」ボタン（要約・やること抽出・続きを書く） ---

function initPageButton() {
  const host = document.querySelector(".topbar-actions");
  if (!host || pageButton) return;
  pageButton = el("button", "soft-button compact", "AI ▾");
  pageButton.type = "button";
  pageButton.id = "aiPageButton";
  pageButton.addEventListener("click", (event) => {
    event.stopPropagation();
    togglePageMenu();
  });
  host.insertBefore(pageButton, host.firstChild);
}

function togglePageMenu() {
  if (pageMenu && !pageMenu.classList.contains("hidden")) {
    pageMenu.classList.add("hidden");
    return;
  }
  if (!pageMenu) {
    pageMenu = el("div", "ai-menu hidden");
    document.body.appendChild(pageMenu);
    PAGE_ACTIONS.forEach((item) => {
      const entry = el("button", "ai-menu-item", item.label);
      entry.type = "button";
      entry.addEventListener("click", () => {
        pageMenu.classList.add("hidden");
        runAction(item.action, { kind: "page" });
      });
      pageMenu.appendChild(entry);
    });
  }
  const rect = pageButton.getBoundingClientRect();
  pageMenu.style.top = `${rect.bottom + 4}px`;
  pageMenu.style.left = `${Math.max(8, rect.right - 160)}px`;
  pageMenu.classList.remove("hidden");
}

// --- テキスト選択時の「AI ▾」ツールバー ---

function initSelectionBar() {
  if (selectionBar) return;
  selectionBar = el("div", "ai-select-bar hidden");
  selectionBar.id = "aiSelectBar";
  const trigger = el("button", "ai-select-trigger", "AI ▾");
  trigger.type = "button";
  trigger.addEventListener("click", (event) => {
    event.stopPropagation();
    toggleSelectionMenu();
  });
  selectionBar.appendChild(trigger);
  document.body.appendChild(selectionBar);
  document.addEventListener("mouseup", () => requestAnimationFrame(updateSelectionBar));
  document.addEventListener("mousedown", (event) => {
    if (!event.target.closest?.(".ai-select-bar, .ai-menu")) {
      selectionBar?.classList.add("hidden");
      selectionMenu?.classList.add("hidden");
      pageMenu?.classList.add("hidden");
    }
  });
  window.addEventListener("scroll", () => selectionBar?.classList.add("hidden"), { passive: true });
}

function updateSelectionBar() {
  const active = document.activeElement;
  const textarea = active && active.matches?.("textarea.block-input") ? active : null;
  if (!textarea) {
    selectionBar?.classList.add("hidden");
    return;
  }
  const start = textarea.selectionStart ?? 0;
  const end = textarea.selectionEnd ?? 0;
  const text = String(textarea.value ?? "").slice(start, end);
  const index = Number(textarea.dataset.blockIndex);
  if (!(end > start) || !text.trim() || !Number.isInteger(index) || !state.currentBlocks[index]) {
    selectionBar?.classList.add("hidden");
    return;
  }
  selectionSource = { kind: "selection", blockIndex: index, start, end, text };
  const rect = textarea.getBoundingClientRect();
  selectionBar.style.left = `${Math.max(8, Math.min(rect.right - 56, window.innerWidth - 64))}px`;
  selectionBar.style.top = `${Math.max(8, rect.top - 32)}px`;
  selectionBar.classList.remove("hidden");
}

function toggleSelectionMenu() {
  if (selectionMenu && !selectionMenu.classList.contains("hidden")) {
    selectionMenu.classList.add("hidden");
    return;
  }
  if (!selectionMenu) {
    selectionMenu = el("div", "ai-menu hidden");
    document.body.appendChild(selectionMenu);
    SELECTION_ACTIONS.forEach((item) => {
      const entry = el("button", "ai-menu-item", item.label);
      entry.type = "button";
      entry.addEventListener("click", () => {
        selectionMenu.classList.add("hidden");
        selectionBar?.classList.add("hidden");
        if (selectionSource) runAction(item.action, selectionSource);
      });
      selectionMenu.appendChild(entry);
    });
  }
  const rect = selectionBar.getBoundingClientRect();
  selectionMenu.style.top = `${rect.bottom + 4}px`;
  selectionMenu.style.left = `${Math.max(8, rect.right - 160)}px`;
  selectionMenu.classList.remove("hidden");
}

// --- / メニューの「AI に書いてもらう」（instruction 入力→下書き） ---

export function openDraftDialog(index) {
  const block = state.currentBlocks[index];
  if (!block) return;
  const existing = document.querySelector(".ai-draft-modal");
  existing?.remove();
  const modal = el("div", "ai-draft-modal");
  modal.appendChild(el("div", "ai-draft-title", "AI に書いてもらう"));
  const input = el("textarea", "text-input ai-draft-input");
  input.rows = 3;
  input.placeholder = "書いてもらう内容を指示する…（例: 天気メモの友好的な下書き）";
  modal.appendChild(input);
  const actions = el("div", "ai-draft-actions");
  const run = el("button", "primary-button compact", "書く");
  run.type = "button";
  run.addEventListener("click", () => {
    const instruction = input.value.trim();
    if (!instruction) return;
    modal.remove();
    runAction("draft", { kind: "draft", blockIndex: index, instruction });
  });
  const cancel = el("button", "soft-button compact", "キャンセル");
  cancel.type = "button";
  cancel.addEventListener("click", () => modal.remove());
  actions.append(run, cancel);
  modal.appendChild(actions);
  document.body.appendChild(modal);
  input.focus();
}
