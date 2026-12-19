// 画面切替・ダッシュボード・監査・保存状態表示（自動分割・ロジック変更なし）

import { setView } from "./app-main.js?v=20261218-1";
import { renderDetail } from "./detail.js?v=20261218-1";
import { renderFieldDefinitions } from "./render-fields-def.js?v=20261218-1";
import { renderRepresentativeAdd, renderRepresentatives } from "./render-representatives.js?v=20261218-1";
import { renderNotes, renderSheetSelector, renderSheetView } from "./render-sheets.js?v=20261218-1";
import { renderAnnualSearch, renderPastSearch } from "./search.js?v=20261218-1";
import { renderMemorialSearch } from "./houji-list.js?v=20261218-1";
import { apiBasePath, apiMode, data, rows, state } from "./state.js?v=20261218-1";
import { $, escapeAttr, escapeHtml, formatTime, normalize, statusPill } from "./util.js?v=20261218-1";

  // 2026-09-14 変更: 従来は毎回**全画面**を描き直していた（◯×を 1 つ変えるだけで
  // 4,422 行ぶんの再描画）。表示中の画面だけを描く。画面を切り替えたときは setView() が
  // その画面を描くので、隠れている画面の描画は不要（描画内容は state から決まる）。
  export function isViewActive(name) {
    const section = document.getElementById(`view-${name}`);
    return !section || section.classList.contains("active");
  }

  export function renderAll() {
    renderSaveStatus();
    renderSourceSummary();
    renderNotes();
    if (isViewActive("representatives")) renderDashboard();
    if (isViewActive("representatives")) renderRepresentatives();
    if (isViewActive("representative-add")) renderRepresentativeAdd();
    if (isViewActive("past-search")) renderPastSearch();
    if (isViewActive("memorial-search")) renderMemorialSearch();
    if (isViewActive("annual-search")) renderAnnualSearch();
    if (isViewActive("detail")) renderDetail();
    if (isViewActive("admin")) { renderSheetSelector(); renderSheetView(); renderAudit(); }
    if (isViewActive("fields")) renderFieldDefinitions();
  }

  // 監査（読取専用）: 誰が何を変えたかを表示する。2026-09-14 追加。
  export let auditCache = { entries: [], loadedAt: 0 };

  export async function renderAudit() {
    const tbody = document.getElementById("auditRows");
    const countLabel = document.getElementById("auditCount");
    if (!tbody) return;
    const search = normalize(document.getElementById("auditSearch")?.value || "");
    try {
      if (Date.now() - auditCache.loadedAt > 15000) {
        const response = await fetch(`${apiBasePath}audit?limit=100`, { cache: "no-store" });
        const payload = await response.json();
        auditCache = { entries: payload.entries || [], loadedAt: Date.now() };
      }
    } catch {
      tbody.innerHTML = '<tr><td colspan="4">監査ログを読み込めませんでした。</td></tr>';
      return;
    }
    const rows = auditCache.entries.filter((entry) => {
      if (!search) return true;
      const changes = (entry.changes || []).map((change) => `${change.sheet}${change.field}${change.before}${change.after}`).join(" ");
      return normalize(`${entry.user} ${changes}`).includes(search);
    });
    if (countLabel) countLabel.textContent = `${rows.length}件`;
    if (!rows.length) {
      tbody.innerHTML = '<tr><td colspan="4">変更の記録はまだありません。</td></tr>';
      return;
    }
    tbody.innerHTML = rows.map((entry) => {
      const time = String(entry.ts || "").replace("T", " ").slice(0, 19);
      const changes = (entry.changes || []).map((change) => {
        const target = [change.sheet, change.field].filter(Boolean).join(" / ");
        const diff = [change.before, change.after].filter((value) => value !== undefined && value !== null && value !== "").join(" → ");
        return `${escapeHtml(target)}${diff ? `：${escapeHtml(diff)}` : ""}`;
      }).join("<br>") || "-";
      return `<tr><td>${escapeHtml(time)}</td><td>${escapeHtml(String(entry.user || "unknown"))}</td><td>${escapeHtml(String(entry.endpoint || ""))}</td><td>${changes}</td></tr>`;
    }).join("");
  }

  export function renderSourceSummary() {
    $("#sourceSummary").textContent = apiMode ? "アプリ入力 → ODS保存" : "アプリ入力 → 保存候補";
  }

  export function renderSaveStatus() {
    const status = $("#saveStatus");
    const button = $("#saveAllChanges");
    const errorBanner = $("#saveErrorBanner");
    const count = Object.keys(state.notes).length;
    const hasFieldDefinitionChanges = Boolean(state.saveStatus.fieldDefinitionsDirty);
    const dirty = count > 0 || hasFieldDefinitionChanges;
    if (button) button.disabled = !dirty || state.saveStatus.state === "saving";
    if (!status) return;
    status.className = `save-status ${state.saveStatus.state || ""}`.trim();
    if (state.saveStatus.state === "saving") {
      status.textContent = "保存中...";
    } else if (state.saveStatus.state === "error") {
      status.textContent = `保存失敗 ${formatTime(state.saveStatus.at)}`;
    } else if (state.saveStatus.state === "conflict") {
      status.textContent = "他の人の変更を取り込みました（再保存してください）";
    } else if (dirty) {
      status.textContent = `未保存の変更あり ${count + (hasFieldDefinitionChanges ? 1 : 0)}件`;
      status.className = "save-status pending";
    } else if (state.saveStatus.at) {
      status.textContent = `最終保存 ${formatTime(state.saveStatus.at)}`;
      status.className = "save-status saved";
    } else {
      status.textContent = "変更なし";
    }
    if (errorBanner) {
      const hasError = state.saveStatus.state === "error" || state.saveStatus.state === "conflict";
      errorBanner.hidden = !hasError;
      const conflict = state.saveStatus.state === "conflict";
      errorBanner.textContent = hasError
        ? (conflict
            ? `他の人が先に保存していました。最新の内容を読み込みました。あなたの変更は画面上に残っています。${state.saveStatus.error ? ` ${state.saveStatus.error}` : ""}`
            : `ODSデータベースへ保存できませんでした。未保存の変更は画面上に残っています。${state.saveStatus.error ? `原因: ${state.saveStatus.error}` : ""}`)
        : "";
    }
  }

  export function applyApiModeUi() {
    if (!apiMode) return;
    $("#exportNotesButton").style.display = "none";
    const importLabel = $("#importNotesInput")?.closest("label");
    if (importLabel) importLabel.style.display = "none";
  }

  export function renderDashboard() {
    const metrics = [
      ["代表マスター", rows.reps.length],
      ["現在帳", rows.current.length],
      ["過去帳", rows.past.length],
      ["法事履歴", rows.memorial.length],
      ["各種申込", rows.annual.length],
    ];
    $("#metricGrid").innerHTML = metrics.map(([label, value]) => `<div class="metric"><span>${escapeHtml(label)}</span><strong>${value}</strong></div>`).join("");

    const allChecks = [...data.integrityChecks, ...data.relationshipChecks];
    const allOk = allChecks.every((item) => item.status === "OK");
    $("#overallStatus").className = `pill ${allOk ? "ok" : "bad"}`;
    $("#overallStatus").textContent = allOk ? "漏れ検査 OK" : "要確認あり";

    $("#integrityRows").innerHTML = data.integrityChecks.map((check) => `
      <tr>
        <td>${escapeHtml(check.sheet)}</td>
        <td>${check.expected}</td>
        <td>${check.actual}</td>
        <td>${statusPill(check.status)}</td>
      </tr>
    `).join("");

    $("#relationshipRows").innerHTML = data.relationshipChecks.map((check) => `
      <tr>
        <td>${escapeHtml(check.sheet)}</td>
        <td class="wrap">${escapeHtml(check.check)}</td>
        <td>${check.missing}</td>
        <td>${statusPill(check.status)}</td>
      </tr>
    `).join("");

    $("#sheetMetaRows").innerHTML = data.sheetMeta.map((meta) => `
      <tr>
        <td>${escapeHtml(meta.sheet)}</td>
        <td>${meta.rows}</td>
        <td>${meta.headers}</td>
        <td>${meta.nonEmptyCellsData ?? meta.nonEmptyCells}</td>
        <td><button class="mini-button" data-open-sheet="${escapeAttr(meta.sheet)}">開く</button></td>
      </tr>
    `).join("");
    document.querySelectorAll("[data-open-sheet]").forEach((button) => {
      button.addEventListener("click", () => {
        state.sheetName = button.dataset.openSheet;
        state.sheetPage = 1;
        setView("admin");
        renderSheetSelector();
        renderSheetView();
      });
    });
  }
