// メール配信一覧・CSV 出力（自動分割・ロジック変更なし）

import { recordValue } from "./fields.js?v=20261218-1";
import { currentAnnualSearchRecords, representativeAddress1, representativeAddress2 } from "./search.js?v=20261218-1";
import { byRep, state } from "./state.js?v=20261218-1";
import { $, csvCell, escapeHtml, timestampForFile } from "./util.js?v=20261218-1";

  export function addAnnualResultsToMailingList() {
    const existing = new Set(state.mailingListRepIds);
    let added = 0;
    currentAnnualSearchRecords().forEach((item) => {
      const repId = item.rep["代表ID"];
      if (!repId || existing.has(repId)) return;
      existing.add(repId);
      state.mailingListRepIds.push(repId);
      added += 1;
    });
    state.mailingListOpen = true;
    renderMailingListPanel();
    if (!added) return;
  }

  export function toggleMailingListPreview() {
    state.mailingListOpen = !state.mailingListOpen;
    renderMailingListPanel();
  }

  export function clearMailingList() {
    state.mailingListRepIds = [];
    state.mailingListOpen = false;
    renderMailingListPanel();
  }

  export function renderMailingListPanel() {
    const records = mailingListRecords();
    $("#mailingListCount").textContent = `${records.length}件`;
    $("#toggleMailingList").textContent = state.mailingListOpen ? "送付リストを閉じる" : "送付リストを確認";
    $("#downloadMailingCsv").disabled = !records.length;
    $("#clearMailingList").disabled = !records.length;
    const preview = $("#mailingListPreview");
    preview.hidden = !state.mailingListOpen;
    if (!state.mailingListOpen) return;
    preview.innerHTML = records.length ? `
      <div class="small">CSV出力項目: 郵便番号 / 住所1 / 住所2 / 名前</div>
      <div class="mailing-preview-list">
        ${records.map(({ rep, repId }) => `
          <div class="mailing-preview-row">
            <strong>${escapeHtml(recordValue("代表マスター", rep, "郵便番号", repId))}</strong>
            <span>${escapeHtml([representativeAddress1(rep, repId), representativeAddress2(rep, repId), recordValue("代表マスター", rep, "代表者名", repId)].filter(Boolean).join(" / "))}</span>
          </div>
        `).join("")}
      </div>
    ` : `<div class="empty">送付リストは空です。検索結果を追加してください。</div>`;
  }

  export function mailingListRecords() {
    const seen = new Set();
    return state.mailingListRepIds
      .filter((repId) => {
        if (seen.has(repId)) return false;
        seen.add(repId);
        return byRep.has(repId);
      })
      .map((repId) => ({ repId, rep: byRep.get(repId).rep }));
  }

  export function downloadMailingCsv() {
    const records = mailingListRecords();
    if (!records.length) {
      alert("送付リストが空です。");
      return;
    }
    const header = ["郵便番号", "住所1", "住所2", "名前"];
    const lines = [
      header,
      ...records.map(({ rep, repId }) => [
        recordValue("代表マスター", rep, "郵便番号", repId),
        representativeAddress1(rep, repId),
        representativeAddress2(rep, repId),
        recordValue("代表マスター", rep, "代表者名", repId),
      ]),
    ].map((row) => row.map(csvCell).join(",")).join("\r\n");
    const blob = new Blob(["\ufeff" + lines + "\r\n"], { type: "text/csv;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `mailing-address-list-${timestampForFile()}.csv`;
    link.click();
    URL.revokeObjectURL(url);
  }
