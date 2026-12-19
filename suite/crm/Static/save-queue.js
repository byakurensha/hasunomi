// 保存キュー・楽観ロック 409・batchId・ローカル反映（自動分割・ロジック変更なし）

import { payloadDigest, postOdsApi, reloadFromOds } from "./api.js?v=20261218-1";
import { setView } from "./app-main.js?v=20261218-1";
import { fixedCheckKey, memorialSubjects, renderDetail } from "./detail.js?v=20261218-1";
import { persistFieldDefinitions, fieldNamesForSheet, isAddFieldEditable, rowPrimaryId } from "./fields.js?v=20261218-1";
import { renderAll, renderSaveStatus } from "./render-dashboard.js?v=20261218-1";
import { representativeAddFields } from "./render-representatives.js?v=20261218-1";
import { renderNotes } from "./render-sheets.js?v=20261218-1";
import { DEFAULT_ID_FIELDS, SHEET_ID_FIELDS, apiMode, byRep, fixedChecks, notesTombstones, rows, sheetRows, state } from "./state.js?v=20261218-1";
import { noteStorageKey, persistNotes, persistSaveStatus } from "./storage.js?v=20261218-1";
import { cssEscape, fixedMarkText, noteDigest } from "./util.js?v=20261218-1";

  export function markDirty(fieldDefinitionsDirty = false) {
    // 2026-10-07: saving 中に pending へ戻さない。保存中に項目定義を編集すると
    // 保存ボタンが再活性化され、進行中の保存と並行して別リクエストが出た。
    if (state.saveStatus.state !== "saving") state.saveStatus.state = "pending";
    delete state.saveStatus.error;
    if (fieldDefinitionsDirty) state.saveStatus.fieldDefinitionsDirty = true;
    persistSaveStatus();
    renderSaveStatus();
  }

  export function saveRepresentativeAdd() {
    const values = {};
    representativeAddFields().forEach((field) => {
      const input = document.querySelector(`[data-add-representative-field="${cssEscape(field)}"]`);
      values[field] = input?.value || "";
    });
    values["取込元"] = "アプリ入力";
    const repName = values["代表者名"] || "";
    if (!repName.trim()) {
      alert("代表者名を入力してください。");
      return;
    }
    const entered = Object.entries(values).filter(([, value]) => value !== "");
    const key = `add:代表マスター:new:${Date.now()}`;
    state.notes[key] = {
      targetType: "代表者追加",
      targetId: "new",
      sheetName: "代表マスター",
      values,
      label: `${repName} / 代表者追加`,
      status: "representativeAdd",
      note: entered.map(([field, value]) => `${field}: ${value}`).join(" / "),
      updatedAt: new Date().toISOString(),
    };
    persistNotes();
    markDirty();
    setView("notes");
  }

  export function pendingAdditionsForSheet(sheetName, repId) {
    return Object.entries(state.notes).filter(([, note]) => note.targetType === "明細追加" && note.sheetName === sheetName && note.targetId === repId);
  }

  export async function saveFixedCheck(kind, itemName, mark, subjectId = "") {
    const repId = state.selectedRepresentativeId;
    const repItem = byRep.get(repId);
    const rep = repItem?.rep;
    const config = fixedChecks[kind];
    if (!rep || !config) return;
    const subject = kind === "memorial" ? memorialSubjects(repItem).find((candidate) => candidate.id === subjectId) : null;
    const labelParts = [`${repId} ${rep["代表者名"] || ""}`];
    if (subject) labelParts.push(subject.name);
    labelParts.push(config.noteLabel, itemName);
    // 2026-10-07: 競合検出の基準値は「ODS 読み込み時点の ◯×」（state.rows はローカル
    // 編集で変更されないためそのまま使える）。旧版は未保存のノート・表示ボタンを優先
    // していたため連続編集で基準がずれ、自分自身の保存が 409 になっていた。
    const baselineRow = kind === "annual"
      ? rows.annual.find((candidate) => candidate["代表ID"] === repId && candidate["年次項目"] === itemName)
      : rows.memorial.find((candidate) => candidate["代表ID"] === repId && candidate["過去帳ID"] === subjectId && candidate["法事項目"] === itemName);
    const previousMark = baselineRow
      ? fixedMarkText(kind === "annual" ? baselineRow["申込状態"] : baselineRow["実施状態"])
      : "";
    state.notes[fixedCheckKey(kind, repId, itemName, subjectId)] = {
      targetType: config.noteTargetType,
      targetId: repId,
      subjectId,
      subjectName: subject?.name || "",
      itemName,
      baseValue: previousMark,          // 競合検出: 画面が見ていた ◯× を送る（2026-09-14）
      label: labelParts.join(" / "),
      status: mark,
      note: mark === "maru" ? "◯として確認" : "×として確認",
      updatedAt: new Date().toISOString(),
    };
    persistNotes();
    markDirty();
    renderAll();
    renderNotes();
  }

  export function updateLocalFixedCheck(kind, repId, itemName, mark, subjectId = "") {
    const value = mark === "maru" ? "◯" : "×";
    if (kind === "annual") {
      rows.annual.forEach((row) => {
        if (row["代表ID"] === repId && row["年次項目"] === itemName) row["申込状態"] = value;
      });
    }
    if (kind === "memorial") {
      rows.memorial.forEach((row) => {
        if (row["代表ID"] === repId && row["過去帳ID"] === subjectId && row["法事項目"] === itemName) row["実施状態"] = value;
      });
    }
  }

  export async function saveFieldEdit(key) {
    const input = document.querySelector(`[data-field-edit-input="${cssEscape(key)}"]`);
    if (!input) return;
    const newValue = input.value;
    const currentValue = input.dataset.currentValue || "";
    state.notes[key] = {
      targetType: "項目修正",
      targetId: input.dataset.rowId,
      sheetName: input.dataset.sheetName,
      fieldName: input.dataset.fieldName,
      currentValue,
      newValue,
      label: `${input.dataset.sheetName} / ${input.dataset.rowId} / ${input.dataset.fieldName}`,
      status: "fieldEdit",
      note: `${currentValue || "（空欄）"} → ${newValue || "（空欄）"}`,
      updatedAt: new Date().toISOString(),
    };
    persistNotes();
    markDirty();
    renderDetail();
    renderNotes();
  }

  export function updateLocalFieldValue(sheetName, rowId, fieldName, value) {
    sheetRows(sheetName).forEach((row) => {
      if (rowPrimaryId(row, 0, sheetName) === rowId) row[fieldName] = value;
    });
  }

  export function saveAddRecord(sheetName) {
    const repItem = byRep.get(state.selectedRepresentativeId);
    if (!repItem) return;
    const repId = repItem.rep["代表ID"];
    const repName = repItem.rep["代表者名"] || "";
    const values = {};
    fieldNamesForSheet(sheetName).forEach((field) => {
      if (field === "代表ID") {
        values[field] = repId;
      } else if (field === "代表者名") {
        values[field] = repName;
      } else if (field === "取込元") {
        values[field] = "アプリ入力";
      } else if (field.includes("ID") || field === "取込元行" || field === "元ID/番号") {
        values[field] = "";
      } else {
        const input = document.querySelector(`[data-add-record-input="${cssEscape(sheetName)}"][data-add-field="${cssEscape(field)}"]`);
        values[field] = input?.value || "";
      }
    });
    const entered = Object.entries(values).filter(([field, value]) => isAddFieldEditable(field, sheetName) && value !== "");
    if (!entered.length) {
      alert("追加する内容を1つ以上入力してください。");
      return;
    }
    const key = `add:${sheetName}:${repId}:${Date.now()}`;
    state.notes[key] = {
      targetType: "明細追加",
      targetId: repId,
      sheetName,
      values,
      label: `${repId} ${repName} / ${sheetName} 追加`,
      status: "addCandidate",
      note: entered.map(([field, value]) => `${field}: ${value}`).join(" / "),
      updatedAt: new Date().toISOString(),
    };
    persistNotes();
    markDirty();
    renderDetail();
    renderNotes();
  }

  export function saveDeleteCandidate(button) {
    const key = button.dataset.deleteRecordCandidate;
    const sheetName = button.dataset.deleteSheet;
    const rowId = button.dataset.deleteRowId;
    const label = button.dataset.deleteLabel;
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
      targetId: rowId,
      sheetName,
      label,
      status: "deleteCandidate",
      note: "保存ボタンで削除済みにする",
      updatedAt: new Date().toISOString(),
    };
    persistNotes();
    markDirty();
    renderDetail();
    renderNotes();
  }

  export function fieldEditKey(sheetName, rowId, fieldName) {
    return `edit:${sheetName}:${rowId}:${fieldName}`;
  }

  export function deleteCandidateKey(sheetName, rowId) {
    return `delete:${sheetName}:${rowId}`;
  }

  // 2026-10-07: 削除候補の競合検出 — 送信時点のスナップショット生成ヘルパー。
  // サーバー側（customer_admin_ods_server.py の row_active / _memorial_digest /
  // apply_logical_delete の競合チェック）と文字列・ルールが完全に一致する。
  // 削除候補を保存する際に「保存時点の対象の状態＋関連行の指紋」を付与し、
  // サーバーが適用時に一致しないなら 409 で拒否する — これにより古い候補が
  // 候補作成後に他タブが追加したデータを連鎖削除するのを防ぐ。
  export function rowActiveNow(row) {
    const status = String(row && row["状態"] || "有効");
    return status !== "削除済み" && status !== "無効";
  }

  export function findRowById(sheetName, rowId) {
    const sheetRowsList = sheetRows(sheetName) || [];
    const idFields = SHEET_ID_FIELDS[sheetName] || DEFAULT_ID_FIELDS;
    for (const field of idFields) {
      const hit = sheetRowsList.find((row) => String(row[field] || "") === String(rowId));
      if (hit) return hit;
    }
    return null;
  }

  // 過去帳ID 群に紐づく有効な法要履歴行の指紋。サーバーの _memorial_digest と一致。
  // （並び順は両側とも安定ソート＋同一の ODS 行順、結合は「法要ID:法事項目:実施状態」の | 連結）
  export function memorialDigestForPastIds(pastIds) {
    if (!pastIds.length) return "";
    const linked = rows.memorial.filter((m) => pastIds.includes(String(m["過去帳ID"] || "")) && rowActiveNow(m));
    linked.sort((a, b) => {
      const ka = String(a["法要ID"] || "");
      const kb = String(b["法要ID"] || "");
      return ka < kb ? -1 : ka > kb ? 1 : 0;
    });
    return linked.map((m) => `${m["法要ID"] || ""}:${m["法事項目"] || ""}:${m["実施状態"] || ""}`).join("|");
  }

  export function memorialDigestForRepId(repId) {
    const pastIds = [];
    for (const p of rows.past) {
      if (String(p["代表ID"] || "") === String(repId) && rowActiveNow(p) && p["過去帳ID"]) pastIds.push(String(p["過去帳ID"]));
    }
    return memorialDigestForPastIds(pastIds);
  }

  // 代表に紐づく有効な明細行数（現在帳・過去帳・年次）。サーバー側の集計と一致。
  export function repChildCount(repId) {
    let count = 0;
    for (const sheet of [rows.current, rows.past, rows.annual]) {
      for (const row of sheet) {
        if (String(row["代表ID"] || "") === String(repId) && rowActiveNow(row)) count += 1;
      }
    }
    return count;
  }

  // 2026-10-07: 指定 (対象シート, 対象ID) 群に紐づく有効な添付メタデータ行数。
  // サーバーの _cascade_attachment_count と同じ規則（cascade の対象になりうる行の数）。
  export function attachmentCountForTargets(targets) {
    const wanted = new Set(targets.map(([sheetName, rowId]) => sheetName + "\u0000" + rowId));
    let count = 0;
    for (const attachment of rows.attachments) {
      const key = (attachment["対象シート"] || "") + "\u0000" + (attachment["対象ID"] || "");
      if (wanted.has(key) && rowActiveNow(attachment)) count += 1;
    }
    return count;
  }

  // 2026-10-07: 代表マスター削除の連鎖対象 (シート, 行ID) 集合（代表＋有効な明細行）。
  // サーバーの _rep_cascade_targets と一致。
  export function repCascadeTargets(repId) {
    const targets = [["代表マスター", String(repId)]];
    const sheetNames = { current: "現在帳明細", past: "過去帳明細", annual: "年次申込" };
    for (const key of ["current", "past", "annual"]) {
      const sheetName = sheetNames[key];
      for (const row of rows[key]) {
        if (String(row["代表ID"] || "") === String(repId) && rowActiveNow(row)) {
          const idFields = SHEET_ID_FIELDS[sheetName] || DEFAULT_ID_FIELDS;
          const rowId = String(row[idFields[0]] || "");
          if (rowId) targets.push([sheetName, rowId]);
        }
      }
    }
    return targets;
  }

  // 2026-10-07: 削除候補の送信コピーから base* スナップショットを取り除いたコピー。
  // （送信成功後の「元のノートと同一か」判定に使う）
  export function stripSnapshotFields(note) {
    const copy = { ...note };
    delete copy.baseStatus;
    delete copy.baseMemorialDigest;
    delete copy.baseChildCount;
    delete copy.baseAttachmentCount;
    return copy;
  }

  export async function saveAllChanges() {
    // 2026-10-07 修正: 送信前に貯蔵と整える — 別タブが既に送った候補（同一 digest の
    // 墓碑）をメモリから破棄する。これをしないと、リロードされず同一候補をメモリに
    // 持つ古いタブが保存を押したとき、サーバーの重複防止（batchId 単位）を素通りして
    // 同一明細を再追加する（過去帳なら法要履歴も重複する）。
    persistNotes();
    const notes = state.notes;
    const hasChanges = Object.keys(notes).length > 0 || state.saveStatus.fieldDefinitionsDirty;
    if (!hasChanges) return;
    if (!apiMode) {
      alert("この画面ではJSON書き出し用の保存候補として保持しています。");
      return;
    }
    state.saveStatus.state = "saving";
    state.saveStatus.at = new Date().toISOString();
    persistSaveStatus();
    renderSaveStatus();
    // 送信したノートの控え（保存中に足した変更を消さないため・再送の重複防止のため）
    const submittedKeys = Object.keys(notes);
    const sentNotes = { ...notes };
    // 2026-10-07: 削除候補の競合検出 — 送信時点で現在のメモリ上の rows から
    // 「対象の状態・関連行の指紋」のスナップショットを付ける。state.notes は
    // 触らない（ノート自体は純粋に保つ。409 でノートが残り、リロード後の次回の
    // 保存で新しいスナップショットを再計算するため、古い指紋の無限 409 には
    // ならない）。旧サーバーは base* フィールドを無視して従来どおり適用する。
    const snapshotKeys = new Set();
    for (const [key, note] of Object.entries(sentNotes)) {
      if (note && (note.status === "deleteCandidate" || note.targetType === "削除候補")) {
        const target = findRowById(note.sheetName, note.targetId);
        const copy = {
          ...note,
          baseStatus: target ? String(target["状態"] || "有効") : "",
        };
        if (note.sheetName === "過去帳明細") {
          copy.baseMemorialDigest = memorialDigestForPastIds([String(note.targetId || "")]);
          // 2026-10-07: 候補作成後に別タブが添付を追加した古い候補は、
          // その添付を連鎖削除する前に 409 で弾く（サーバー側で照合）。
          copy.baseAttachmentCount = String(attachmentCountForTargets([["過去帳明細", String(note.targetId || "")]]));
        } else if (note.sheetName === "代表マスター") {
          copy.baseMemorialDigest = memorialDigestForRepId(note.targetId);
          copy.baseChildCount = String(repChildCount(note.targetId));
          copy.baseAttachmentCount = String(attachmentCountForTargets(repCascadeTargets(note.targetId)));
        }
        sentNotes[key] = copy;
        snapshotKeys.add(key);
      }
    }
    const sentDefinitionsSnapshot = JSON.stringify(state.fieldDefinitions);
    // 2026-10-07: 指紋は**実際に送る内容**（fieldDefinitions は
    // dirty 時のみ、それ以外 null）を対象にする。メモリ上の定義を常時含めると、
    // 「null を送って応答喪失 → 定義編集で dirty が立ち → 元の内容に戻って再送」で
    // 同一 batchId が再利用され、サーバーの重複スキップが今回送るはずの定義を
    // 黙って吞んでしまう。
    // （2026-10-07 旧注: pendingBatchId の使い直しは「直前に送った内容と一致するとき」
    //   のみ。ID だけ再利用していた旧版は、サーバーの重複 ID スキップが新規変更を
    //   黙って吞む事故があった。）
    const fieldDefinitionsSent = state.saveStatus.fieldDefinitionsDirty ? state.fieldDefinitions : null;
    const fieldDefinitionVersion = fieldDefinitionsSent ? state.fieldDefinitionVersion : null;
    const contentDigest = payloadDigest({ notes: sentNotes, fieldDefinitions: fieldDefinitionsSent, fieldDefinitionVersion });
    // contentDigest は送信内容の厳密な JSON スナップショット（ハッシュ衝突の無い完全比較）
    if (!state.saveStatus.pendingBatchId || state.saveStatus.pendingBatchDigest !== contentDigest) {
      state.saveStatus.pendingBatchId = (typeof crypto !== "undefined" && crypto.randomUUID)
        ? crypto.randomUUID()
        : `batch-${Date.now()}-${Math.random().toString(16).slice(2)}`;
      state.saveStatus.pendingBatchDigest = contentDigest;
      persistSaveStatus();
    }
    const batchId = state.saveStatus.pendingBatchId;
    try {
      const saved = await postOdsApi("save-batch", {
        fieldDefinitionVersion,
        batchId,
        notes: sentNotes,
        // 2026-10-07: fieldDefinitions は**このタブで未保存に変更があるときだけ**送る。
        // 全送りはサーバーの apply_field_definitions が既存行の順番・表示・修正入力・必須・
        // 入力形式・説明・状態を**無条件上書き**するため、リロードされず古い定義をメモリに
        // 持つタブが、別タブがコミットした定義変更を黙って巻き戻す。null を送ると
        // サーバーは項目定義の**中身**を変更しない（guard が dict 以外で早期 return）。
        // 未変更の tab の removedFieldKeys はサーバー側で同様に無視される。
        fieldDefinitions: fieldDefinitionsSent,
        // 2026-10-07: 意図的に削除（無効化）した項目名を明示して送る。
        // サーバーはこのキー以外を無効にしない（ODS にしか無い項目を誤って無効にしない）。
        removedFieldKeys: (() => {
          const removed = {};
          Object.entries(state.fieldDefinitions).forEach(([sheetName, definitions]) => {
            const names = (Array.isArray(definitions) ? definitions : [])
              .filter((definition) => definition && definition.status === "無効")
              .map((definition) => definition.fieldName);
            if (names.length) removed[sheetName] = names;
          });
          return removed;
        })(),
      });
      if (fieldDefinitionsSent && saved?.fieldDefinitionVersion) {
        state.fieldDefinitionVersion = saved.fieldDefinitionVersion;
        if (JSON.stringify(state.fieldDefinitions) !== sentDefinitionsSnapshot) persistFieldDefinitions();
      }
      // 2026-09-14 修正: 旧版は state.notes = {} で**保存中に入れた変更まで消していた**。
      // 送ったキーだけを消し、後から足した変更は残す。
      // 2026-10-07 修正: 送信済み墓碑（tombstone）を書いて残す。古いタブ（リロードされず
      // 同一候補をメモリに持つ）が自分の persist で候補を復活させ二重送信するのを防ぐ。
      // 墓碑は persistNotes がストレージ側にだけ書く（state.notes には入れない）。
      submittedKeys.forEach((key) => {
        // 2026-10-07 修正: 削除候補は送信コピーに base* が付いた**別のオブジェクト**なので
        // 同一性比較は常に false となり、成功後もノートが消えず「保存待ち」のまま残り、
        // 次回の保存で旧候補（baseStatus=有効 / サーバー=削除済み）を再送して
        // 競合 409 に永久ループしていた。スナップショット除去後の内容比較にする。
        const current = state.notes[key];
        const unchanged =
          current === sentNotes[key] ||
          (snapshotKeys.has(key) && current && typeof current === "object" &&
           JSON.stringify(stripSnapshotFields(current)) === JSON.stringify(stripSnapshotFields(sentNotes[key])));
        if (unchanged) {
          notesTombstones[key] = {
            __sentAt: new Date().toISOString(),
            // 墓碑の digest は「元のノート」のものにしなければならない —
            // 古いタブのメモリ上候補（digest が元ノートに一致）を墓碑チェックで破棄するため。
            __digest: noteDigest(current),
          };
          delete state.notes[key];
        }
      });
      // 2026-10-07: 送信の後に内容が変わった場合（保存中に項目定義を編集した等）は、
      // 未送信の変更を消さない・リロードもしない。pending のまま「もう一度保存」
      // を促す（次回送りは新しい ID で送られる）。
      if (Object.keys(state.notes).length > 0 || JSON.stringify(state.fieldDefinitions) !== sentDefinitionsSnapshot) {
        state.saveStatus.state = "pending";
        state.saveStatus.fieldDefinitionsDirty = JSON.stringify(state.fieldDefinitions) !== sentDefinitionsSnapshot;
        delete state.saveStatus.pendingBatchId;
        delete state.saveStatus.pendingBatchDigest;
        persistNotes();
        persistSaveStatus();
        renderSaveStatus();
        alert("保存中に追加した変更はまだ送信されていません。\n「保存」をもう一度押して完了してください。");
        return;
      }
      state.saveStatus = {
        state: "saved",
        at: new Date().toISOString(),
        fieldDefinitionsDirty: false,
      };
      persistNotes();
      persistSaveStatus();
      reloadFromOds();
    } catch (error) {
      state.saveStatus.at = new Date().toISOString();
      state.saveStatus.error = String(error.message || error);
      if (error.conflict) {
        // 他の人が先に保存していた: 競合したノート（target で特定）にだけ相手の値を取り込み、
        // 自分の変更は残して再確認してもらう。
        // 2026-10-07: 旧版は全ノートの currentValue を 1 つの値で上書きしていたため、
        // 競合と無関係な他の未保存編集の基準がずれていた。
        const target = error.target;
        if (target?.type === "fieldDefinitions") {
          state.saveStatus.state = "conflict";
          persistSaveStatus();
          renderSaveStatus();
          const reset = window.confirm("項目設定が変更されたか、変更前の版が不明なため、今回は何も保存していません。\nOKでこのタブの項目設定の下書きだけを取り下げ、最新の設定を読み直します。他の編集候補は残ります。\n下書きを控える場合はキャンセルしてください。");
          if (reset) {
            for (const [key, note] of Object.entries(state.notes)) {
              if (note.status === "fieldDefinition") delete state.notes[key];
            }
            state.saveStatus.fieldDefinitionsDirty = false;
            state.saveStatus.state = Object.keys(state.notes).length ? "pending" : "saved";
            delete state.saveStatus.error;
            delete state.saveStatus.pendingBatchId;
            delete state.saveStatus.pendingBatchDigest;
            persistNotes();
            persistSaveStatus();
            reloadFromOds();
          }
          return;
        }
        if (target && typeof target === "object") {
          let key = null;
          if (target.type === "field") {
            key = fieldEditKey(target.sheetName, target.rowId, target.fieldName);
          } else if (target.type === "check") {
            key = fixedCheckKey(target.kind, target.repId, target.itemName, target.subjectId || "");
            if (!state.notes[key]) {
              // 同バッチで故人追加をした場合、サーバーは subjectId を一時 ID（pending:add:...）から
              // 実 ID に解決して返す。fallback として 代表ID＋項目で照合する。
              key = Object.keys(state.notes).find((candidateKey) => {
                const candidate = state.notes[candidateKey];
                if (!candidate || candidate.targetId !== target.repId || candidate.itemName !== target.itemName) return false;
                return target.kind === "memorial"
                  ? candidate.targetType === "法要履歴項目"
                  : candidate.targetType === "各種申込項目";
              }) || null;
            }
          }
          const note = key ? state.notes[key] : null;
          if (note && typeof error.currentValue === "string") {
            if (target.type === "field") note.currentValue = error.currentValue;
            else if (target.type === "check") note.baseValue = error.currentValue;
          }
        }
        persistNotes();
        state.saveStatus.state = "conflict";
        persistSaveStatus();
        renderSaveStatus();
        reloadFromOds();
        alert(`他の人が先に保存していました。\n${error.message}\n\n最新の内容を読み込みました。あなたの変更は画面に残しています。\n内容を確認して、もう一度「保存」を押してください。`);
        return;
      }
      state.saveStatus.state = "error";
      persistSaveStatus();
      renderSaveStatus();
      alert(`ODSデータベースへ保存できませんでした。\n原因: ${error.message || error}\n\n入力内容は画面上に保持されています。\nもし実際に届いていた場合、保存済みになっている可能性があります。ページを再読み込みして台帳の内容を確認してから、再試行してください。`);
    }
  }
