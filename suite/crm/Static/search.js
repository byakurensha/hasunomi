// 検索画面（代表・故人・法要・年次）（自動分割・ロジック変更なし）

import { setView, syncRoute } from "./app-main.js?v=20261218-1";
import { formatDeathDate } from "./date.js?v=20261218-1";
import { isAncestorRow, renderDetail } from "./detail.js?v=20261218-1";
import { recordText, recordValue } from "./fields.js?v=20261218-1";
import { renderMailingListPanel } from "./mailing.js?v=20261218-1";
import { apiBasePath, apiMode, byRep, fixedChecks, rows, state } from "./state.js?v=20261218-1";
import { $, annualStatusForRepresentative, annualStatusSummary, deceasedName, escapeAttr, escapeHtml, normalize, rowText } from "./util.js?v=20261218-1";

  export function filteredRepresentatives() {
    const query = normalize(state.representativeSearch);
    const items = Array.from(byRep.values()).filter((item) => {
      const matchesQuery = !query || representativeSearchText(item).includes(query);
      if (!matchesQuery) return false;
      if (state.representativeFilter === "hasPast") return item.past.length > 0;
      if (state.representativeFilter === "hasAnnual") return item.annual.length > 0;
      return true;
    });
    // 2026-09-14 改修: ODS の並び順のままだと探しにくいので、ふりがな順（無ければ氏名）に並べる。
    // normalize() がカタカナ→ひらがなに寄せるので、かな表記の揺れも同じ並びになる。
    return items
      .map((item, index) => ({ item, index, key: normalize(item.rep["ふりがな"] || item.rep["代表者名"] || "") }))
      .sort((left, right) => {
        if (left.key && right.key && left.key !== right.key) return left.key < right.key ? -1 : 1;
        return left.index - right.index;
      })
      .map((entry) => entry.item);
  }

  export function representativeSearchText(item) {
    return normalize([
      recordText("代表マスター", item.rep),
      ...item.current.map((row) => recordText("現在帳明細", row)),
      ...item.past.map((row) => recordText("過去帳明細", row)),
      ...item.memorial.map((row) => recordText("法要履歴", row)),
      ...item.annual.map((row) => recordText("年次申込", row)),
    ].join(" "));
  }

  export function initializeSearchFilters() {
    // 2026-12-14: 法事予定検索は「法事連絡リスト」へ作り直したため、項目ごとの
    // ○/× 履歴フィルタ（memorialHistoryFilters）は廃止。年次側は従来どおり。
    fixedChecks.annual.items.forEach(([name]) => {
      if (!(name in state.annualSearchFilters)) state.annualSearchFilters[name] = "";
    });
  }

  export function renderPastSearch() {
    const records = deceasedSearchRecords().filter((record) => {
      const query = normalize(state.pastSearch);
      if (!query) return true;
      return normalize([
        recordValue("過去帳明細", record.past, "俗名", record.pastId),
        recordValue("過去帳明細", record.past, "俗名ふりがな", record.pastId),
        recordValue("過去帳明細", record.past, "戒名", record.pastId),
        recordValue("過去帳明細", record.past, "戒名ふりがな", record.pastId),
        formatDeathDate(record.past),
        recordValue("過去帳明細", record.past, "行年", record.pastId),
        recordValue("過去帳明細", record.past, "代表者との関係", record.pastId),
        recordValue("過去帳明細", record.past, "納骨区分", record.pastId),
        recordValue("過去帳明細", record.past, "備考", record.pastId),
        recordValue("代表マスター", record.rep, "代表者名", record.repId),
        recordValue("代表マスター", record.rep, "郵便番号", record.repId),
        representativeAddressDisplay(record.rep, record.repId),
        recordValue("代表マスター", record.rep, "代表電話番号", record.repId),
      ].join(" ")).includes(query);
    });
    $("#pastSearchCount").textContent = `${records.length} / ${deceasedSearchRecords().length}件`;
    $("#pastSearchRows").innerHTML = records.length ? records.map((record) => `
      <tr>
        <td class="cell-p p-name">${escapeHtml(deceasedName(record.past))}</td>
        <td class="cell-p">${escapeHtml(recordValue("過去帳明細", record.past, "戒名", record.pastId))}</td>
        <td class="cell-p">${escapeHtml(formatDeathDate(record.past))}</td>
        <td class="cell-p">${escapeHtml(recordValue("過去帳明細", record.past, "行年", record.pastId))}</td>
        <td class="cell-s" data-label="代表者">${escapeHtml(recordValue("代表マスター", record.rep, "代表者名", record.repId))}</td>
        <td class="cell-s" data-label="郵便番号">${escapeHtml(recordValue("代表マスター", record.rep, "郵便番号", record.repId))}</td>
        <td class="cell-s addr-cell" data-label="住所">${escapeHtml(representativeAddressDisplay(record.rep, record.repId))}</td>
        <td class="cell-s" data-label="電話">${escapeHtml(recordValue("代表マスター", record.rep, "代表電話番号", record.repId))}</td>
        <td class="cell-a"><button class="mini-button primary" data-open-detail-tab="past" data-open-rep="${escapeAttr(record.repId)}">詳細</button></td>
      </tr>
    `).join("") : `<tr><td colspan="9">該当する故人はありません。</td></tr>`;
    bindSearchResultButtons();
  }

  // 2026-12-14: renderMemorialSearch は「法事連絡リスト」へ作り直し
  // Static/houji-list.js へ移設した（実施済み判定・回忌計算は共有関数を再利用）。

  export function renderAnnualSearch() {
    renderConditionSelects("annualSearchFilters", fixedChecks.annual.items, state.annualSearchFilters, "data-annual-search-filter");
    document.querySelectorAll("[data-annual-search-filter]").forEach((select) => {
      select.addEventListener("change", () => {
        state.annualSearchFilters[select.dataset.annualSearchFilter] = select.value;
        renderAnnualSearch();
      });
    });
    const activeAnnual = activeFilterEntries(state.annualSearchFilters);
    const records = currentAnnualSearchRecords();
    $("#annualSearchCount").textContent = `${records.length} / ${rows.reps.length}件`;
    $("#annualSearchRows").innerHTML = records.length ? records.map((item) => {
      const rep = item.rep;
      const repId = rep["代表ID"];
      return `
        <tr>
          <td class="cell-p p-name">${escapeHtml(recordValue("代表マスター", rep, "代表者名", repId))}</td>
          <td class="cell-s" data-label="郵便番号">${escapeHtml(recordValue("代表マスター", rep, "郵便番号", repId))}</td>
          <td class="cell-s addr-cell" data-label="住所">${escapeHtml(representativeAddressDisplay(rep, repId))}</td>
          <td class="cell-s" data-label="電話">${escapeHtml(recordValue("代表マスター", rep, "代表電話番号", repId))}</td>
          <td class="cell-s" data-label="申込状況">${escapeHtml(annualStatusSummary(item, activeAnnual))}</td>
          <td class="cell-a"><button class="mini-button primary" data-open-detail-tab="annual" data-open-rep="${escapeAttr(repId)}">詳細</button></td>
        </tr>
      `;
    }).join("") : `<tr><td colspan="6">該当する代表者はありません。</td></tr>`;
    bindSearchResultButtons();
    renderMailingListPanel();
  }

  export function currentAnnualSearchRecords() {
    const activeAnnual = activeFilterEntries(state.annualSearchFilters);
    return Array.from(byRep.values()).filter((item) => (
      activeAnnual.every(([name, value]) => annualStatusForRepresentative(item, name) === value)
    ));
  }

  export function renderConditionSelects(containerId, items, values, attrName) {
    $(`#${containerId}`).innerHTML = items.map(([name]) => `
      <label>${escapeHtml(name)}
        <select class="input" ${attrName}="${escapeAttr(name)}">
          <option value="" ${!values[name] ? "selected" : ""}>指定なし</option>
          <option value="maru" ${values[name] === "maru" ? "selected" : ""}>○</option>
          <option value="batsu" ${values[name] === "batsu" ? "selected" : ""}>×</option>
        </select>
      </label>
    `).join("");
  }

  export function activeFilterEntries(filters) {
    return Object.entries(filters).filter(([, value]) => value);
  }

  export function deceasedSearchRecords() {
    return rows.past.filter((past) => !isAncestorRow(past)).map((past) => {
      const repId = past["代表ID"];
      const repItem = byRep.get(repId);
      return {
        past,
        pastId: past["過去帳ID"],
        repId,
        repItem,
        rep: repItem?.rep || {},
        memorialRows: (repItem?.memorial || []).filter((row) => row["過去帳ID"] === past["過去帳ID"]),
      };
    }).filter((record) => record.repItem);
  }

  export function representativeAddress1(rep, repId) {
    return recordValue("代表マスター", rep, "代表住所1", repId) || recordValue("代表マスター", rep, "代表住所", repId);
  }

  export function representativeAddress2(rep, repId) {
    return recordValue("代表マスター", rep, "代表住所2", repId);
  }

  export function representativeAddressDisplay(rep, repId) {
    return [representativeAddress1(rep, repId), representativeAddress2(rep, repId)].filter(Boolean).join(" ");
  }

  export function bindSearchResultButtons() {
    document.querySelectorAll("[data-open-detail-tab][data-open-rep]").forEach((button) => {
      button.addEventListener("click", () => {
        state.selectedRepresentativeId = button.dataset.openRep;
        state.detailTab = button.dataset.openDetailTab;
        if (button.dataset.openSubject) state.memorialSubjectId = button.dataset.openSubject;
        setView("detail");
      });
    });
    document.querySelectorAll("[data-download-memorial-pdf]").forEach((button) => {
      button.addEventListener("click", () => downloadMemorialPdf(button.dataset.downloadMemorialPdf));
    });
  }

  export function downloadMemorialPdf(pastId) {
    if (!apiMode) {
      alert("PDF作成はサーバー接続（APIモード）で利用できます。");
      return;
    }
    if (!pastId) {
      alert("PDF作成対象が見つかりません。");
      return;
    }
    const url = new URL(`${apiBasePath}memorial-pdf`, window.location.origin);
    url.searchParams.set("pastId", pastId);
    window.location.href = url.toString();
  }

  export function refreshRepresentativeSearchText() {
    byRep.forEach((item) => {
      item.searchText = [
        rowText(item.rep),
        ...item.current.map((row) => recordText("現在帳明細", row)),
        ...item.past.map((row) => recordText("過去帳明細", row)),
        ...item.memorial.map((row) => recordText("法要履歴", row)),
        ...item.annual.map((row) => recordText("年次申込", row)),
      ].join(" ");
    });
  }

  export function moveRepresentative(direction) {
    const list = filteredRepresentatives();
    const currentIndex = list.findIndex((item) => item.rep["代表ID"] === state.selectedRepresentativeId);
    const nextIndex = Math.min(Math.max(currentIndex + direction, 0), list.length - 1);
    if (list[nextIndex]) {
      state.selectedRepresentativeId = list[nextIndex].rep["代表ID"];
      renderDetail();
      syncRoute("push");
    }
  }
