// 代表者一覧・代表追加（自動分割・ロジック変更なし）

import { addressAssistButtons, bindAddressAssistControls } from "./address.js?v=20261218-1";
import { setView } from "./app-main.js?v=20261218-1";
import { fieldDefinitionByName, fieldInputControl, fieldNamesForSheet, isActiveDefinition, isProtectedField, recordValue, wideFieldClass } from "./fields.js?v=20261218-1";
import { filteredRepresentatives, representativeAddressDisplay } from "./search.js?v=20261218-1";
import { rows, state } from "./state.js?v=20261218-1";
import { $, completedMemorialCount, escapeAttr, escapeHtml } from "./util.js?v=20261218-1";

  export function renderRepresentatives() {
    const list = filteredRepresentatives();
    $("#representativeCount").textContent = `${list.length} / ${rows.reps.length}件`;
    $("#representativeRows").innerHTML = list.map((item) => {
      const rep = item.rep;
      const id = rep["代表ID"];
      return `
        <tr>
          <td class="cell-p p-name">${escapeHtml(recordValue("代表マスター", rep, "代表者名", id))}</td>
          <td class="cell-s" data-label="郵便番号">${escapeHtml(recordValue("代表マスター", rep, "郵便番号", id))}</td>
          <td class="cell-s addr-cell" data-label="住所">${escapeHtml(representativeAddressDisplay(rep, id))}</td>
          <td class="cell-s" data-label="電話">${escapeHtml(recordValue("代表マスター", rep, "代表電話番号", id))}</td>
          <td class="cell-s" data-label="現在帳">${item.current.length}</td>
          <td class="cell-s" data-label="過去帳">${item.past.length}</td>
          <td class="cell-s" data-label="法事済">${completedMemorialCount(item.memorial)}</td>
          <td class="cell-s" data-label="年次">${item.annual.length}</td>
          <td class="cell-a"><button class="mini-button primary" data-open-rep="${escapeAttr(id)}">詳細</button></td>
        </tr>
      `;
    }).join("");
    document.querySelectorAll("[data-open-rep]").forEach((button) => {
      button.addEventListener("click", () => {
        state.selectedRepresentativeId = button.dataset.openRep;
        setView("detail");
      });
    });
  }

  export function renderRepresentativeAdd() {
    const fields = representativeAddFields();
    $("#representativeAddFields").innerHTML = fields.map((field) => `
      <label class="${wideFieldClass(field)}">${escapeHtml(field)}${field === "代表者名" ? " *" : ""}
          ${fieldInputControl("代表マスター", field, "", {
            className: "input",
            dataAttrs: `data-add-representative-field="${escapeAttr(field)}"`,
            placeholder: field,
          })}
          ${addressAssistButtons(field, "representative-add")}
        </label>
      `).join("");
    bindAddressAssistControls();
  }

  export function representativeAddFields() {
    return fieldNamesForSheet("代表マスター").filter((field) => isRepresentativeAddField(field));
  }

  export function isRepresentativeAddField(fieldName) {
    if (!fieldName) return false;
    if (isProtectedField(fieldName)) return false;
    const definition = fieldDefinitionByName("代表マスター", fieldName);
    if (definition) return isActiveDefinition(definition) && definition.editable !== false;
    return true;
  }
