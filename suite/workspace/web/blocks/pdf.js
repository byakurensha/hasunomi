import { el } from "./helpers.js";
import { endpoints } from "../api.js";
import { createDriveSaveControl, renderDriveSavedLine } from "../drive-store.js";

// PDF 添付ブロック（アプリ内保存）。
// 2026-12-16: 「Drive に保管」共通控件（添付の記録は
// attachments テーブル・POST /api/v2/attachments/<id>/drive-save）。
export default {
  type: "pdf",
  label: "PDF",
  icon: "📄",
  create() { return { type: "pdf", text: "", data: {} }; },
  serialize(block) {
    return { type: "pdf", text: block.text || "", data: { ...(block.data || {}) } };
  },
  convert(block, targetType) {
    if (targetType !== "text") return null;
    return { type: targetType, text: block.text || "", data: {} };
  },
  render(block, ctx) {
    const wrap = el("div", "block-content block-type-pdf");
    const attachmentId = block.data?.attachment_id;
    const hasAttachment = Boolean(attachmentId && !String(attachmentId).startsWith("pending-"));
    if (hasAttachment) {
      const url = ctx.attachmentUrl(attachmentId);
      const header = el("div", "pdf-header");
      header.appendChild(el("span", "pdf-icon", "PDF"));
      header.appendChild(el("strong", "pdf-name", block.text || "PDF"));
      const open = el("a", "open-link", "開く"); // 英語→日本語
      open.href = url;
      open.target = "_blank";
      open.rel = "noopener noreferrer";
      header.appendChild(open);
      // Notion 同様にヘッダーへ「ダウンロード」を追加
      const download = el("a", "open-link pdf-download", "ダウンロード");
      download.href = url;
      download.download = block.text || "attachment.pdf";
      download.rel = "noopener noreferrer";
      header.appendChild(download);
      const frame = el("iframe", "pdf-preview");
      frame.src = url;
      frame.title = block.text || "PDF プレビュー";
      frame.loading = "lazy";
      wrap.append(header, frame);
      // Drive に保管済み（日時・保管先）の表示と共通控件
      const savedEl = el("div", "small-muted drive-saved");
      wrap.appendChild(savedEl);
      const driveControl = createDriveSaveControl({
        getFile: async () => {
          const blob = await fetch(url).then((response) => {
            if (!response.ok) throw new Error(`添付の取得に失敗（HTTP ${response.status}）`);
            return response.blob();
          });
          return new File([blob], block.text || block.data?.original_name || "attachment.pdf", {
            type: blob.type || "application/pdf",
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
      wrap.appendChild(el("div", "pdf-placeholder", block.text || "PDFを追加"));
    }
    const input = document.createElement("input");
    input.type = "file";
    input.accept = "application/pdf,.pdf";
    input.addEventListener("change", () => {
      if (!input.files?.[0]) return;
      ctx.onUploadFile(block, input.files[0], "pdf");
    });
    const picker = el("label", "file-picker");
    picker.appendChild(input);
    picker.appendChild(el("span", "file-picker-label", "PDFを選択"));
    wrap.appendChild(picker);
    return wrap;
  },
};