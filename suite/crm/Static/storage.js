// ノート・保存状態の localStorage/sessionStorage 永続化（自動分割・ロジック変更なし）

import { mergeFieldDefinitions, persistFieldDefinitions } from "./fields.js?v=20261218-1";
import { renderAll } from "./render-dashboard.js?v=20261218-1";
import { renderNotes } from "./render-sheets.js?v=20261218-1";
import { data, notesBaseline, notesTombstones, saveStatusStorageKey, state, storageKey, storageKeyPrefix, syncNotesBaseline } from "./state.js?v=20261218-1";
import { noteDigest } from "./util.js?v=20261218-1";

  export function noteStorageKey(key) {
    return storageKeyPrefix + encodeURIComponent(key);
  }

  export function decodeNoteStorageKey(k) {
    return decodeURIComponent(k.slice(storageKeyPrefix.length));
  }

  export function readStoredNote(k) {
    const raw = localStorage.getItem(k);
    if (raw == null) return null;
    try {
      return JSON.parse(raw);
    } catch {
      return null;
    }
  }

  export function listStoredNoteKeys() {
    const keys = [];
    for (let i = 0; i < localStorage.length; i++) {
      const k = localStorage.key(i);
      if (k && k.startsWith(storageKeyPrefix)) keys.push(k);
    }
    return keys;
  }

  export function migrateLegacyNotesStorage() {
    // 旧単一キー貯蔵の初回移行（per-key 値がまだ無いときだけ書く・冪等）。
    if (localStorage.getItem(storageKey) == null) return;
    let legacy = null;
    try {
      legacy = JSON.parse(localStorage.getItem(storageKey));
    } catch {
      legacy = null;
    }
    if (legacy && typeof legacy === "object" && !Array.isArray(legacy)) {
      for (const [key, note] of Object.entries(legacy)) {
        if (note && typeof note === "object" && localStorage.getItem(noteStorageKey(key)) == null) {
          localStorage.setItem(noteStorageKey(key), JSON.stringify(note));
        }
      }
    }
    localStorage.removeItem(storageKey);
  }

  export function exportNotes() {
    const payload = {
      exportedAt: new Date().toISOString(),
      purpose: "app_edits_to_apply_to_ods",
      source: data.source,
      fieldDefinitions: state.fieldDefinitions,
      fieldDefinitionVersion: state.fieldDefinitionVersion,
      notes: state.notes,
    };
    const blob = new Blob([JSON.stringify(payload, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `temple-registry-ods-apply-data-${new Date().toISOString().slice(0, 10)}.json`;
    link.click();
    URL.revokeObjectURL(url);
  }

  export function importNotes(event) {
    const file = event.target.files?.[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => {
      try {
        const imported = JSON.parse(String(reader.result || "{}"));
        const importedRaw = imported.notes || imported;
        const importedNotes = importedRaw && typeof importedRaw === "object" && !Array.isArray(importedRaw)
          ? { ...importedRaw }
          : {};
        // 送信済み墓碑（__sentAt）は候補ではない。インポートしてもメモリに入れない。
        Object.keys(importedNotes).forEach((key) => {
          const note = importedNotes[key];
          if (note && typeof note === "object" && note.__sentAt) delete importedNotes[key];
        });
        state.notes = importedNotes;
        // 2026-10-07: インポートは「足す」操作として扱う（差分による削除で
        // 他のタブの候補が消えないように baseline をインポート分だけリセット）。
        syncNotesBaseline();
        if (imported.fieldDefinitions) {
          state.fieldDefinitionVersion = imported.fieldDefinitionVersion ?? null;
          state.fieldDefinitions = mergeFieldDefinitions(imported.fieldDefinitions);
          persistFieldDefinitions();
        }
        persistNotes();
        renderAll();
      } catch (error) {
        alert("保存候補データJSONを読み込めませんでした。");
      }
    };
    reader.readAsText(file);
    event.target.value = "";
  }

  export function loadNotes() {
    try {
      migrateLegacyNotesStorage();
      const notes = {};
      for (const k of listStoredNoteKeys()) {
        const note = readStoredNote(k);
        // 送信済み（__sentAt）・キャンセル済み（__cancelledAt）の墓碑は保存候補ではない。
        // メモリ側に入れない（送らない）。
        if (note && typeof note === "object" && !note.__sentAt && !note.__cancelledAt) notes[decodeNoteStorageKey(k)] = note;
      }
      return notes;
    } catch {
      return {};
    }
  }

  export function persistNotes() {
    // 2026-10-07 修正（per-key ストレージ＋楽観ロック）:
    // このタブは「自分のキーのみ」を読み書きし、他タブのキーには触れない
    // （旧方式の全オブジェクト read-modify-write 競合による候補消失を構造上なくした）。
    // ① 自分のキーは「自分が見ていた digest と現在ストレージが一致」する（=以降誰も
    //    変更していない）ときだけ書く。現在値が同一内容の墓碑なら、自分も古いコピーを破棄。
    // ② このタブが消したキーは、以降誰も変更していないときだけ消す。
    // ③ 送信済み墓碑は、そのキーに新しい候補が無いときだけ書く（14日で期限切れ）。
    let removedStale = false;
    for (const [key, note] of Object.entries(state.notes)) {
      const myDigest = noteDigest(note);
      const k = noteStorageKey(key);
      const current = readStoredNote(k);
      // 2026-10-07: 同じ対象の**旧版**コピー。候補が「再作成→取り消し」で
      // 更新されると digest（updatedAt 含む）が変わるため、別タブの旧版候補は digest
      // 一致で破棄できず、保存で再送され取り消されたはずの削除が実行されてしまう。
      // 墓碑の __targetId / __sheetName で同一性を照合して破棄する。
      // （同じ対象に新しい候補が作られたタブは作成経路で墓碑を先に除去しているため、
      //   そのタブの現行候補はここで破棄されない。）
      const staleTargetCopy =
        current && typeof current === "object" && current.__cancelledAt &&
        current.__targetId != null && note && typeof note === "object" &&
        // 墓碑作成側（data-delete-note / toggleRepresentativeDelete）・サーバー適用側と
        // 同じ二重条件（旧保存データに targetType 無し・status のみの候補が残るため）。
        (note.targetType === "削除候補" || note.status === "deleteCandidate") &&
        String(note.targetId) === String(current.__targetId) &&
        current.__sheetName === note.sheetName;
      // 別タブが「このノートの同一コピー」を既に送った・キャンセルした（＝同じ対象の旧版を含む）
      // → 自分も古いコピーを破棄する。
      if (current && typeof current === "object" && (current.__sentAt || current.__cancelledAt) &&
          (current.__digest === myDigest || staleTargetCopy)) {
        delete state.notes[key];
        removedStale = true;
        continue;
      }
      const priorDigest = notesBaseline[key];
      if (current != null && priorDigest != null && noteDigest(current) !== priorDigest) {
        // 別タブが更新済み — ただし唯一の変更が「自分が最後に見た値の送信済み墓碑」の場合、
        // このタブのノートは送信済み値の上書き編集なので書く（書かないとリロードで
        // 編集が黙って失われる）。
        const currentIsTombForSeenValue =
          current && typeof current === "object" && current.__sentAt && current.__digest === priorDigest;
        // 逆に「自分が最後に見た値のキャンセル墓碑」なら、このタブのノートは
        // キャンセル済み候補の上書き編集なので破棄する（書くと別タブが取り消した
        // 削除候補が復活する）。
        const currentIsCancelledSeenValue =
          current && typeof current === "object" && current.__cancelledAt && current.__digest === priorDigest;
        if (currentIsCancelledSeenValue) {
          delete state.notes[key];
          removedStale = true;
          continue;
        }
        if (!currentIsTombForSeenValue) continue;
      }
      localStorage.setItem(k, JSON.stringify(note));
    }
    for (const key of Object.keys(notesBaseline)) {
      if (key in state.notes) continue;
      const k = noteStorageKey(key);
      const current = readStoredNote(k);
      if (current != null && noteDigest(current) !== notesBaseline[key]) continue;   // 別タブが更新済み → 消さない
      localStorage.removeItem(k);
    }
    for (const [key, tomb] of Object.entries(notesTombstones)) {
      const k = noteStorageKey(key);
      const current = readStoredNote(k);
      if (current && !(current.__sentAt && current.__digest === tomb.__digest)) continue;   // 新しい候補がある → 上書きしない
      localStorage.setItem(k, JSON.stringify(tomb));
    }
    const expireBefore = Date.now() - 14 * 86400 * 1000;
    for (const k of listStoredNoteKeys()) {   // 先にスナップショットしてから削除（削除でインデックスがずれる）
      const note = readStoredNote(k);
      if (note && typeof note === "object" && (note.__sentAt || note.__cancelledAt) && Date.parse(note.__sentAt || note.__cancelledAt) < expireBefore) localStorage.removeItem(k);
    }
    syncNotesBaseline();
    if (removedStale) renderNotes();
  }

  export function loadSaveStatus() {
    try {
      return JSON.parse(sessionStorage.getItem(saveStatusStorageKey) || "{}");
    } catch {
      return {};
    }
  }

  export function persistSaveStatus() {
    sessionStorage.setItem(saveStatusStorageKey, JSON.stringify(state.saveStatus || {}));
  }
