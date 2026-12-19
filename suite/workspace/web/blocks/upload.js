import { el, button, escapeHtml } from "./helpers.js";
import { UPLOAD_API } from "../api.js";

// upload ブロック（Drive 保存）。suggest→save→link_card 挿入。
// 失敗時はページ状態を触らず失敗を明示する（現行の作法）。
// 2026-12-16: 表示名を「Drive に保管」に変更（内部 type は
// 互換のため "upload" のまま・挙動は従来どおり）。
export default {
  type: "upload",
  label: "Drive に保管",
  icon: "☁",
  create() { return { type: "upload", text: "", data: {} }; },
  serialize(block) {
    return { type: "upload", text: block.text || "", data: { ...(block.data || {}) } };
  },
  convert(block, targetType) {
    if (targetType !== "text") return null;
    return { type: targetType, text: block.text || "", data: {} };
  },
  render(block, ctx) {
    const wrap = el("div", "block-content block-type-upload upload-box");
    wrap.appendChild(el("div", "small-muted upload-desc",
      "Drive に保管（お寺の記録として残す・人に渡す）"));
    // ブラウザ標準の file input（英語の
    // 「Choose File / No file chosen」）は隠し、Workspace の見た目の
    // 「ファイルを選ぶ」ボタン＋選んだファイル名表示にする（画像・PDF・
    // ギャラリーの .file-picker と同じ作法）。
    const fileInput = document.createElement("input");
    fileInput.type = "file";
    fileInput.addEventListener("change", () => {
      fileName.textContent = fileInput.files?.[0]?.name || "";
    });
    const fileName = el("span", "small-muted upload-file-name", "");
    const picker = el("label", "file-picker");
    picker.appendChild(fileInput);
    picker.appendChild(el("span", "file-picker-label", "ファイルを選ぶ"));
    const driveSelect = el("select", "select-input");
    const drives = Array.isArray(ctx.drives) ? ctx.drives : [];
    if (drives.length) {
      drives.forEach((drive) => {
        const option = document.createElement("option");
        option.value = drive.key;
        option.textContent = drive.name;
        driveSelect.appendChild(option);
      });
    } else {
      // 2026-12-16（依頼）: 英語フォールバックを日本語化。
      // 読込失敗の内容（ctx.drivesError）があれば補助表示する。
      const option = document.createElement("option");
      option.value = "";
      option.textContent = "保管先一覧を読み込めませんでした";
      driveSelect.appendChild(option);
      if (ctx.drivesError) {
        const note = el("div", "small-muted upload-error", String(ctx.drivesError));
        wrap.appendChild(note);
      }
    }
    const nameInput = el("input", "text-input");
    nameInput.placeholder = "保存名";
    const status = el("div", "small-muted");
    let uploadId = "";
    const suggestButton = button("保存名を確認", "soft-button");
    const saveButton = button("Driveへ保存", "primary-button");
    saveButton.disabled = true;

    suggestButton.addEventListener("click", async () => {
      if (!fileInput.files?.[0]) return;
      status.textContent = "確認中…";
      try {
        const result = await ctx.uploadSuggest(fileInput.files[0], driveSelect.value);
        uploadId = result.upload_id;
        nameInput.value = result.suggested_name || "";
        status.textContent = `${result.drive_name || ""} · ${result.extraction_status || ""}`;
        saveButton.disabled = false;
      } catch (error) {
        status.textContent = `失敗: ${error.message || "suggest failed"}`;
      }
    });
    saveButton.addEventListener("click", async () => {
      if (!uploadId) return;
      status.textContent = "保存中…";
      try {
        const result = await ctx.uploadSave(uploadId, driveSelect.value, nameInput.value);
        ctx.onUploadSaved(block, ctx.index, result);
      } catch (error) {
        status.textContent = `失敗: ${error.message || "save failed"}`;
      }
    });

    wrap.append(picker, fileName, driveSelect, nameInput, suggestButton, saveButton, status);
    return wrap;
  },
};