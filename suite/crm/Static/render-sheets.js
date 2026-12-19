// シートビュー・ノート表示（自動分割・ロジック変更なし）

import { renderAll } from "./render-dashboard.js?v=20261218-1";
import { markDirty } from "./save-queue.js?v=20261218-1";
import { sheetHeaders, sheetRows, sheets, state } from "./state.js?v=20261218-1";
import { noteStorageKey, persistNotes } from "./storage.js?v=20261218-1";
import { $, escapeAttr, escapeHtml, formatDate, headerLabel, normalize, noteDigest, rowText, statusBadge } from "./util.js?v=20261218-1";

  export function renderSheetSelector() {
    $("#sheetSelector").innerHTML = Object.keys(sheets).map((name) => `<option value="${escapeAttr(name)}">${escapeHtml(name)}</option>`).join("");
    $("#sheetSelector").value = state.sheetName;
  }

  export function renderSheetView() {
    const rowsForSheet = sheetRows(state.sheetName);
    const headers = sheetHeaders(state.sheetName);
    const query = normalize(state.sheetSearch);
    const filtered = rowsForSheet.filter((row) => !query || normalize(rowText(row)).includes(query));
    const totalPages = Math.max(1, Math.ceil(filtered.length / state.sheetPageSize));
    state.sheetPage = Math.min(Math.max(1, state.sheetPage), totalPages);
    const start = (state.sheetPage - 1) * state.sheetPageSize;
    const pageRows = filtered.slice(start, start + state.sheetPageSize);
    $("#sheetTitle").textContent = state.sheetName;
    $("#sheetRowCount").textContent = `${filtered.length} / ${rowsForSheet.length}件`;
    $("#pageInfo").textContent = `${state.sheetPage} / ${totalPages}`;
    $("#prevPage").disabled = state.sheetPage <= 1;
    $("#nextPage").disabled = state.sheetPage >= totalPages;
    $("#sheetTableArea").innerHTML = renderSheetTable(headers, pageRows);
  }

  export function renderSheetTable(headers, items) {
    if (!items.length) return "<div class='empty'>該当する行はありません。</div>";
    const visibleHeaders = ["__rowIndex", "__odsRowNumber", ...headers];
    return `
      <table class="sheet-table">
        <thead><tr>${visibleHeaders.map((h) => `<th>${escapeHtml(headerLabel(h))}</th>`).join("")}</tr></thead>
        <tbody>
          ${items.map((row) => `
            <tr>${visibleHeaders.map((h) => `<td class="${String(row[h] || "").length > 18 ? "wrap" : ""}" data-label="${escapeAttr(headerLabel(h))}">${escapeHtml(row[h])}</td>`).join("")}</tr>
          `).join("")}
        </tbody>
      </table>
    `;
  }

  export function renderNotes() {
    const items = Object.entries(state.notes).sort((a, b) => String(b[1].updatedAt || "").localeCompare(String(a[1].updatedAt || "")));
    $("#noteCount").textContent = `${items.length}件`;
    $("#noteRows").innerHTML = items.length ? items.map(([key, note]) => `
      <tr>
        <td>${escapeHtml(note.label || key)}</td>
        <td>${statusBadge(note.status)}</td>
        <td class="wrap">${escapeHtml(note.note)}</td>
        <td>${escapeHtml(formatDate(note.updatedAt))}</td>
        <td><button class="mini-button danger" data-delete-note="${escapeAttr(key)}">削除</button></td>
      </tr>
    `).join("") : "<tr><td colspan='5'>まだ保存候補データはありません。</td></tr>";
    document.querySelectorAll("[data-delete-note]").forEach((button) => {
      button.addEventListener("click", () => {
        const key = button.dataset.deleteNote;
        const removedNote = state.notes[key];
        delete state.notes[key];
        persistNotes();
        // 2026-10-07: **削除候補**の破棄にはキャンセル墓碑（__cancelledAt）を
        // 残す。残さないと、候補をメモリに持つ古いタブが persistNotes で古いコピーを
        // 再書き込みし、取り消したはずの削除が次回の保存で実行されてしまう。
        // （追加・編集候補の破棄は従来どおり墓碑なし — 再作成はサーバーの重複防止で無害。）
        if (removedNote && typeof removedNote === "object" &&
            (removedNote.targetType === "削除候補" || removedNote.status === "deleteCandidate")) {
          try {
            localStorage.setItem(noteStorageKey(key), JSON.stringify({
              __cancelledAt: new Date().toISOString(),
              __digest: noteDigest(removedNote),
              // 2026-10-07: 対象の同一性も残す。候補が「再作成→取り消し」で
              // 更新されるたびに digest が変わり、別タブの旧版コピーは digest 不一致で
              // 破棄から逃げてしまうため、対象の同一性でも破棄する。
              __targetId: removedNote.targetId,
              __sheetName: removedNote.sheetName,
            }));
          } catch {
            /* 容量不足などは無視（候補自体は既に破棄済み） */
          }
        }
        markDirty();
        renderAll();
      });
    });
  }
