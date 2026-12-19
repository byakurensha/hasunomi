// 共通「Drive に保管」（作業は Workspace、保管は Drive）。
// upload アプリの既存 API（drives → suggest → 確認 → save）を使う。保存成功後は
// 呼び出し側が Workspace 側で「Drive に保管済み（日時・保管先）」を記録する
// （files: POST /api/v2/files/<id>/drive-save、添付: POST /api/v2/attachments/<id>/drive-save）。
// 純粋ロジック（pickDriveKey / driveNameOf / buildDriveRecord / formatDriveSaved /
// runDriveSave）は DOM なしで node --test できる。
import { el, button } from "./blocks/helpers.js";
import { uploadEndpoints } from "./api.js";

// 共有ドライブのキー（既定は先頭。upload ブロックの既存経路と同じ考え方）。
export function pickDriveKey(drives) {
  const list = Array.isArray(drives) ? drives : [];
  const first = list[0];
  if (!first) return "";
  return first.key || first.name || String(first);
}

export function driveNameOf(drives, key) {
  const list = Array.isArray(drives) ? drives : [];
  const found = list.find((drive) => (drive?.key || drive?.name || String(drive)) === key);
  return found?.name || found?.drive_name || key;
}

// save 応答から記録組み立て（fallback は suggest 時点の値）。
export function buildDriveRecord(saveResult, fallback) {
  return {
    drive_key: saveResult?.drive_key || fallback?.drive_key || "",
    drive_name: saveResult?.drive_name || fallback?.drive_name || "",
    filename: saveResult?.filename || fallback?.filename || "",
    url: saveResult?.web_view_link || "",
  };
}

// 「Drive に保管済み（日時・保管先）」の表示文。
export function formatDriveSaved(saved) {
  const at = String(saved?.at || "").slice(0, 16).replace("T", " ");
  const where = saved?.name || saved?.key || "";
  return `Drive に保管済み（${at}${where ? `・${where}` : ""}）`;
}

// suggest → 確認 → save の共通フロー。deps はテスト差し替え用（既定は upload アプリ API）。
// confirm(proposal) が false を返したらnull（キャンセル）。proposal は
// { drive_key, drive_name, filename, upload_id }。
export async function runDriveSave(file, deps = {}) {
  const drivesFetch = deps.drives || uploadEndpoints.drives;
  const suggest = deps.suggest || uploadEndpoints.suggest;
  const save = deps.save || uploadEndpoints.save;
  const confirm = deps.confirm;
  const drivesPayload = await drivesFetch();
  const drives = Array.isArray(drivesPayload?.drives) ? drivesPayload.drives : [];
  const driveKey = pickDriveKey(drives);
  if (!driveKey) throw new Error("共有ドライブが選べません（Upload アプリを確認してください）");
  const driveName = driveNameOf(drives, driveKey);
  const suggested = await suggest(file, driveKey);
  if (!suggested?.upload_id) throw new Error(suggested?.error || "suggest 失敗");
  const proposal = {
    drive_key: driveKey,
    drive_name: suggested.drive_name || driveName,
    filename: suggested.suggested_name || file?.name || "",
    upload_id: suggested.upload_id,
  };
  if (typeof confirm === "function") {
    const ok = await confirm(proposal);
    if (!ok) return null;
  }
  const result = await save(proposal.upload_id, driveKey, proposal.filename);
  if (result?.ok === false) throw new Error(result.error || "save 失敗");
  return buildDriveRecord(result, {
    drive_key: driveKey,
    drive_name: proposal.drive_name,
    filename: proposal.filename,
  });
}

// 記録行の描画（「Drive に保管済み（日時・保管先）」＋ Drive のリンク）。
export function renderDriveSavedLine(container, saved) {
  container.textContent = "";
  if (!saved || !saved.at) return;
  container.appendChild(el("span", "drive-saved-line", formatDriveSaved(saved)));
  if (saved.url) {
    const link = el("a", "open-link", "保管先を開く");
    link.href = saved.url;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    container.appendChild(document.createTextNode(" "));
    container.appendChild(link);
  }
}

// ブロックに「Drive に保管」の控件を載せる（ボタン＋確認パネル＋状態表示）。
// getFile() が File を返す（添付実体 / ファイル DL）。onSaved(record) は Workspace 側の
// 記録呼び出し（返値はサーバの記録 {at, key, name, url} 等）。
export function createDriveSaveControl({ getFile, onSaved, label = "Drive に保管" }) {
  const wrap = el("div", "drive-save-control");
  const status = el("div", "small-muted drive-save-status");
  const trigger = button(label, "soft-button");
  const panel = el("div", "drive-save-panel hidden");
  const whereEl = el("div", "small-muted", "");
  const nameInput = el("input", "text-input");
  nameInput.placeholder = "保存名";
  const saveBtn = button("保管する", "primary-button");
  const cancelBtn = button("キャンセル", "soft-button");
  let uploadId = "";
  let driveKey = "";
  let driveName = "";

  trigger.addEventListener("click", async () => {
    trigger.disabled = true;
    status.textContent = "保管先を確認中…";
    try {
      const file = await getFile();
      if (!file) throw new Error("対象のファイルを取得できません。");
      const drivesPayload = await uploadEndpoints.drives();
      const drives = Array.isArray(drivesPayload?.drives) ? drivesPayload.drives : [];
      driveKey = pickDriveKey(drives);
      if (!driveKey) throw new Error("共有ドライブが選べません（Upload アプリを確認してください）");
      driveName = driveNameOf(drives, driveKey);
      const suggested = await uploadEndpoints.suggest(file, driveKey);
      if (!suggested?.upload_id) throw new Error(suggested?.error || "suggest 失敗");
      uploadId = suggested.upload_id;
      whereEl.textContent = `保管先: ${suggested.drive_name || driveName}`;
      nameInput.value = suggested.suggested_name || file.name || "";
      panel.classList.remove("hidden");
      status.textContent = "";
    } catch (error) {
      status.textContent = `失敗: ${error?.message || error}`;
    } finally {
      trigger.disabled = false;
    }
  });

  cancelBtn.addEventListener("click", () => {
    panel.classList.add("hidden");
    uploadId = "";
    status.textContent = "";
  });

  saveBtn.addEventListener("click", async () => {
    if (!uploadId) return;
    saveBtn.disabled = true;
    status.textContent = "Drive へ保管中…";
    try {
      const filename = String(nameInput.value || "").trim();
      const result = await uploadEndpoints.save(uploadId, driveKey, filename);
      if (result?.ok === false) throw new Error(result.error || "save 失敗");
      const record = buildDriveRecord(result, {
        drive_key: driveKey,
        drive_name: driveName,
        filename: filename || result?.filename || "",
      });
      panel.classList.add("hidden");
      uploadId = "";
      const saved = await onSaved(record);
      renderDriveSavedLine(status, saved && saved.at ? saved : record);
    } catch (error) {
      status.textContent = `失敗: ${error?.message || error}`;
    } finally {
      saveBtn.disabled = false;
    }
  });

  const buttonRow = el("div", "drive-save-buttons");
  buttonRow.append(saveBtn, cancelBtn);
  panel.append(whereEl, nameInput, buttonRow);
  wrap.append(trigger, panel, status);
  return wrap;
}