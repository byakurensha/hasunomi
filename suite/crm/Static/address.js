// 住所アシスト（自動分割・ロジック変更なし）

import { fieldNamesForSheet, isAddFieldEditable } from "./fields.js?v=20261218-1";
import { representativeAddFields } from "./render-representatives.js?v=20261218-1";
import { sheets } from "./state.js?v=20261218-1";
import { cssEscape, escapeAttr, escapeHtml, isAddressField, isZipField, normalizeAddress, normalizeZip, uniqueAddressCandidates, uniqueZipCandidates } from "./util.js?v=20261218-1";

  export function addressAssistButtons(fieldName, context, sheetName = "") {
    if (isZipField(fieldName)) {
      return `
        <div class="address-assist">
          <button class="mini-button" type="button" data-address-assist="zip-to-address" data-address-context="${escapeAttr(context)}" data-address-sheet="${escapeAttr(sheetName)}">郵便番号から住所候補</button>
          <div class="address-assist-result" data-address-result="${escapeAttr(context)}:${escapeAttr(sheetName)}:${escapeAttr(fieldName)}"></div>
        </div>
      `;
    }
    if (isAddressField(fieldName)) {
      return `
        <div class="address-assist">
          <button class="mini-button" type="button" data-address-assist="address-to-zip" data-address-context="${escapeAttr(context)}" data-address-sheet="${escapeAttr(sheetName)}">住所から郵便番号候補</button>
          <div class="address-assist-result" data-address-result="${escapeAttr(context)}:${escapeAttr(sheetName)}:${escapeAttr(fieldName)}"></div>
        </div>
      `;
    }
    return "";
  }

  export function bindAddressAssistControls() {
    document.querySelectorAll("[data-address-assist]").forEach((button) => {
      button.addEventListener("click", () => runAddressAssist(button));
    });
    document.querySelectorAll("[data-address-apply]").forEach((button) => {
      button.addEventListener("click", () => applyAddressCandidate(button));
    });
  }

  export function runAddressAssist(button) {
    const context = button.dataset.addressContext || "";
    const sheetName = button.dataset.addressSheet || "";
    const field = button.closest("label")?.querySelector("input, textarea, select")?.dataset.fieldName
      || button.closest("label")?.querySelector("[data-add-representative-field]")?.dataset.addRepresentativeField
      || button.closest("label")?.querySelector("[data-add-field]")?.dataset.addField
      || "";
    const sourceInput = addressInputForField(context, sheetName, field);
    const result = button.parentElement?.querySelector(".address-assist-result");
    if (!sourceInput || !result) return;
    const sourceValue = sourceInput.value || sourceInput.dataset.currentValue || "";
    const pairs = localAddressPairs();
    if (button.dataset.addressAssist === "zip-to-address") {
      const zip = normalizeZip(sourceValue);
      if (!zip) {
        renderAddressAssistResult(result, "郵便番号を入力してください。");
        return;
      }
      const candidates = uniqueAddressCandidates(pairs.filter((pair) => pair.zip === zip));
      renderAddressCandidates(result, candidates, context, sheetName, "address");
      return;
    }
    const query = normalizeAddress(sourceValue);
    if (!query || query.length < 3) {
      renderAddressAssistResult(result, "住所を3文字以上入力してください。");
      return;
    }
    const candidates = uniqueZipCandidates(pairs.filter((pair) => pair.normalizedAddress.includes(query) || query.includes(pair.normalizedAddress)));
    renderAddressCandidates(result, candidates, context, sheetName, "zip");
  }

  export function renderAddressAssistResult(container, message) {
    container.innerHTML = `<span class="small">${escapeHtml(message)}</span>`;
  }

  export function renderAddressCandidates(container, candidates, context, sheetName, kind) {
    if (!candidates.length) {
      renderAddressAssistResult(container, "登録済みデータ内に候補なし");
      return;
    }
    container.innerHTML = candidates.slice(0, 5).map((candidate) => `
      <button class="address-candidate" type="button" data-address-apply="${escapeAttr(kind)}" data-address-context="${escapeAttr(context)}" data-address-sheet="${escapeAttr(sheetName)}" data-address-value="${escapeAttr(candidate.value)}">${escapeHtml(candidate.label)}</button>
    `).join("");
    bindAddressAssistControls();
  }

  export function applyAddressCandidate(button) {
    const context = button.dataset.addressContext || "";
    const sheetName = button.dataset.addressSheet || "";
    const kind = button.dataset.addressApply || "";
    const value = button.dataset.addressValue || "";
    const target = kind === "address" ? addressInputForAnyField(context, sheetName, isAddressField) : addressInputForAnyField(context, sheetName, isZipField);
    if (!target) {
      alert(kind === "address" ? "住所欄が見つかりません。" : "郵便番号欄が見つかりません。");
      return;
    }
    target.value = value;
    target.dispatchEvent(new Event("input", { bubbles: true }));
  }

  export function addressInputForField(context, sheetName, fieldName) {
    if (context === "representative-add") {
      return document.querySelector(`[data-add-representative-field="${cssEscape(fieldName)}"]`);
    }
    if (context === "add-record") {
      return document.querySelector(`[data-add-record-input="${cssEscape(sheetName)}"][data-add-field="${cssEscape(fieldName)}"]`);
    }
    if (context === "field-edit") {
      return document.querySelector(`[data-field-edit-input][data-sheet-name="${cssEscape(sheetName)}"][data-field-name="${cssEscape(fieldName)}"]`);
    }
    return null;
  }

  export function addressInputForAnyField(context, sheetName, predicate) {
    const fields = context === "representative-add"
      ? representativeAddFields()
      : context === "add-record"
        ? fieldNamesForSheet(sheetName).filter((field) => isAddFieldEditable(field, sheetName))
        : fieldNamesForSheet(sheetName);
    const field = fields.find(predicate);
    return field ? addressInputForField(context, sheetName, field) : null;
  }

  export function localAddressPairs() {
    const candidates = [];
    Object.entries(sheets).forEach(([sheetName, sheet]) => {
      const headers = sheet.headers || [];
      const zipFields = headers.filter(isZipField);
      const addressFields = headers.filter(isAddressField);
      if (!zipFields.length || !addressFields.length) return;
      sheet.rows.forEach((row) => {
        zipFields.forEach((zipField) => {
          const zip = normalizeZip(row[zipField]);
          if (!zip) return;
          const address = addressFields.map((field) => row[field]).filter(Boolean).join(" ").trim();
          const normalizedAddress = normalizeAddress(address);
          if (!normalizedAddress) return;
          candidates.push({ zip, address, normalizedAddress });
        });
      });
    });
    return candidates;
  }
