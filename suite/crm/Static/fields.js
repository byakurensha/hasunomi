// 入力控件・項目定義・シートメタ（自動分割・ロジック変更なし）

import { addressAssistButtons, bindAddressAssistControls } from "./address.js?v=20261218-1";
import { japaneseEraYear } from "./date.js?v=20261218-1";
import { renderAll } from "./render-dashboard.js?v=20261218-1";
import { fieldEditKey, markDirty, saveAddRecord, saveDeleteCandidate, saveFieldEdit } from "./save-queue.js?v=20261218-1";
import { DEFAULT_ID_FIELDS, SHEET_ID_FIELDS, apiMode, defaultFieldSheets, fieldDefinitionStorageKey, fieldSheets, rows, sheetHeaders, sheets, state } from "./state.js?v=20261218-1";
import { loadSaveStatus, noteStorageKey, persistNotes } from "./storage.js?v=20261218-1";
import { escapeAttr, escapeHtml, inferFieldType, normalizeFieldType, noteDigest } from "./util.js?v=20261218-1";

  export function renderFieldGrid(sheetName, row, rowId, options = {}) {
    const editable = options.editable !== false;
    const management = options.management === true;
    const sourceSheet = sourceSheetName(sheetName);
    const className = options.className || "field-grid";
    const itemClassName = options.itemClassName || "field";
    const fields = displayFieldsForSheet(sheetName, row, management);
    return `
      <div class="${escapeAttr(className)}">
        ${fields.map((field) => {
          const value = recordValue(sourceSheet, row, field, rowId);
          // 2026-10-07: 競合検出の基準値（data-current-value）は「ODS 読み込み時点の値」。
          // recordValue は未保存の編集を含むため、連続編集で基準がずれて自分自身の
          // 保存が 409 になっていた。ローカル編集は state.rows を変更しないので、
          // row[field] が読み込み時点の値そのもの。
          const baseline = row[field] ?? "";
          return `
            <div class="${escapeAttr(`${itemClassName} ${wideFieldClass(field)}`.trim())}">
              <span>${escapeHtml(field)}</span>
              <strong class="${value === "" ? "blank-value" : ""}">${value === "" ? "&nbsp;" : escapeHtml(value)}</strong>
              ${editable ? fieldCorrectionControl(sheetName, rowId, field, baseline) : ""}
            </div>
          `;
        }).join("")}
      </div>
    `;
  }

  export function displayFieldsForSheet(sheetName, row, management = false) {
    const definitions = state.fieldDefinitions[sheetName] || [];
    const visibleFields = definitions
      .filter((definition) => isActiveDefinition(definition) && shouldShowRecordField(definition.fieldName, management) && !isRoutineHiddenField(sheetName, definition.fieldName) && definition.visible !== false)
      .map((definition) => definition.fieldName);
    const extraFields = Object.keys(row).filter((field) => shouldShowRecordField(field, management) && !isRoutineHiddenField(sheetName, field) && !visibleFields.includes(field));
    return [...visibleFields, ...extraFields];
  }

  export function sourceSheetName(title) {
    if (sheets[title]) return title;
    if (title === "過去帳から省く候補") return "過去帳明細";
    return title;
  }

  export function wideFieldClass(field) {
    return ["住所", "備考", "メモ", "元データ内容", "法要履歴", "納骨備考", "別住所"].some((word) => field.includes(word)) ? "full" : "";
  }

  export function shouldShowRecordField(key, management = false) {
    if (key.startsWith("__")) return false;
    return true;
  }

  // 2026-10-07: SHEET_ID_FIELDS / DEFAULT_ID_FIELDS の定義はファイル冒頭の
  // 起動処理より前に移動した（TDZ 修正・同じ規則）。
  export function rowPrimaryId(row, index, sheetName = "") {
    const candidates = SHEET_ID_FIELDS[sheetName] || DEFAULT_ID_FIELDS;
    const field = candidates.find((key) => row[key]);
    return field ? row[field] : `row-${row.__odsRowNumber || row.__rowIndex || index + 1}`;
  }

  export function recordValue(sheetName, row, fieldName, rowId = "") {
    if (!row || !fieldName) return "";
    const sourceSheet = sourceSheetName(sheetName);
    const id = rowId || rowPrimaryId(row, 0);
    const saved = state.notes[fieldEditKey(sourceSheet, id, fieldName)];
    if (saved?.targetType === "項目修正") return saved.newValue ?? "";
    return row[fieldName] ?? "";
  }

  export function recordText(sheetName, row) {
    if (!row) return "";
    const sourceSheet = sourceSheetName(sheetName);
    const fields = [...new Set([...fieldNamesForSheet(sourceSheet), ...Object.keys(row)])];
    const rowId = rowPrimaryId(row, 0, sourceSheet);
    return fields.map((field) => recordValue(sourceSheet, row, field, rowId)).join(" ");
  }

  export function fieldCorrectionControl(sheetName, rowId, fieldName, currentValue) {
    if (!isFieldEditable(fieldName, sheetName)) return "";
    const key = fieldEditKey(sheetName, rowId, fieldName);
    const saved = state.notes[key];
    return `
      <div class="field-edit">
        <label>修正後
          ${fieldInputControl(sheetName, fieldName, saved?.newValue || "", {
            className: "edit-input",
            dataAttrs: `data-field-edit-input="${escapeAttr(key)}" data-sheet-name="${escapeAttr(sheetName)}" data-row-id="${escapeAttr(rowId)}" data-field-name="${escapeAttr(fieldName)}" data-current-value="${escapeAttr(currentValue)}"`,
            placeholder: "修正後の値",
          })}
          ${addressAssistButtons(fieldName, "field-edit", sheetName)}
        </label>
        <button class="mini-button" data-save-field-edit="${escapeAttr(key)}">未保存変更に追加</button>
        ${saved ? `<span class="edit-saved">保存予定</span>` : ""}
      </div>
    `;
  }

  export function fieldInputControl(sheetName, fieldName, value = "", options = {}) {
    const choices = choicesForField(fieldName);
    const className = options.className || "input";
    const dataAttrs = options.dataAttrs || "";
    const placeholder = options.placeholder || fieldName;
    if (choices) {
      return `
        <select class="${escapeAttr(className)}" ${dataAttrs}>
          ${choices.map((choice) => `<option value="${escapeAttr(choice)}" ${String(value) === choice ? "selected" : ""}>${choice ? escapeHtml(choiceLabel(fieldName, choice)) : " "}</option>`).join("")}
        </select>
      `;
    }
    if (isMultilineField(fieldName)) {
      return `
        <textarea
          class="${escapeAttr(`${className} multiline-input`)}"
          ${dataAttrs}
          placeholder="${escapeAttr(placeholder)}"
          rows="4"
        >${escapeHtml(value)}</textarea>
      `;
    }
    return `
      <input
        class="${escapeAttr(className)}"
        ${dataAttrs}
        value="${escapeAttr(value)}"
        placeholder="${escapeAttr(placeholder)}"
      >
    `;
  }

  export function isMultilineField(fieldName) {
    return ["備考", "メモ", "元データ内容", "法要履歴"].some((word) => String(fieldName || "").includes(word));
  }

  export function choicesForField(fieldName) {
    if (fieldName === "命日年") return deathYearChoices();
    if (fieldName === "命日月") return ["", ...Array.from({ length: 12 }, (_, index) => String(index + 1))];
    if (fieldName === "命日日") return ["", ...Array.from({ length: 31 }, (_, index) => String(index + 1))];
    if (fieldName === "行年") return ["", ...Array.from({ length: 121 }, (_, index) => String(index))];
    if (fieldName === "納骨区分") return ["", "納骨堂", "共同墓", "なし"];
    if (fieldName === "実施状態" || fieldName === "申込状態") return ["×", "◯"];
    return null;
  }

  export function choiceLabel(fieldName, value) {
    if (fieldName === "命日年" && value) {
      const era = japaneseEraYear(Number(value));
      return era ? `${value}年 / ${era}` : `${value}年`;
    }
    return value;
  }

  export function deathYearChoices() {
    const years = rows.past.map((row) => Number(row["命日年"])).filter((year) => Number.isFinite(year) && year > 0);
    const currentYear = new Date().getFullYear();
    const minYear = years.length ? Math.min(...years) : currentYear - 150;
    const choices = [""];
    for (let year = currentYear; year >= minYear; year -= 1) choices.push(String(year));
    return choices;
  }

  export function isFieldEditable(fieldName, sheetName = "") {
    if (!fieldName) return false;
    if (isProtectedField(fieldName)) return false;
    const definition = fieldDefinitionByName(sheetName, fieldName);
    if (definition) return isActiveDefinition(definition) && definition.editable !== false;
    return true;
  }

  export function isAddFieldEditable(fieldName, sheetName) {
    if (!fieldName) return false;
    if (isProtectedField(fieldName)) return false;
    if (fieldName === "代表者名") return false;
    const definition = fieldDefinitionByName(sheetName, fieldName);
    if (definition) return isActiveDefinition(definition) && definition.editable !== false;
    return true;
  }

  export function bindFieldEditControls() {
    document.querySelectorAll("[data-save-field-edit]").forEach((button) => {
      button.addEventListener("click", () => saveFieldEdit(button.dataset.saveFieldEdit));
    });
    bindAddressAssistControls();
  }

  export function bindAddRecordControls() {
    document.querySelectorAll("[data-save-add-record]").forEach((button) => {
      button.addEventListener("click", () => saveAddRecord(button.dataset.saveAddRecord));
    });
    bindAddressAssistControls();
  }

  export function bindRecordActionControls() {
    document.querySelectorAll("[data-delete-record-candidate]").forEach((button) => {
      button.addEventListener("click", () => saveDeleteCandidate(button));
    });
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

  export function fieldNamesForSheet(sheetName) {
    const definitions = state.fieldDefinitions[sheetName] || [];
    if (definitions.length) return definitions.filter(isActiveDefinition).map((definition) => definition.fieldName);
    return sheetHeaders(sheetName);
  }

  export function fieldDefinitionByName(sheetName, fieldName) {
    if (!sheetName) return null;
    return (state.fieldDefinitions[sheetName] || []).find((definition) => definition.fieldName === fieldName) || null;
  }

  export function isProtectedField(fieldName) {
    return fieldName.includes("ID") || ["取込元", "取込元行", "元ID/番号", "状態", "状態更新日時", "状態更新理由", "__rowIndex", "__odsRowNumber"].includes(fieldName);
  }

  export function isRoutineHiddenField(sheetName, fieldName) {
    if (isProtectedField(fieldName)) return true;
    return sheetName !== "代表マスター" && fieldName === "代表者名";
  }

  export function isActiveDefinition(definition) {
    return definition && definition.status !== "無効";
  }

  export function loadFieldDefinitions() {
    if (!apiMode) {
      try {
        const saved = JSON.parse(localStorage.getItem(fieldDefinitionStorageKey) || "{}");
        return mergeFieldDefinitions(saved);
      } catch {
        return mergeFieldDefinitions({});
      }
    }
    // apiMode: ODS の定義が正本。ただし**未保存の変更がある**ときだけ退避を使う
    let pending = null;
    try {
      const draft = JSON.parse(sessionStorage.getItem(fieldDefinitionStorageKey) || "null");
      if (draft && loadSaveStatus().fieldDefinitionsDirty) {
        state.fieldDefinitionVersion = draft.version ?? null;
        return mergeFieldDefinitions(draft.definitions);
      }
      pending = JSON.parse(localStorage.getItem(fieldDefinitionStorageKey) || "null");
    } catch {
      pending = null;
    }
    if (loadSaveStatus().fieldDefinitionsDirty) {
      // 旧形式は変更前の版が不明。最新の版とみなして送信しない。
      state.fieldDefinitionVersion = null;
      if (pending) return mergeFieldDefinitions(pending);
    }
    return mergeFieldDefinitions({});
  }

  export function mergeFieldDefinitions(saved) {
    const result = {};
    const odsDefinitions = fieldDefinitionsFromOds();
    fieldSheets.forEach((sheetName) => {
      const savedDefinitions = Array.isArray(saved[sheetName]) ? saved[sheetName] : [];
      const savedByName = new Map(savedDefinitions.map((definition) => [definition.fieldName, definition]));
      const odsBase = odsDefinitions[sheetName] || [];
      const headerBase = sheetHeaders(sheetName)
        .filter((fieldName) => shouldShowRecordField(fieldName, false))
        .map((fieldName, index) => ({
          fieldName,
          visible: true,
          editable: !isProtectedField(fieldName),
          required: false,
          type: inferFieldType(fieldName),
          description: "",
          custom: false,
          order: index + 1,
        }));
      const baseSource = odsBase.length ? odsBase : headerBase;
      const baseFieldSet = new Set(baseSource.map((definition) => definition.fieldName));
      const base = baseSource.map((baseDefinition, index) => {
        const fieldName = baseDefinition.fieldName;
        const savedDefinition = savedByName.get(fieldName) || {};
        return {
          fieldName,
          visible: savedDefinition.visible ?? baseDefinition.visible,
          editable: isProtectedField(fieldName) ? false : (savedDefinition.editable ?? baseDefinition.editable),
          required: savedDefinition.required ?? baseDefinition.required,
          type: savedDefinition.type || baseDefinition.type || inferFieldType(fieldName),
          description: savedDefinition.description ?? baseDefinition.description ?? "",
          custom: Boolean(baseDefinition.custom),
          status: savedDefinition.status || baseDefinition.status || "有効",
          order: Number(savedDefinition.order || baseDefinition.order || index + 1),
        };
      });
      const custom = savedDefinitions
        .filter((definition) => definition.custom && definition.fieldName && !baseFieldSet.has(definition.fieldName))
        .map((definition, index) => ({
          fieldName: definition.fieldName,
          visible: definition.visible !== false,
          editable: definition.editable !== false,
          required: Boolean(definition.required),
          type: definition.type || inferFieldType(definition.fieldName),
          description: definition.description || "",
          custom: true,
          status: definition.status || "有効",
          order: Number(definition.order || base.length + index + 1),
        }));
      result[sheetName] = [...base, ...custom].sort((a, b) => a.order - b.order);
    });
    return result;
  }

  export function fieldSheetsFromOds() {
    const names = rows.fieldDefinitions
      .map((row) => row["対象シート"])
      .filter((name, index, list) => name && list.indexOf(name) === index && sheets[name]);
    return names.length ? names : defaultFieldSheets;
  }

  export function fieldDefinitionsFromOds() {
    const grouped = {};
    rows.fieldDefinitions.forEach((row, index) => {
      const sheetName = row["対象シート"];
      const fieldName = row["項目名"];
      if (!sheetName || !fieldName || !sheets[sheetName]) return;
      if (!grouped[sheetName]) grouped[sheetName] = [];
      grouped[sheetName].push({
        fieldName,
        visible: !["非表示", "しない", "false", "FALSE", "0"].includes(String(row["表示"] || "")),
        editable: ["可", "可能", "する", "true", "TRUE", "1"].includes(String(row["修正入力"] || "")),
        required: ["必須", "true", "TRUE", "1"].includes(String(row["必須"] || "")),
        type: normalizeFieldType(row["入力形式"] || inferFieldType(fieldName)),
        description: row["説明"] || "",
        custom: row["ODS列"] && row["ODS列"] !== "既存列",
        status: row["状態"] === "無効" ? "無効" : "有効",
        order: Number(row["順番"] || index + 1),
      });
    });
    Object.values(grouped).forEach((definitions) => definitions.sort((a, b) => a.order - b.order));
    return grouped;
  }

  export function persistFieldDefinitions() {
    // 2026-09-14 修正: apiMode（本番）では何も保存しておらず、**未保存の項目定義変更が
    // 再読込で消えていた**（通常の編集ノートは localStorage に残るため非対称だった）。
    // 「まだ保存していない変更」の退避として常に書く。読み込み側は未保存フラグが
    // 立っているときだけ使う（古い退避で本番の定義を巻き戻さないため）。
    try {
      if (apiMode) {
        sessionStorage.setItem(fieldDefinitionStorageKey, JSON.stringify({
          version: state.fieldDefinitionVersion, definitions: state.fieldDefinitions,
        }));
      } else localStorage.setItem(fieldDefinitionStorageKey, JSON.stringify(state.fieldDefinitions));
    } catch {
      /* 容量不足などは無視（保存は ODS が正本） */
    }
  }
