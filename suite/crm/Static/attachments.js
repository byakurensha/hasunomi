// 添付メタ表示・外部保存連携（env で有効化。既定 無効）

import { postOdsApi, reloadFromOds } from "./api.js?v=20261218-1";
import { renderDetail } from "./detail.js?v=20261218-1";
import { rowPrimaryId } from "./fields.js?v=20261218-1";
import { MAX_SHORT_YEAR, MIN_SHORT_YEAR, UPLOAD_API_BASE, apiMode, data, obituaryAttachmentDriveKey, obituaryAttachmentDriveName, rows, state } from "./state.js?v=20261218-1";
import { persistSaveStatus } from "./storage.js?v=20261218-1";
import { cssEscape, deathDateFilePart, escapeAttr, escapeHtml, fileExtension, fileStem, formatBytes, rawDeceasedName, sanitizeLocalFilename, todayFileDate } from "./util.js?v=20261218-1";

  export function attachmentRowsForPast(rowId) {
    return rows.attachments.filter((row) => row["対象シート"] === "過去帳明細" && row["対象ID"] === rowId);
  }

  export function renderAttachmentPanel(row, rowId) {
    const attachments = attachmentRowsForPast(rowId);
    const upload = state.attachmentUploads[rowId] || {};
    const saveDisabled = upload.upload_id ? "" : "disabled";
    return `
      <section class="attachment-panel">
        <div class="attachment-head">
          <div>
            <h5>添付資料</h5>
            <p>資料を外部保存先へ保存し、この過去帳明細に紐付けます。</p>
          </div>
          <span class="pill info">${attachments.length}件</span>
        </div>
        ${attachments.length ? `
          <div class="attachment-list">
            ${attachments.map((attachment) => renderAttachmentLink(attachment)).join("")}
          </div>
        ` : `<div class="attachment-empty">添付資料はまだありません。</div>`}
        ${apiMode && UPLOAD_API_BASE ? `
          <div class="attachment-upload" data-attachment-row="${escapeAttr(rowId)}">
            <div class="attachment-destination">
              <span>保存先</span>
              <strong>${escapeHtml(obituaryAttachmentDriveName)}</strong>
            </div>
            <label class="attachment-file">ファイル
              <input class="input" type="file" data-attachment-file="${escapeAttr(rowId)}">
            </label>
            <button class="mini-button" data-attachment-suggest="${escapeAttr(rowId)}">保存名を確認</button>
            ${upload.upload_id ? `
              <label class="attachment-name">保存名
                <input class="input" data-attachment-final-name="${escapeAttr(rowId)}" value="${escapeAttr(upload.finalName || "")}">
              </label>
              ${upload.warning ? `<div class="attachment-warning">${escapeHtml(upload.warning)}</div>` : ""}
              <button class="button primary" data-attachment-save="${escapeAttr(rowId)}" ${saveDisabled}>外部保存して紐付け</button>
            ` : ""}
            ${upload.status ? `<div class="attachment-status ${escapeAttr(upload.statusType || "")}">${escapeHtml(upload.status)}</div>` : ""}
          </div>
        ` : ""}
      </section>
    `;
  }

  export function renderAttachmentLink(attachment) {
    const name = attachment.display_name || attachment.file_id || "添付資料";
    const size = formatBytes(attachment.size);
    const meta = [
      attachment.uploaded_at ? `保存 ${attachment.uploaded_at}` : "",
      attachment.mime_type || "",
      size,
    ].filter(Boolean).join(" / ");
    return `
      <article class="attachment-item">
        <div>
          <strong>${escapeHtml(name)}</strong>
          ${meta ? `<p>${escapeHtml(meta)}</p>` : ""}
        </div>
        ${attachment.web_view_link ? `<a class="mini-button" href="${escapeAttr(attachment.web_view_link)}" target="_blank" rel="noopener">開く</a>` : ""}
      </article>
    `;
  }

  export function bindAttachmentControls() {
    document.querySelectorAll("[data-attachment-suggest]").forEach((button) => {
      button.addEventListener("click", () => prepareAttachmentUpload(button.dataset.attachmentSuggest));
    });
    document.querySelectorAll("[data-attachment-save]").forEach((button) => {
      button.addEventListener("click", () => saveAttachmentUpload(button.dataset.attachmentSave));
    });
  }

  export async function prepareAttachmentUpload(rowId) {
    const fileInput = document.querySelector(`[data-attachment-file="${cssEscape(rowId)}"]`);
    const file = fileInput?.files?.[0];
    if (!file) {
      alert("添付するファイルを選んでください。");
      return;
    }
    const row = rows.past.find((candidate) => rowPrimaryId(candidate, 0) === rowId);
    if (!row) {
      alert("対象の過去帳明細が見つかりません。");
      return;
    }
    setAttachmentUploadState(rowId, { status: "読み取り中です。", statusType: "" });
    const formData = new FormData();
    formData.append("drive_key", obituaryAttachmentDriveKey);
    formData.append("source", "crm_obituary");
    formData.append("file", file);
    try {
      const response = await fetch(`${UPLOAD_API_BASE}/suggest`, {
        method: "POST",
        body: formData,
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "ファイルを読み取れませんでした。");
      const naming = attachmentFilename(row, file.name);
      setAttachmentUploadState(rowId, {
        ...data,
        drive_key: obituaryAttachmentDriveKey,
        finalName: naming.filename,
        warning: naming.warning,
        status: "保存名を確認してください。",
        statusType: "ok",
      });
    } catch (error) {
      setAttachmentUploadState(rowId, { status: error.message || String(error), statusType: "error" });
    }
  }

  export async function saveAttachmentUpload(rowId) {
    const upload = state.attachmentUploads[rowId];
    const finalNameInput = document.querySelector(`[data-attachment-final-name="${cssEscape(rowId)}"]`);
    const finalName = finalNameInput?.value?.trim() || "";
    if (!upload?.upload_id) return;
    if (!finalName) {
      alert("保存名を入力してください。");
      return;
    }
    setAttachmentUploadState(rowId, { ...upload, finalName, status: "外部保存先へ保存中です。", statusType: "" });
    try {
      const saveResponse = await fetch(`${UPLOAD_API_BASE}/save`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          upload_id: upload.upload_id,
          drive_key: upload.drive_key,
          filename: finalName,
          source: "crm_obituary",
        }),
      });
      const driveData = await saveResponse.json();
      if (!saveResponse.ok) throw new Error(driveData.error || "外部保存先へ保存できませんでした。");
      await postOdsApi("save-attachment", {
        targetSheet: "過去帳明細",
        targetId: rowId,
        file_id: driveData.file_id || "",
        web_view_link: driveData.web_view_link || "",
        display_name: driveData.filename || finalName,
        mime_type: driveData.mime_type || "",
        size: String(driveData.size || ""),
        uploaded_at: new Date().toISOString(),
        source: "crm_obituary",
      });
      delete state.attachmentUploads[rowId];
      // 2026-10-07: 添付ファイル保存は項目定義の変更フラグや保留中の batchId を消さない
      // （旧コードは saveStatus ごと上書きして fieldDefinitionsDirty: false にしていた）
      state.saveStatus.state = "saved";
      state.saveStatus.at = new Date().toISOString();
      persistSaveStatus();
      reloadFromOds();
    } catch (error) {
      setAttachmentUploadState(rowId, { ...upload, finalName, status: error.message || String(error), statusType: "error" });
    }
  }

  export function setAttachmentUploadState(rowId, upload) {
    state.attachmentUploads[rowId] = upload;
    renderDetail();
  }

  export function attachmentFilename(row, originalName) {
    const ext = fileExtension(originalName);
    const fallbackStem = fileStem(originalName) || "添付資料";
    const death = deathDateInfo(row);
    const datePart = death.datePart || todayFileDate();
    const name = rawDeceasedName(row);
    const namePart = name || fallbackStem;
    const warnings = [];
    if (death.note) warnings.push(death.note);
    if (!name) warnings.push("故人名が空のため、元ファイル名を使っています。必要なら保存名を修正してください。");
    return {
      filename: sanitizeLocalFilename(`${datePart}_${namePart}${ext}`),
      warning: warnings.join(" "),
    };
  }

  // 昔の命日も**命日のまま**保存名にする。2 桁年では 1922 年を「220402」と書くと 2022 年と
  // 読めてしまうため、アップロード アプリ側が 1968 年以前・2069 年以降を **8 桁（YYYYMMDD）**
  // に正規化して保存する（2026-09-14 改訂・ユーザー方針「過去帳として使えるように」）。
  // ここでは命日をそのまま渡し、8 桁になる場合だけ画面で知らせる。
  export function deathDateInfo(row) {
    const datePart = deathDateFilePart(row);
    if (!datePart) return { datePart: "", note: "" };
    const year = Number(datePart.slice(0, 4));
    if (Number.isInteger(year) && (year < MIN_SHORT_YEAR || year > MAX_SHORT_YEAR)) {
      return {
        datePart,
        note: `命日が ${year} 年のため、保存名の日付は 8 桁（${datePart.replace(/-/g, "")}…）になります。`,
      };
    }
    return { datePart, note: "" };
  }
