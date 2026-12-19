// 起動・イベント配線・履歴ルーティング（自動分割・ロジック変更なし）

import { matchedRows, renderDetail, toggleRepresentativeDelete } from "./detail.js?v=20261218-1";
import { addAnnualResultsToMailingList, clearMailingList, downloadMailingCsv, toggleMailingListPreview } from "./mailing.js?v=20261218-1";
import { applyApiModeUi, renderAll, renderAudit } from "./render-dashboard.js?v=20261218-1";
import { addFieldDefinition, renderFieldDefinitions } from "./render-fields-def.js?v=20261218-1";
import { renderRepresentativeAdd, renderRepresentatives } from "./render-representatives.js?v=20261218-1";
import { renderNotes, renderSheetView } from "./render-sheets.js?v=20261218-1";
import { saveAllChanges, saveRepresentativeAdd } from "./save-queue.js?v=20261218-1";
import { initializeSearchFilters, moveRepresentative, renderAnnualSearch, renderPastSearch } from "./search.js?v=20261218-1";
import { renderMemorialSearch } from "./houji-list.js?v=20261218-1";
import { allowedDetailTabs, allowedViews, byRep, data, fieldSheets, rows, state, storageKey, storageKeyPrefix } from "./state.js?v=20261218-1";
import { exportNotes, importNotes, persistNotes } from "./storage.js?v=20261218-1";
import { $ } from "./util.js?v=20261218-1";

  export function bindEvents() {
    document.querySelectorAll(".nav-button").forEach((button) => {
      button.addEventListener("click", () => setView(button.dataset.view));
    });

    document.querySelectorAll(".tab").forEach((button) => {
      button.addEventListener("click", () => {
        state.detailTab = button.dataset.detailTab;
        renderDetail();
        syncRoute("push");
      });
    });
    window.addEventListener("popstate", () => {
      applyRouteFromUrl();
      renderAll();
    });
    // 2026-10-07: 別タブがノート貯蔵を書き換えたとき（墓碑の到着など）、即座に整える
    // （送信済み候補の古いコピーを破棄し、baseline を最新にする）。
    window.addEventListener("storage", (event) => {
      if (event.key && (event.key.startsWith(storageKeyPrefix) || event.key === storageKey)) persistNotes();
    });

    $("#representativeSearch").addEventListener("input", (event) => {
      state.representativeSearch = event.target.value;
      renderRepresentatives();
    });
    $("#representativeFilter").addEventListener("change", (event) => {
      state.representativeFilter = event.target.value;
      renderRepresentatives();
    });
    $("#openRepresentativeAdd").addEventListener("click", () => setView("representative-add"));
    $("#saveRepresentativeAdd").addEventListener("click", saveRepresentativeAdd);
    $("#pastSearchInput").addEventListener("input", (event) => {
      state.pastSearch = event.target.value;
      renderPastSearch();
    });
    $("#memorialPeriodFilter").addEventListener("change", (event) => {
      state.memorialPeriod = event.target.value;
      renderMemorialSearch();
    });
    $("#memorialShowCompleted").addEventListener("change", (event) => {
      state.memorialShowCompleted = event.target.checked;
      renderMemorialSearch();
    });
    $("#memorialFreeSearch").addEventListener("input", (event) => {
      state.memorialFreeSearch = event.target.value;
      renderMemorialSearch();
    });
    $("#sheetSelector").addEventListener("change", (event) => {
      state.sheetName = event.target.value;
      state.sheetPage = 1;
      renderSheetView();
    });
    $("#auditSearch")?.addEventListener("input", () => renderAudit());   // 監査の絞り込み（読取専用）
    $("#sheetSearch").addEventListener("input", (event) => {
      state.sheetSearch = event.target.value;
      state.sheetPage = 1;
      renderSheetView();
    });
    $("#sheetPageSize").addEventListener("change", (event) => {
      state.sheetPageSize = Number(event.target.value);
      state.sheetPage = 1;
      renderSheetView();
    });
    $("#prevPage").addEventListener("click", () => {
      state.sheetPage = Math.max(1, state.sheetPage - 1);
      renderSheetView();
    });
    $("#nextPage").addEventListener("click", () => {
      state.sheetPage += 1;
      renderSheetView();
    });
    $("#previousRepresentative").addEventListener("click", () => moveRepresentative(-1));
    $("#nextRepresentative").addEventListener("click", () => moveRepresentative(1));
    $("#deleteRepresentativeButton").addEventListener("click", toggleRepresentativeDelete);
    $("#exportNotesButton").addEventListener("click", exportNotes);
    $("#importNotesInput").addEventListener("change", importNotes);
    $("#fieldSheetSelector").addEventListener("change", (event) => {
      state.fieldSheetName = event.target.value;
      renderFieldDefinitions();
    });
    $("#addFieldDefinition").addEventListener("click", addFieldDefinition);
    $("#addAnnualResultsToMailingList").addEventListener("click", addAnnualResultsToMailingList);
    $("#toggleMailingList").addEventListener("click", toggleMailingListPreview);
    $("#downloadMailingCsv").addEventListener("click", downloadMailingCsv);
    $("#clearMailingList").addEventListener("click", clearMailingList);
    $("#saveAllChanges").addEventListener("click", saveAllChanges);
  }

  export function setView(view, routeMode = "push") {
    if (!allowedViews.has(view)) view = "representatives";
    state.view = view;
    document.querySelectorAll(".nav-button").forEach((button) => {
      button.classList.toggle("active", button.dataset.view === view);
    });
    document.querySelectorAll(".view").forEach((section) => {
      section.classList.toggle("active", section.id === `view-${view}`);
    });
    if (view === "detail") renderDetail();
    if (view === "representative-add") renderRepresentativeAdd();
    if (view === "past-search") renderPastSearch();
    if (view === "memorial-search") renderMemorialSearch();
    if (view === "annual-search") renderAnnualSearch();
    if (view === "fields") renderFieldDefinitions();
    if (view === "admin") renderAudit();
    if (view === "notes") renderNotes();
    syncRoute(routeMode);
  }

  export function applyRouteFromUrl() {
    const params = new URLSearchParams(window.location.search);
    const view = params.get("view");
    const tab = params.get("tab");
    const rep = params.get("rep");
    const subject = params.get("subject");
    if (view && allowedViews.has(view)) state.view = view;
    if (tab && allowedDetailTabs.has(tab)) state.detailTab = tab;
    if (rep && byRep.has(rep)) state.selectedRepresentativeId = rep;
    if (subject) state.memorialSubjectId = subject;
  }

  export function syncRoute(mode = "push") {
    if (!window.history?.pushState) return;
    const url = new URL(window.location.href);
    url.searchParams.set("view", state.view);
    if (state.view === "detail") {
      if (state.selectedRepresentativeId) url.searchParams.set("rep", state.selectedRepresentativeId);
      if (state.detailTab) url.searchParams.set("tab", state.detailTab);
      if (state.detailTab === "memorial" && state.memorialSubjectId) url.searchParams.set("subject", state.memorialSubjectId);
      else url.searchParams.delete("subject");
    } else {
      url.searchParams.delete("rep");
      url.searchParams.delete("tab");
      url.searchParams.delete("subject");
    }
    const next = url.toString();
    if (next === window.location.href) return;
    const statePayload = { view: state.view, rep: state.selectedRepresentativeId, tab: state.detailTab, subject: state.memorialSubjectId };
    if (mode === "replace") window.history.replaceState(statePayload, "", next);
    else window.history.pushState(statePayload, "", next);
  }

