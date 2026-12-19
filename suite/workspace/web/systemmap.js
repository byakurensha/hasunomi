// 全体図。kind=system ページは読み取り専用表示＋下部の「質問・メモ」欄。
// 編集は管理ツール経由（専用 API のみ・既定は無効）。
import { el } from "./blocks/helpers.js";
import { v2Endpoints, endpoints } from "./api.js";
import { state, pageById } from "./state.js";

let currentSystemPageId = null;

// 日時は「12/13 03:42」形式（ISO をそのまま出さない）。
function formatJa(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return String(iso);
  const p = (n) => String(n).padStart(2, "0");
  return `${p(d.getMonth() + 1)}/${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}

export function initSystemmap(hooks = {}) {
  document.querySelector("#systemNoteForm")?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const input = document.querySelector("#systemNoteInput");
    const text = input?.value.trim();
    if (!text || !currentSystemPageId) return;
    try {
      await v2Endpoints.postSystemNote(currentSystemPageId, text);
      input.value = "";
      await loadNotes(currentSystemPageId);
    } catch (error) {
      showNoteStatus(`投稿に失敗: ${error.message}`);
    }
  });
}

export async function openSystemPage(pageId, hooks = {}) {
  currentSystemPageId = pageId;
  state.currentView = "system";
  state.currentPageId = pageId;
  document.querySelector("#systemNotes")?.classList.remove("hidden");
  document.querySelector("#archivePanel")?.classList.add("hidden");
  // E2E: 読み取り専用ビューでヘッダーとツールバーが追随していなかった
  // （旧ページのタイトル／編集可表示／+Page・Move・Delete が残っていた）。
  const spage = pageById(pageId);
  const titleEl = document.querySelector("#pageTitle");
  if (titleEl) { delete titleEl.dataset.pageId; titleEl.textContent = spage?.title || "全体図"; titleEl.contentEditable = "false"; }
  const metaEl = document.querySelector("#pageMeta");
  if (metaEl) metaEl.textContent = "読み取り専用";
  document.querySelector("#editorToolbar")?.classList.add("hidden");
  document.querySelector("#iconButton")?.classList.add("hidden");
  const crumbs = document.querySelector("#breadcrumbs"); // パンくずが前のページのままであった
  if (crumbs) {
    crumbs.innerHTML = "";
    crumbs.appendChild(el("span", "crumb", spage?.title || "全体図"));
  }
  // 読み取りは通常 API でも可。本文は blocks GET から取る。
  const { endpoints } = await import("./api.js");
  try {
    const payload = await endpoints.pageBlocks(pageId);
    renderBlocks(document.querySelector("#editor"), Array.isArray(payload?.blocks) ? payload.blocks : [], hooks);
  } catch (error) {
    const editor = document.querySelector("#editor");
    if (editor) {
      editor.innerHTML = "";
      editor.appendChild(el("div", "small-muted", `全体図の取得に失敗: ${error.message}`));
    }
  }
  await loadNotes(pageId);
  hooks.onOpenPage?.();
}

function renderBlocks(editor, blocks, hooks = {}) {
  if (!editor) return;
  editor.innerHTML = "";
  editor.classList.add("readonly");
  {
    blocks.forEach((block) => {
      const article = el("article", "block readonly-block");
      article.dataset.bid = block.id;
      const body = el("div", "block-body");
      // 読み取り専用: 入力欄・アップロード欄は出さず、テキストをそのまま表示する。
      if (block.type === "heading") {
        const heading = document.createElement(block.data?.level === 2 ? "h2" : "h1");
        heading.className = "readonly-heading";
        heading.textContent = block.text || "";
        body.appendChild(heading);
      } else if (block.type === "divider") {
        const hr = document.createElement("hr");
        hr.className = "divider-line";
        body.appendChild(hr);
      } else if (block.type === "table" && Array.isArray(block.data?.rows)) {
        const table = el("table", "data-table");
        block.data.rows.forEach((row) => {
          const tr = el("tr");
          (Array.isArray(row) ? row : []).forEach((cell) => tr.appendChild(el("td", "readonly-text", cell)));
          table.appendChild(tr);
        });
        const scroll = el("div", "table-scroll"); // E2E: 読み取り専用の表も狭い幅で押出さない
        scroll.appendChild(table);
        body.appendChild(scroll);
      } else if (block.type === "image") {
        // G: 全体図の図（SVG 添付）を画像として表示
        const attachmentId = block.data?.attachment_id;
        if (attachmentId && !String(attachmentId).startsWith("pending-")) {
          const img = document.createElement("img");
          img.className = "readonly-image";
          img.src = endpoints.attachmentUrl(attachmentId);
          img.alt = block.text || "図";
          body.appendChild(img);
        } else {
          body.appendChild(el("div", "readonly-text", block.text || "（図なし）"));
        }
      } else if (block.type === "code") {
        // G3: コードブロックは改行と空白をそのまま見せる
        const pre = document.createElement("pre");
        pre.className = "readonly-code";
        pre.textContent = block.text || "";
        body.appendChild(pre);
      } else if (["pdf", "gallery"].includes(block.type)) {
        body.appendChild(el("div", "readonly-text", block.text ? `📎 ${block.text}` : "（添付）"));
      } else if (block.type === "page_link") {
        // F: 読み取り専用でも子ページへ移動できる（通常ページと同じ見た目）
        const target = pageById(block.data?.page_id);
        const link = el("button", "page-link-button");
        link.type = "button";
        link.append(
          el("span", "page-link-icon", target?.icon || "📄"),
          el("span", "page-link-title", block.text || target?.title || "（リンク切れ）"),
        );
        link.addEventListener("click", () => { if (target) hooks.onOpenChild?.(target.id); });
        body.appendChild(link);
      } else {
        const paragraph = el("div", "readonly-text", block.text || "");
        if (block.type === "bulleted_list") paragraph.classList.add("readonly-bullet");
        if (block.type === "numbered_list") paragraph.classList.add("readonly-numbered");
        if (block.type === "checklist") paragraph.classList.add("readonly-checklist");
        if (block.type === "quote") paragraph.classList.add("readonly-quote");
        if (block.type === "callout") paragraph.classList.add(`readonly-callout-${block.data?.style || "note"}`);
        body.appendChild(paragraph);
      }
      article.appendChild(body);
      editor.appendChild(article);
    });
    if (!blocks.length) editor.appendChild(el("div", "small-muted", "本文がありません"));
  }
}

async function loadNotes(pageId) {
  const list = document.querySelector("#systemNoteList");
  if (!list) return;
  list.innerHTML = "";
  try {
    const payload = await v2Endpoints.systemNotes(pageId);
    const notes = Array.isArray(payload?.notes) ? payload.notes : [];
    if (!notes.length) {
      list.appendChild(el("div", "small-muted", "質問・メモはまだありません"));
      return;
    }
    notes.forEach((note) => {
      const row = el("div", "note-row");
      row.appendChild(el("div", "note-text", note.body || ""));
      const meta = el("div", "note-meta", formatJa(note.created_at));
      row.appendChild(meta);
      if (note.answer) {
        const answer = el("div", "note-answer", note.answer);
        row.appendChild(answer);
        if (note.answered_at) row.appendChild(el("div", "note-meta", `回答: ${formatJa(note.answered_at)}`));
      }
      if (note.ai_answer) {
        // AI の回答案は正式回答とは別欄（answer があればそちらが上）
        const aiBox = el("div", "note-answer note-ai-answer");
        aiBox.appendChild(el("div", "note-ai-label", "AI の回答案"));
        aiBox.appendChild(el("div", "", note.ai_answer));
        row.appendChild(aiBox);
        if (note.ai_answered_at) row.appendChild(el("div", "note-meta", `AI の回答案・管理者が確認します（${formatJa(note.ai_answered_at)}）`));
      }
      list.appendChild(row);
    });
  } catch (error) {
    list.innerHTML = "";
    list.appendChild(el("div", "small-muted", `メモの取得に失敗: ${error.message}`));
  }
}

function showNoteStatus(text) {
  const status = document.querySelector("#systemNoteStatus");
  if (status) status.textContent = text;
}

export function closeSystemView() {
  const editor = document.querySelector("#editor");
  editor?.classList.remove("readonly");
  document.querySelector("#systemNotes")?.classList.add("hidden");
}