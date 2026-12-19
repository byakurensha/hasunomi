// ページ履歴。保存ごとの版一覧と復元。
// 復元は POST /api/v2/pages/<id>/versions/<version_id>/restore（base_revision 必須・ と同規則）。
import { el } from "./blocks/helpers.js";
import { v2Endpoints } from "./api.js";
import { state } from "./state.js";

export function initHistory(hooks = {}) {
  document.querySelector("#historyButton")?.addEventListener("click", () => openHistory(hooks));
  document.querySelector("#historyCloseButton")?.addEventListener("click", closeHistory);
  // 履歴パネルを開いているときの Esc で閉じる（Notion 基準）。
  // / メニューが開いているときはそちらの Esc を優先させる。
  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape") return;
    const panel = document.querySelector("#historyPanel");
    if (!panel || panel.classList.contains("hidden")) return;
    const slash = document.querySelector("#slashMenu");
    if (slash && !slash.classList.contains("hidden")) return; // / メニューの Esc を尊重
    event.preventDefault();
    closeHistory();
  });
}

export async function openHistory(hooks = {}) {
  const panel = document.querySelector("#historyPanel");
  const list = document.querySelector("#historyList");
  if (!panel || !list || !state.currentPageId) return;
  state.historyOpen = true;
  panel.classList.remove("hidden");
  list.innerHTML = "";
  list.appendChild(el("div", "small-muted", "読み込み中…"));
  try {
    const payload = await v2Endpoints.versions(state.currentPageId);
    const versions = Array.isArray(payload?.versions) ? payload.versions : [];
    list.innerHTML = "";
    if (!versions.length) {
      list.appendChild(el("div", "small-muted", "履歴はありません"));
      return;
    }
    // 新しい順（revision 降順）。
    versions.forEach((version) => {
      const row = el("div", "history-row");
      const meta = el("span", "history-meta",
        `v${version.revision} · ${formatTime(version.created_at)} · ${version.icon || ""} ${version.title || ""} · ${version.block_count ?? "?"} ブロック`);
      const restore = el("button", "soft-button compact", "本文を復元");
      restore.type = "button";
      restore.addEventListener("click", async () => {
        if (hooks.hasPendingEdits?.()) { window.alert("未保存の編集があります。保存後に復元してください。"); return; }
        if (!window.confirm(`版 v${version.revision} の本文だけを復元します。タイトルとアイコンは変わりません。現在の本文は履歴に残ります。よろしいですか？`)) return;
        try {
          await v2Endpoints.restoreVersion(state.currentPageId, version.id, state.revisions[state.currentPageId]);
          closeHistory();
          await hooks.onReloadPage?.();
        } catch (error) {
          list.appendChild(el("div", "small-muted", `復元失敗: ${error.message}`));
        }
      });
      row.append(meta, restore);
      list.appendChild(row);
    });
  } catch (error) {
    list.innerHTML = "";
    list.appendChild(el("div", "small-muted", `履歴の取得に失敗: ${error.message}`));
  }
}

export function closeHistory() {
  state.historyOpen = false;
  document.querySelector("#historyPanel")?.classList.add("hidden");
}

function formatTime(value) {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  return date.toLocaleString("ja-JP", { year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });
}