import { loadFieldDefinitions } from "./fields.js?v=20261218-1";

import { anniversaryDate } from "./date.js?v=20261218-1";

import { attachmentFilename } from "./attachments.js?v=20261218-1";

// embed モード: iframe 内（または ?embed=1）のときは topbar の見出し部分を隠す。
const embedMode =
  new URLSearchParams(window.location.search).get("embed") === "1" || window.self !== window.top;
if (embedMode) {
  document.documentElement.classList.add("embed-mode");
}

// データなしのときのエラー表示（元は IIFE 内の早期 return。モジュールでは else で分岐）。
if (!data || !data.sheets) {
  document.body.innerHTML = "<main class='main'><section class='panel'><div class='empty'>データを読み込めませんでした。app-data.js を確認してください。</div></section></main>";
} else {
  // 起動処理（元 app.js 199-208 と同順・同内容）
  state.fieldSheetName = fieldSheets[0] || "代表マスター";
  state.selectedRepresentativeId = rows.reps[0]?.["代表ID"] || "";
  state.fieldDefinitions = loadFieldDefinitions();
  applyRouteFromUrl();
  initializeSearchFilters();

  bindEvents();
  applyApiModeUi();
  setView(state.view, "replace");
  renderAll();

  // 検査用の参照（元 app.js 1662・1837・2065 のIfStatement。起動の後で実行される
  // 元の順序を維持）
  if (typeof window !== "undefined") window.__crmAnniversaryDate = anniversaryDate;
  if (typeof window !== "undefined") window.__crmMatchedRows = matchedRows;
  if (typeof window !== "undefined") window.__crmAttachmentFilename = attachmentFilename;
}
