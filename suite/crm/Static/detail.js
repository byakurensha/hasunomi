// 詳細・法要確認・固定項目・行一覧（自動分割・ロジック変更なし）

import { addressAssistButtons } from "./address.js?v=20261218-1";
import { syncRoute } from "./app-main.js?v=20261218-1";
import { bindAttachmentControls, renderAttachmentPanel } from "./attachments.js?v=20261218-1";
import { bindAddRecordControls, bindFieldEditControls, bindRecordActionControls, fieldInputControl, fieldNamesForSheet, isAddFieldEditable, recordValue, renderFieldGrid, rowPrimaryId, sourceSheetName, wideFieldClass } from "./fields.js?v=20261218-1";
import { renderNotes } from "./render-sheets.js?v=20261218-1";
import { deleteCandidateKey, markDirty, pendingAdditionsForSheet, saveFixedCheck } from "./save-queue.js?v=20261218-1";
import { representativeAddressDisplay } from "./search.js?v=20261218-1";
import { byRep, fixedChecks, state } from "./state.js?v=20261218-1";
import { noteStorageKey, persistNotes } from "./storage.js?v=20261218-1";
import { $, deceasedName, deceasedSubline, escapeAttr, escapeHtml, normalize, noteDigest } from "./util.js?v=20261218-1";

  export function renderDetail() {
    const item = byRep.get(state.selectedRepresentativeId) || Array.from(byRep.values())[0];
    if (!item) return;
    const rep = item.rep;
    state.selectedRepresentativeId = rep["代表ID"];
    const id = rep["代表ID"];
    $("#detailTitle").textContent = recordValue("代表マスター", rep, "代表者名", id) || "";
    $("#detailSubtitle").textContent = `${representativeAddressDisplay(rep, id) || "住所未登録"} / ${recordValue("代表マスター", rep, "代表電話番号", id) || "電話未登録"}`;
    const deleteRepButton = $("#deleteRepresentativeButton");
    if (deleteRepButton) {
      const deleteKey = deleteCandidateKey("代表マスター", id);
      deleteRepButton.textContent = state.notes[deleteKey] ? "削除予定（保存で確定）" : "この代表者を削除";
      deleteRepButton.classList.toggle("danger", !state.notes[deleteKey]);
    }

    $("#masterFields").innerHTML = renderFieldGrid("代表マスター", rep, id, { className: "field-grid master-field-grid" });

    document.querySelectorAll(".tab").forEach((button) => {
      button.classList.toggle("active", button.dataset.detailTab === state.detailTab);
    });
    renderDetailTab(item);
    bindFieldEditControls();
  }

  export function renderDetailTab(item) {
    const keyMap = {
      current: ["現在帳明細", item.current],
      past: ["過去帳明細", item.past],
      memorial: ["法要履歴", item.memorial],
      annual: ["各種申込", item.annual],
    };
    if (!keyMap[state.detailTab]) state.detailTab = "current";
    const [title, items] = keyMap[state.detailTab];
    if (state.detailTab === "past") {
      $("#detailTableArea").innerHTML = renderPastTab(item);
      bindAddRecordControls();
      bindRecordActionControls();
      bindAttachmentControls();
      return;
    }
    if (state.detailTab === "memorial") {
      $("#detailTableArea").innerHTML = renderMemorialCheckPanel(item);
      bindFixedCheckButtons();
      bindMemorialSubjectSelector();
      return;
    }
    if (state.detailTab === "annual") {
      $("#detailTableArea").innerHTML = renderFixedCheckPanel(state.detailTab, item);
      bindFixedCheckButtons();
      return;
    }
    $("#detailTableArea").innerHTML = [
      renderAddRecordPanel(title, item),
      renderPendingAdditions(title, item),
      renderRecordList(title, items),
    ].join("");
    bindAddRecordControls();
    bindRecordActionControls();
  }

  export function renderPastTab(item) {
    const ancestorRows = item.past.filter(isAncestorRow);
    const personRows = item.past.filter((row) => !isAncestorRow(row));
    return `
      ${ancestorRows.length ? renderAncestorNotice(ancestorRows) : ""}
      ${renderAddRecordPanel("過去帳明細", item)}
      ${renderPendingAdditions("過去帳明細", item)}
      ${renderRecordList("過去帳明細", personRows)}
      ${ancestorRows.length ? renderRecordList("過去帳から省く候補", ancestorRows, { editable: false, management: true }) : ""}
    `;
  }

  export function renderAncestorNotice(items) {
    return `
      <section class="exclusion-panel">
        <div>
          <h3>先祖代々は過去帳の人物明細から省く候補</h3>
          <p>先祖代々は一人の故人ではないため、清書版ODSでは過去帳明細から外す前提で扱います。法事履歴の故人別確認にも含めません。</p>
        </div>
        <span class="pill warn">${items.length}件</span>
      </section>
    `;
  }

  export function renderMemorialCheckPanel(item) {
    const config = fixedChecks.memorial;
    const repId = item.rep["代表ID"];
    const subjects = memorialSubjects(item);
    const checkedCount = subjects.reduce((total, subject) => total + config.items.filter(([name, aliases]) => {
      const matched = matchedRows(subject.memorial, config.sourceFields, aliases);
      return fixedCheckValue("memorial", repId, name, matched, subject.id) === "maru";
    }).length, 0);
    const totalCount = subjects.length * config.items.length;
    const selectedSubject = selectedMemorialSubject(subjects);
    return `
      <section class="checklist-panel">
        <div class="checklist-head">
          <div>
            <h3>法事履歴</h3>
            <p>過去帳の故人を選び、法要ごとの ◯ / × を保存します。故人情報は過去帳側を修正します。</p>
          </div>
          <span class="pill info">${subjects.length}名 / ${checkedCount}項目 ◯</span>
        </div>
        ${subjects.length ? `
          <div class="toolbar inline-toolbar">
            <select id="memorialSubjectSelector" class="input compact">
              ${subjects.map((subject) => `<option value="${escapeAttr(subject.id)}" ${subject.id === selectedSubject.id ? "selected" : ""}>${escapeHtml(subject.name)}</option>`).join("")}
            </select>
            <span class="small">${escapeHtml(selectedSubject.subline)}</span>
          </div>
          <div class="deceased-check-list">${renderMemorialSubject(repId, selectedSubject)}</div>
        ` : `<div class="empty">過去帳に故人が登録されていません。</div>`}
        ${totalCount ? `<div class="checklist-foot">確認対象 ${totalCount}項目。新しい故人は初期値すべて × として扱います。</div>` : ""}
      </section>
    `;
  }

  export function selectedMemorialSubject(subjects) {
    const found = subjects.find((subject) => subject.id === state.memorialSubjectId);
    const selected = found || subjects[0];
    state.memorialSubjectId = selected?.id || "";
    return selected;
  }

  export function bindMemorialSubjectSelector() {
    const selector = $("#memorialSubjectSelector");
    if (!selector) return;
    selector.addEventListener("change", (event) => {
      state.memorialSubjectId = event.target.value;
      renderDetail();
      syncRoute("push");
    });
  }

  export function renderMemorialSubject(repId, subject) {
    const config = fixedChecks.memorial;
    return `
      <article class="deceased-check-card">
        <div class="deceased-check-head">
          <div>
            <h4>${escapeHtml(subject.name)}</h4>
            <p>${escapeHtml(subject.subline)}</p>
          </div>
        </div>
        <div class="deceased-check-grid">
          ${config.items.map(([name, aliases]) => renderMemorialItemCheck(repId, subject, name, aliases)).join("")}
        </div>
      </article>
    `;
  }

  export function renderMemorialItemCheck(repId, subject, name, aliases) {
    const config = fixedChecks.memorial;
    const matched = matchedRows(subject.memorial, config.sourceFields, aliases);
    const saved = state.notes[fixedCheckKey("memorial", repId, name, subject.id)];
    const value = saved?.status || fixedStatusFromRows("memorial", matched);
    const sourceLabel = matched.length ? `現在 ${value === "maru" ? "◯" : "×"}` : "初期値 ×";
    const detail = matched.length ? sourceSnippet("memorial", matched) : "";
    return `
      <div class="deceased-check-item">
        <div>
          <strong>${escapeHtml(name)}</strong>
          <span class="source-status ${matched.length ? "found" : ""}">${escapeHtml(sourceLabel)}</span>
          ${detail ? `<p>${escapeHtml(detail)}</p>` : ""}
        </div>
        <div class="mark-group" aria-label="${escapeAttr(subject.name)} ${escapeAttr(name)}">
          ${markButton("memorial", name, "maru", "◯", value, subject.id)}
          ${markButton("memorial", name, "batsu", "×", value, subject.id)}
        </div>
      </div>
    `;
  }

  export function memorialSubjects(item) {
    const byPastId = new Map();
    const ancestorPastIds = new Set(item.past.filter(isAncestorRow).map((past) => past["過去帳ID"]));
    item.past.filter((past) => !isAncestorRow(past)).forEach((past) => {
      const id = past["過去帳ID"] || `past:${byPastId.size + 1}`;
      byPastId.set(id, {
        id,
        name: deceasedName(past),
        subline: deceasedSubline(past),
        past,
        memorial: [],
      });
    });

    item.memorial.forEach((memorial) => {
      const pastId = memorial["過去帳ID"];
      if (pastId && ancestorPastIds.has(pastId)) return;
      if (pastId && byPastId.has(pastId)) {
        byPastId.get(pastId).memorial.push(memorial);
        return;
      }
      const fallbackId = pastId || `memorial:${memorial["法事ID"] || memorial.__rowIndex}`;
      if (!byPastId.has(fallbackId)) {
        byPastId.set(fallbackId, {
          id: fallbackId,
          name: recordValue("法要履歴", memorial, "故人名") || "故人名未登録",
          subline: "過去帳明細との紐付けを確認してください",
          past: null,
          memorial: [],
        });
      }
      byPastId.get(fallbackId).memorial.push(memorial);
    });

    pendingAdditionsForSheet("過去帳明細", item.rep["代表ID"]).forEach(([key, note]) => {
      const values = note.values || {};
      const id = `pending:${key}`;
      if (byPastId.has(id)) return;
      byPastId.set(id, {
        id,
        name: deceasedName(values),
        subline: `${deceasedSubline(values)} / 追加候補`,
        past: values,
        memorial: [],
      });
    });

    return Array.from(byPastId.values());
  }

  export function isAncestorRow(row) {
    return normalize([
      recordValue("過去帳明細", row, "俗名"),
      recordValue("過去帳明細", row, "戒名"),
      recordValue("過去帳明細", row, "備考"),
      recordValue("過去帳明細", row, "法要履歴"),
    ].join(" ")).includes("先祖代々");
  }

  export function renderFixedCheckPanel(kind, item) {
    const config = fixedChecks[kind];
    const repId = item.rep["代表ID"];
    const rowsForKind = item[kind] || [];
    const checkedCount = config.items.filter(([name]) => fixedCheckValue(kind, repId, name, rowsForKind) === "maru").length;
    return `
      <section class="checklist-panel">
        <div class="checklist-head">
          <div>
            <h3>${escapeHtml(config.title)}</h3>
            <p>元データの有無を初期値にして、確認結果を ◯ / × で保存します。</p>
          </div>
          <span class="pill info">${checkedCount} / ${config.items.length} 項目 ◯</span>
        </div>
        <div class="checklist-grid">
          ${config.items.map(([name, aliases]) => renderFixedCheckRow(kind, item, name, aliases)).join("")}
        </div>
      </section>
    `;
  }

  export function renderFixedCheckRow(kind, item, name, aliases) {
    const config = fixedChecks[kind];
    const repId = item.rep["代表ID"];
    const matched = matchedRows(item[kind] || [], config.sourceFields, aliases);
    const saved = state.notes[fixedCheckKey(kind, repId, name)];
    const value = saved?.status || fixedStatusFromRows(kind, matched);
    const sourceLabel = matched.length ? `現在 ${value === "maru" ? "◯" : "×"}` : "初期値 ×";
    const detail = matched.length ? sourceSnippet(kind, matched) : "";
    return `
      <article class="check-row">
        <div class="check-main">
          <strong>${escapeHtml(name)}</strong>
          <span class="source-status ${matched.length ? "found" : ""}">${escapeHtml(sourceLabel)}</span>
          ${detail ? `<p>${escapeHtml(detail)}</p>` : ""}
        </div>
        <div class="mark-group" aria-label="${escapeAttr(name)}">
          ${markButton(kind, name, "maru", "◯", value)}
          ${markButton(kind, name, "batsu", "×", value)}
        </div>
      </article>
    `;
  }

  export function markButton(kind, name, mark, label, value, subjectId = "") {
    return `
      <button
        class="mark-button ${mark} ${value === mark ? "active" : ""}"
        data-check-kind="${escapeAttr(kind)}"
        data-check-item="${escapeAttr(name)}"
        data-check-subject="${escapeAttr(subjectId)}"
        data-mark="${escapeAttr(mark)}"
      >${escapeHtml(label)}</button>
    `;
  }

  export function bindFixedCheckButtons() {
    document.querySelectorAll("[data-check-kind][data-check-item][data-mark]").forEach((button) => {
      button.addEventListener("click", () => saveFixedCheck(button.dataset.checkKind, button.dataset.checkItem, button.dataset.mark, button.dataset.checkSubject || ""));
    });
  }

  export function fixedCheckValue(kind, repId, itemName, rowsForKind, subjectId = "") {
    const saved = state.notes[fixedCheckKey(kind, repId, itemName, subjectId)];
    if (saved?.status) return saved.status;
    const config = fixedChecks[kind];
    const aliases = config.items.find(([name]) => name === itemName)?.[1] || [itemName];
    return fixedStatusFromRows(kind, matchedRows(rowsForKind, config.sourceFields, aliases));
  }

  export function fixedStatusFromRows(kind, matched) {
    if (!matched.length) return "batsu";
    const statusField = kind === "annual" ? "申込状態" : "実施状態";
    return matched.some((row) => ["◯", "○", "maru", "記載あり", "あり"].includes(String(row[statusField] || ""))) ? "maru" : "batsu";
  }

  // 配備時の検査（Tests/e2e_crm.mjs）が照合規則を確かめられるように参照を公開する。
  export function fixedCheckKey(kind, repId, itemName, subjectId = "") {
    return subjectId ? `check:${kind}:${repId}:${subjectId}:${itemName}` : `check:${kind}:${repId}:${itemName}`;
  }

  // 2026-09-14 修正: 旧版は全列を連結して部分一致していたため、「三回忌」が「十三回忌」に
  // 一致し、実際は未実施でも実施済みのように表示され得た（保存側は完全一致なので不一致）。
  // 構造化された列（例: 法事項目）に値がある行は**完全一致**で判定し、値が無い行だけ
  // 自由記述（元データ内容）の部分一致にフォールバックする。
  export function matchedRows(items, sourceFields, aliases) {
    const wanted = aliases.map((alias) => normalize(alias));
    const structuredField = sourceFields[0] || "";
    return items.filter((row) => {
      const structured = normalize(String(row[structuredField] || ""));
      if (structured) return wanted.includes(structured);
      return sourceFields.slice(1).some((field) => {
        const text = normalize(String(row[field] || ""));
        return text && wanted.some((alias) => text.includes(alias));
      });
    });
  }

  export function sourceSnippet(kind, items) {
    // 年度は 2026-09-14 に廃止（ユーザー判断）。表示項目からも外す。
    const fields = kind === "memorial" ? ["元データ内容", "備考"] : ["元データ内容", "備考"];
    return items.slice(0, 3).map((row) => fields.map((field) => row[field]).filter(Boolean).join(" / ")).filter(Boolean).join("、");
  }

  export function renderRecordList(title, items, options = {}) {
    if (!items.length) return `<div class="empty">${escapeHtml(title)}は0件です。</div>`;
    const editable = options.editable !== false;
    const management = options.management === true;
    return items.map((row, index) => {
      const sheetName = sourceSheetName(title);
      const rowId = rowPrimaryId(row, index, sheetName);
      const deleteKey = deleteCandidateKey(sheetName, rowId);
      const isDeleteCandidate = Boolean(state.notes[deleteKey]);
      return `
        <article class="record-card">
          <div class="record-head">
            <h4>${escapeHtml(title)} ${index + 1} / ${items.length}</h4>
            ${editable ? `<button class="mini-button danger" data-delete-record-candidate="${escapeAttr(deleteKey)}" data-delete-sheet="${escapeAttr(sheetName)}" data-delete-row-id="${escapeAttr(rowId)}" data-delete-label="${escapeAttr(`${title} ${rowId}`)}">${isDeleteCandidate ? "削除予定" : "削除"}</button>` : ""}
          </div>
          ${renderFieldGrid(sheetName, row, rowId, { editable: editable && !isDeleteCandidate, management, className: "kv-grid", itemClassName: "kv" })}
          ${sheetName === "過去帳明細" && editable && !isDeleteCandidate ? renderAttachmentPanel(row, rowId) : ""}
        </article>
      `;
    }).join("");
  }

  export function renderAddRecordPanel(sheetName, item) {
    const repId = item.rep["代表ID"];
    const repName = item.rep["代表者名"] || "";
    const fields = fieldNamesForSheet(sheetName).filter((field) => isAddFieldEditable(field, sheetName));
    if (!fields.length) return "";
    return `
      <section class="add-record-panel">
        <div class="add-record-head">
          <div>
            <h3>${escapeHtml(sheetName)}を追加</h3>
            <p>この代表者に紐づく新しい明細をアプリ上で作成します。IDは正式保存時に採番します。</p>
          </div>
        </div>
        <div class="add-record-grid">
          ${fields.map((field) => `
            <label class="${wideFieldClass(field)}">${escapeHtml(field)}
              ${fieldInputControl(sheetName, field, "", {
                className: "input",
                dataAttrs: `data-add-record-input="${escapeAttr(sheetName)}" data-add-field="${escapeAttr(field)}"`,
                placeholder: field,
              })}
              ${addressAssistButtons(field, "add-record", sheetName)}
            </label>
          `).join("")}
        </div>
        <div class="add-record-actions">
          <button class="button primary" data-save-add-record="${escapeAttr(sheetName)}">この明細を未保存変更に追加</button>
        </div>
      </section>
    `;
  }

  export function renderPendingAdditions(sheetName, item) {
    const repId = item.rep["代表ID"];
    const additions = Object.entries(state.notes).filter(([, note]) => note.targetType === "明細追加" && note.sheetName === sheetName && note.targetId === repId);
    if (!additions.length) return "";
    return `
      <section class="pending-panel">
        <div class="pending-head">
          <h3>追加予定</h3>
          <span class="pill info">${additions.length}件</span>
        </div>
        ${additions.map(([key, note], index) => `
          <article class="pending-card">
            <div class="record-head">
              <h4>${escapeHtml(sheetName)} 追加予定 ${index + 1}</h4>
              <button class="mini-button danger" data-delete-note="${escapeAttr(key)}">削除</button>
            </div>
            <div class="kv-grid">
              ${Object.entries(note.values || {}).map(([field, value]) => `
                <div class="kv ${escapeAttr(wideFieldClass(field))}">
                  <span>${escapeHtml(field)}</span>
                  <strong class="${value === "" ? "blank-value" : ""}">${value === "" ? "&nbsp;" : escapeHtml(value)}</strong>
                </div>
              `).join("")}
            </div>
          </article>
        `).join("")}
      </section>
    `;
  }

  export function toggleRepresentativeDelete() {
    const id = state.selectedRepresentativeId;
    const item = byRep.get(id);
    if (!item) return;
    const rep = item.rep;
    const name = recordValue("代表マスター", rep, "代表者名", id) || id;
    const key = deleteCandidateKey("代表マスター", id);
    if (state.notes[key]) {
      if (!confirm(`「${name}」（${id}）の削除予定を取り消しますか？`)) return;
      const canceledNote = state.notes[key];
      delete state.notes[key];
      persistNotes();
      // 2026-10-07: キャンセル墓碑（__cancelledAt）を残す。
      // 残さないと、この候補をメモリに持つ古いタブが次の persistNotes で
      // 「ストレージに無い（current == null）」と判断して古いコピーを再書き込みし、
      // キャンセルしたはずの候補が復活して次回の保存で代表者を削除してしまう。
      // persistNotes の後に書く（先に書くと loop-1 がライブ候補で上書きする）。
      try {
        localStorage.setItem(noteStorageKey(key), JSON.stringify({
          __cancelledAt: new Date().toISOString(),
          __digest: noteDigest(canceledNote),
          // 2026-10-07: 対象の同一性も残す（再作成→取り消しで digest が
          // 変わるため、別タブの旧版コピーを対象の同一性で破棄する）。
          __targetId: canceledNote.targetId,
          __sheetName: canceledNote.sheetName,
        }));
      } catch {
        /* 容量不足などは無視（候補自体は既に破棄済み） */
      }
      markDirty();
      renderDetail();
      renderNotes();
      return;
    }
    if (!confirm(`「${name}」（${id}）を削除しますか？\n\nこの代表者に紐づく現在帳明細・過去帳明細・法要履歴・年次申込も削除されます。\n（データはODSに残りますが、通常表示から除外されます）\n\n保存ボタンを押すと確定します。`)) return;
    // 2026-10-07: 同名キーの古いキャンセル墓碑があれば除去する。
    // 残っていると、同じ値の候補を作っても persistNotes loop-1 が
    // 「同一 digest の墓碑」と見なして新しい候補を破棄してしまう。
    try {
      localStorage.removeItem(noteStorageKey(key));
    } catch {
      /* 無視 */
    }
    state.notes[key] = {
      targetType: "削除候補",
      targetId: id,
      sheetName: "代表マスター",
      label: `${name}（${id}） / 代表者削除`,
      status: "deleteCandidate",
      note: "保存ボタンで削除済みにする",
      updatedAt: new Date().toISOString(),
    };
    persistNotes();
    markDirty();
    renderDetail();
    renderNotes();
  }
