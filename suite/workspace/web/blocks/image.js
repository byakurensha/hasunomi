import { el } from "./helpers.js";
import { endpoints } from "../api.js";
import { createDriveSaveControl, renderDriveSavedLine } from "../drive-store.js";

// 画像添付ブロック（アプリ内保存）。attachment_id があるときは実体を表示。
// 2026-12-16: 「Drive に保管」共通控件（添付の記録は
// attachments テーブル・POST /api/v2/attachments/<id>/drive-save）。
export default {
  type: "image",
  label: "画像",
  icon: "🖼",
  create() { return { type: "image", text: "", data: {} }; },
  serialize(block) {
    return { type: "image", text: block.text || "", data: { ...(block.data || {}) } };
  },
  convert(block, targetType) {
    const textLike = new Set(["text"]);
    if (!textLike.has(targetType)) return null;
    return { type: targetType, text: block.text || "", data: {} };
  },
  render(block, ctx) {
    const wrap = el("div", "block-content block-type-image");
    const attachmentId = block.data?.attachment_id;
    const hasAttachment = Boolean(attachmentId && !String(attachmentId).startsWith("pending-"));
    if (hasAttachment) {
      const img = document.createElement("img");
      img.draggable = false; // img のネイティブ drag を奪わない
      img.className = "image-preview";
      img.src = ctx.attachmentUrl(attachmentId);
      img.alt = block.text || "image";
      wrap.appendChild(img);
      // Drive に保管済み（日時・保管先）の表示と共通控件
      const savedEl = el("div", "small-muted drive-saved");
      wrap.appendChild(savedEl);
      const driveControl = createDriveSaveControl({
        getFile: async () => {
          const blob = await fetch(ctx.attachmentUrl(attachmentId)).then((response) => {
            if (!response.ok) throw new Error(`添付の取得に失敗（HTTP ${response.status}）`);
            return response.blob();
          });
          return new File([blob], block.text || block.data?.original_name || "attachment", {
            type: blob.type || "application/octet-stream",
          });
        },
        onSaved: async (record) => {
          const payload = await endpoints.attachmentDriveSave(attachmentId, record);
          return payload?.attachment?.drive_saved || null;
        },
      });
      wrap.appendChild(driveControl);
      (async () => {
        try {
          const payload = await endpoints.attachmentMeta(attachmentId);
          renderDriveSavedLine(savedEl, payload?.attachment?.drive_saved);
        } catch {
          // 記録が読めなくても表示は崩さない
        }
      })();
    } else {
      wrap.appendChild(el("div", "image-placeholder", block.text || "画像・未取得")); // 英語→日本語
    }
    const input = document.createElement("input");
    input.type = "file";
    input.accept = "image/*";
    input.addEventListener("change", async () => {
      if (!input.files?.[0]) return;
      ctx.onUploadFile(block, input.files[0], "image");
    });
    const picker = el("label", "file-picker");
    picker.appendChild(input);
    picker.appendChild(el("span", "file-picker-label", "画像を選択"));
    wrap.appendChild(picker);
    return wrap;
  },
};