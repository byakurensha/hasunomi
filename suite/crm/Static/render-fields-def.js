// 項目定義画面（自動分割・ロジック変更なし）

import { renderDetail } from "./detail.js?v=20261218-1";
import { isProtectedField, persistFieldDefinitions } from "./fields.js?v=20261218-1";
import { renderNotes } from "./render-sheets.js?v=20261218-1";
import { markDirty } from "./save-queue.js?v=20261218-1";
import { fieldSheets, state } from "./state.js?v=20261218-1";
import { persistNotes } from "./storage.js?v=20261218-1";
import { $, escapeAttr, escapeHtml } from "./util.js?v=20261218-1";

  export function renderFieldDefinitions() {
    const sheetName = state.fieldSheetName;
    const definitions = state.fieldDefinitions[sheetName] || [];
    $("#fieldSheetSelector").innerHTML = fieldSheets.map((name) => `<option value="${escapeAttr(name)}">${escapeHtml(name)}</option>`).join("");
    $("#fieldSheetSelector").value = sheetName;
    $("#fieldDefinitionTitle").textContent = sheetName;
    $("#fieldDefinitionCount").textContent = `${definitions.length}項目`;
    $("#fieldDefinitionRows").innerHTML = definitions.map((definition, index) => `
      <tr>
        <td>
          <div class="order-actions">
            <button class="mini-button" data-field-order="up" data-field-index="${index}" ${index === 0 ? "disabled" : ""}>上</button>
            <button class="mini-button" data-field-order="down" data-field-index="${index}" ${index === definitions.length - 1 ? "disabled" : ""}>下</button>
          </div>
        </td>
        <td class="wrap">
          <strong>${escapeHtml(definition.fieldName)}</strong>
          ${definition.custom ? '<span class="pill info">追加</span>' : ""}
          ${definition.status === "無効" ? '<span class="pill bad">無効</span>' : ""}
        </td>
        <td><input type="checkbox" data-field-def-prop="visible" data-field-index="${index}" ${definition.visible ? "checked" : ""}></td>
        <td><input type="checkbox" data-field-def-prop="editable" data-field-index="${index}" ${definition.editable ? "checked" : ""} ${isProtectedField(definition.fieldName) ? "disabled" : ""}></td>
        <td><input type="checkbox" data-field-def-prop="required" data-field-index="${index}" ${definition.required ? "checked" : ""}></td>
        <td>
          <select class="input compact" data-field-def-prop="type" data-field-index="${index}">
            ${fieldTypeOptions(definition.type)}
          </select>
        </td>
        <td>
          <input class="input field-description-input" data-field-def-prop="description" data-field-index="${index}" value="${escapeAttr(definition.description || "")}" placeholder="説明">
        </td>
        <td>
          ${!isProtectedField(definition.fieldName) ? `<button class="mini-button danger" data-remove-field-definition="${index}">${definition.status === "無効" ? "復活" : "削除"}</button>` : '<span class="small">固定</span>'}
        </td>
      </tr>
    `).join("");
    bindFieldDefinitionControls();
  }

  export function fieldTypeOptions(selected) {
    const options = [
      ["text", "テキスト"],
      ["date", "日付"],
      ["phone", "電話"],
      ["address", "住所"],
      ["select", "選択"],
      ["memo", "メモ"],
    ];
    return options.map(([value, label]) => `<option value="${value}" ${selected === value ? "selected" : ""}>${label}</option>`).join("");
  }

  export function bindFieldDefinitionControls() {
    document.querySelectorAll("[data-field-def-prop]").forEach((input) => {
      input.addEventListener("change", () => saveFieldDefinitionProperty(input));
    });
    document.querySelectorAll("[data-field-order]").forEach((button) => {
      button.addEventListener("click", () => moveFieldDefinition(Number(button.dataset.fieldIndex), button.dataset.fieldOrder));
    });
    document.querySelectorAll("[data-remove-field-definition]").forEach((button) => {
      button.addEventListener("click", () => removeFieldDefinition(Number(button.dataset.removeFieldDefinition)));
    });
  }

  export function saveFieldDefinitionProperty(input) {
    const definitions = state.fieldDefinitions[state.fieldSheetName] || [];
    const definition = definitions[Number(input.dataset.fieldIndex)];
    if (!definition) return;
    const prop = input.dataset.fieldDefProp;
    definition[prop] = input.type === "checkbox" ? input.checked : input.value;
    if (isProtectedField(definition.fieldName)) definition.editable = false;
    persistFieldDefinitions();
    markDirty(true);
    renderDetail();
  }

  export function moveFieldDefinition(index, direction) {
    const definitions = state.fieldDefinitions[state.fieldSheetName] || [];
    const nextIndex = direction === "up" ? index - 1 : index + 1;
    if (!definitions[index] || !definitions[nextIndex]) return;
    const current = definitions[index];
    definitions[index] = definitions[nextIndex];
    definitions[nextIndex] = current;
    definitions.forEach((definition, order) => {
      definition.order = order + 1;
    });
    persistFieldDefinitions();
    markDirty(true);
    renderFieldDefinitions();
    renderDetail();
  }

  export function addFieldDefinition() {
    const sheetName = state.fieldSheetName;
    const definitions = state.fieldDefinitions[sheetName] || [];
    const fieldName = $("#newFieldName").value.trim();
    if (!fieldName) {
      alert("追加する項目名を入力してください。");
      return;
    }
    if (fieldName.startsWith("__")) {
      alert("項目名は「__」ではじまれません（内部予約プレフィックスです）。");
      return;
    }
    // サーバは XML に書けない文字を含む項目名を拒否する（列が黙って改名されるため）
    // \ud800-\udfff = 孤立サロゲート（XML に表現不可）
    if (/[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f\u2028\u2029\ud800-\udfff\ufffe\uffff\r]/.test(fieldName)) {
      alert("項目名に保存できない文字（制御文字など）が含まれています。");
      return;
    }
    if (definitions.some((definition) => definition.fieldName === fieldName)) {
      alert("同じ項目名がすでにあります。");
      return;
    }
    const definition = {
      fieldName,
      visible: true,
      editable: true,
      required: false,
      type: $("#newFieldType").value || "text",
      description: $("#newFieldDescription").value.trim(),
      custom: true,
      status: "有効",
      order: definitions.length + 1,
    };
    definitions.push(definition);
    state.fieldDefinitions[sheetName] = definitions;
    recordFieldDefinitionNote(sheetName, definition, "追加");
    persistFieldDefinitions();
    persistNotes();
    markDirty(true);
    $("#newFieldName").value = "";
    $("#newFieldDescription").value = "";
    renderFieldDefinitions();
    renderDetail();
    renderNotes();
  }

  export function removeFieldDefinition(index) {
    const definitions = state.fieldDefinitions[state.fieldSheetName] || [];
    const definition = definitions[index];
    if (!definition || isProtectedField(definition.fieldName)) return;
    definition.status = definition.status === "無効" ? "有効" : "無効";
    definition.visible = definition.status !== "無効";
    if (definition.status === "無効") definition.editable = false;
    recordFieldDefinitionNote(state.fieldSheetName, definition, definition.status === "無効" ? "削除" : "復活");
    persistFieldDefinitions();
    persistNotes();
    markDirty(true);
    renderFieldDefinitions();
    renderDetail();
    renderNotes();
  }

  export function recordFieldDefinitionNote(sheetName, definition, action) {
    const key = `field-definition:${sheetName}:${definition.fieldName}:${Date.now()}`;
    state.notes[key] = {
      targetType: "項目定義",
      targetId: sheetName,
      sheetName,
      fieldName: definition.fieldName,
      label: `${sheetName} / ${definition.fieldName}`,
      status: "fieldDefinition",
      note: `${action}: ${definition.fieldName}`,
      updatedAt: new Date().toISOString(),
    };
  }
