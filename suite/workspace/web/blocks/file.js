// ファイルブロック: 画像・PDF・Office 以外のファイル
// （zip/txt/csv/mp3 等）。編集・プレビューは Office と PDF のみで、ここでは
// ダウンロードと名前・版の表示のみ。「Drive に保管」は共通控件（drive-store.js）。
// / メニューには出さず「ファイルを追加」（slash.js の file_add）から作る。
import { el } from "./helpers.js";
import { fileEndpoints } from "../api.js";
import { createDriveSaveControl, renderDriveSavedLine } from "../drive-store.js";

const EXT_ICONS = {
  ".zip": "🗜️", ".gz": "🗜️", ".tar": "🗜️", ".7z": "🗜️", ".rar": "🗜️",
  ".txt": "📄", ".md": "📄", ".csv": "📄", ".log": "📄",
  ".mp3": "🎵", ".wav": "🎵", ".m4a": "🎵", ".ogg": "🎵",
  ".mp4": "🎬", ".mov": "🎬", ".webm": "🎬",
  ".png": "🖼", ".jpg": "🖼", ".jpeg": "🖼", ".gif": "🖼", ".svg": "🖼", ".webp": "🖼",
  ".pdf": "📕",
};

export function fileIcon(ext, kind) {
  const key = String(ext || "").toLowerCase();
  if (EXT_ICONS[key]) return EXT_ICONS[key];
  return kind === "other" ? "📁" : "📎";
}

export default {
  type: "file",
  label: "ファイル",
  icon: "📁",
  // / メニューには出さない（「ファイルを追加」の file_add 項目から生成する）。
  menuHidden: true,
  create() { return { type: "file", text: "", data: {} }; },
  serialize(block) {
    return { type: "file", text: block.text || "", data: { ...(block.data || {}) } };
  },
  convert(block, targetType) {
    if (targetType !== "text") return null;
    return { type: targetType, text: block.text || "", data: {} };
  },
  render(block, ctx) {
    const wrap = el("div", "block-content block-type-office office-file");
    const fileId = block.data?.file_id;
    if (!fileId) {
      wrap.appendChild(el("div", "office-placeholder",
        block.text || "ファイルが未連結です（/ メニューの「ファイルを追加」から選べます）"));
      return wrap;
    }

    // --- ヘッダ行（アイコン・名前・版・更新者＋時刻） ---
    const header = el("div", "office-file-header");
    const icon = el("span", "office-file-icon", fileIcon(block.data?.ext, block.data?.kind));
    const nameEl = el("strong", "office-file-name", block.text || block.data?.name || "（無題）");
    const versionEl = el("span", "office-file-version", "");
    const metaEl = el("span", "office-file-meta small-muted", "");
    header.append(icon, nameEl, versionEl, metaEl);
    wrap.appendChild(header);

    // --- Drive に保管済み（日時・保管先）の表示（files テーブルの記録を映す） ---
    const savedEl = el("div", "small-muted drive-saved");
    wrap.appendChild(savedEl);

    // --- ボタン行（ダウンロード・Drive に保管。編集・プレビューは Office のみ） ---
    const actions = el("div", "office-file-actions");
    const downloadLink = el("a", "soft-button", "ダウンロード");
    downloadLink.href = fileEndpoints.downloadUrl(fileId);
    downloadLink.download = "";
    downloadLink.rel = "noopener";
    actions.appendChild(downloadLink);
    wrap.appendChild(actions);

    const driveControl = createDriveSaveControl({
      getFile: async () => {
        const meta = await fileEndpoints.get(fileId);
        const file = meta?.file || {};
        const blob = await fetch(fileEndpoints.downloadUrl(fileId)).then((response) => {
          if (!response.ok) throw new Error(`ダウンロード失敗（HTTP ${response.status}）`);
          return response.blob();
        });
        const ext = file.ext || "";
        return new File([blob], `${file.name || fileId}${ext}`, {
          type: blob.type || "application/octet-stream",
        });
      },
      onSaved: async (record) => {
        const payload = await fileEndpoints.driveSave(fileId, record);
        return payload?.file?.drive_saved || null;
      },
    });
    wrap.appendChild(driveControl);

    // --- メタ情報の非同期更新（名前・版・拡張子・Drive 保管記録） ---
    async function refreshMeta() {
      try {
        const payload = await fileEndpoints.get(fileId);
        const file = payload?.file || {};
        nameEl.textContent = file.name || block.text || "（無題）";
        icon.textContent = fileIcon(file.ext, file.kind);
        versionEl.textContent = `版${file.current_version ?? "?"}`;
        const when = file.updated_at || file.created_at || "";
        metaEl.textContent = String(when).slice(0, 16).replace("T", " ");
        block.data = { ...(block.data || {}), file_id: fileId, kind: file.kind, name: file.name,
                        ext: file.ext || "", current_version: file.current_version };
        renderDriveSavedLine(savedEl, file.drive_saved);
      } catch {
        metaEl.textContent = "（情報取得失敗）";
      }
    }
    refreshMeta();

    return wrap;
  },
};