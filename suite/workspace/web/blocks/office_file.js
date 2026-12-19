// ファイル（Office）ブロック（+2 の WOPI 側）。
// 表示: アイコン・名前・版・更新者＋時刻＋Drive 保管済み。ボタン: 開いて編集・
// プレビュー・ダウンロード・版の履歴・Drive に保管（// 旧「Drive に書き出し」は共通の「Drive に保管」＝web/drive-store.js に置き換え）。
// 編集は 「新しいタブで全面編集」
// （office.html?file=<id> をクリックの同期処理で window.open）。プレビューは
// ブロック内 iframe（既存 PDF 表示と同じ仕組み）。/ メニューには出さず
// slash.js の「新規 文書/表計算/プレゼン」「Office ファイルを追加」から作る。
import { el, button } from "./helpers.js";
import { fileEndpoints } from "../api.js";
import { openOfficeTab } from "../office-view.js"; // 新しいタブで全面編集
import { createDriveSaveControl, renderDriveSavedLine } from "../drive-store.js";

const KIND_ICONS = {
  docx: "📄", odt: "📄",
  xlsx: "📊", ods: "📊",
  pptx: "📽️", odp: "📽️",
};

export function kindIcon(kind) {
  return KIND_ICONS[String(kind || "")] || "📎";
}

// 更新者の表示（最新版の saved_by。user email / "ai" / "agent:<name>" をそのまま出す）
function updaterLabel(savedBy) {
  const value = String(savedBy || "").trim();
  if (!value) return "";
  if (value.startsWith("agent:")) return value.slice(6);
  return value;
}

// 版の経路表示（英語トークン→日本語。server は
// upload/new/editor/agent/import の 5 種。未知の値はそのまま出す）
const SOURCE_LABELS = {
  upload: "アップロード",
  new: "新規作成",
  editor: "編集",
  agent: "エージェント",
  import: "インポート",
};
function sourceLabel(value) {
  const key = String(value || "").trim();
  return SOURCE_LABELS[key] || key;
}

export default {
  type: "office_file",
  label: "ファイル（Office）",
  icon: "📎",
  // / メニューには出さない（slash.js の office 項目から生成する。menuHidden は
  // blocks/index.js の blockMenuItems 側では見えないので slash.js が filter する）
  menuHidden: true,
  create() {
    return { type: "office_file", text: "", data: {} };
  },
  serialize(block) {
    return { type: "office_file", text: block.text || "", data: { ...(block.data || {}) } };
  },
  convert(block, targetType) {
    if (targetType !== "text") return null;
    return { type: targetType, text: block.text || "", data: {} };
  },
  render(block, ctx) {
    const wrap = el("div", "block-content block-type-office office-file");
    const fileId = block.data?.file_id;
    const status = el("div", "small-muted office-status");
    if (!fileId) {
      wrap.appendChild(el("div", "office-placeholder",
        block.text || "Office ファイルが未連結です（/ メニューの「Office ファイルを追加」から選べます）"));
      return wrap;
    }

    // --- ヘッダ行（アイコン・名前・版・更新者＋時刻） ---
    const header = el("div", "office-file-header");
    const icon = el("span", "office-file-icon", kindIcon(block.data?.kind));
    const nameEl = el("strong", "office-file-name", block.text || block.data?.name || "（無題）");
    const versionEl = el("span", "office-file-version", "");
    const metaEl = el("span", "office-file-meta small-muted", "");
    header.append(icon, nameEl, versionEl, metaEl);
    wrap.appendChild(header);
    if (block.data?.lock) {
      const lockEl = el("div", "office-file-lock small-muted",
        `編集中（${block.data.lock.locked_by || "他ユーザー"}・${block.data.lock.expires_at || ""} まで）`);
      wrap.appendChild(lockEl);
    }
    // Drive に保管済み（日時・保管先）の表示（files テーブルの記録を映す）
    const savedEl = el("div", "small-muted drive-saved");
    wrap.appendChild(savedEl);

    // --- ボタン行 ---
    const actions = el("div", "office-file-actions");
    const editButton = button("開いて編集", "primary-button");
    editButton.addEventListener("click", () => {
      // 新しいタブで全面編集（クリックの同期処理で開く＝ポップアップ ブロッカー回避。
      // API 呼び出しは新しいタブ側 office.html）。window が無い環境（node テスト）は
      // 従来経路（ctx.onOfficeEdit＝中央ビュー）にフォールバック。
      const opened = openOfficeTab(fileId);
      if (!opened) {
        if (typeof ctx.onOfficeEdit === "function") ctx.onOfficeEdit(fileId);
        return;
      }
      // タブから戻った時（フォーカス復帰）に版・更新者・時刻を取り直す
      if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
        window.addEventListener("focus", () => { refreshMeta(); }, { once: true });
      }
    });
    const previewButton = button("プレビュー", "soft-button");
    const downloadLink = el("a", "soft-button", "ダウンロード");
    downloadLink.href = fileEndpoints.downloadUrl(fileId);
    downloadLink.download = "";
    downloadLink.rel = "noopener";
    const historyButton = button("版の履歴", "soft-button");
    actions.append(editButton, previewButton, downloadLink, historyButton);
    wrap.appendChild(actions);
    wrap.appendChild(status);

    // --- Drive に保管（共通控件・suggest→確認→save→Workspace 側に記録） ---
    const driveControl = createDriveSaveControl({
      getFile: async () => {
        const meta = await fileEndpoints.get(fileId);
        const file = meta?.file || {};
        const blob = await fetch(fileEndpoints.downloadUrl(fileId)).then((response) => {
          if (!response.ok) throw new Error(`ダウンロード失敗（HTTP ${response.status}）`);
          return response.blob();
        });
        const ext = file.ext || (file.kind && file.kind !== "other" ? `.${file.kind}` : "");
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

    // --- プレビュー（ブロック内 iframe・既存 PDF 表示と同じ仕組み） ---
    const previewBox = el("div", "office-preview hidden");
    const previewFrame = el("iframe", "office-preview-frame");
    previewFrame.title = "PDF プレビュー";
    previewFrame.loading = "lazy";
    previewBox.appendChild(previewFrame);
    let previewOpen = false;
    previewButton.addEventListener("click", () => {
      previewOpen = !previewOpen;
      previewBox.classList.toggle("hidden", !previewOpen);
      if (previewOpen && !previewFrame.src) {
        previewFrame.src = fileEndpoints.previewUrl(fileId);
      }
      previewButton.textContent = previewOpen ? "プレビューを閉じる" : "プレビュー";
    });
    wrap.appendChild(previewBox);

    // --- 版の履歴（展開時に取得・復元は新版として記録。base_version は app.js 側で現行版を取る） ---
    const historyBox = el("div", "office-history hidden");
    let historyOpen = false;
    historyButton.addEventListener("click", async () => {
      historyOpen = !historyOpen;
      historyBox.classList.toggle("hidden", !historyOpen);
      historyButton.textContent = historyOpen ? "履歴を閉じる" : "版の履歴";
      if (!historyOpen || historyBox.dataset.loaded === "1") return;
      historyBox.textContent = "版を読み込み中…";
      try {
        const payload = await fileEndpoints.versions(fileId);
        const versions = Array.isArray(payload?.versions) ? payload.versions : [];
        historyBox.innerHTML = "";
        if (!versions.length) {
          historyBox.appendChild(el("div", "small-muted", "（版がありません）"));
        } else {
          versions.forEach((version) => {
            const row = el("div", "office-history-row");
            const label = el("span", "office-history-label",
              `版${version.version}・${updaterLabel(version.saved_by) || "—"}・${sourceLabel(version.source)}・${String(version.created_at || "").slice(0, 19).replace("T", " ")}`);
            row.appendChild(label);
            const dl = el("a", "soft-button compact", "ダウンロード"); // 英語→日本語
            dl.href = fileEndpoints.downloadUrl(fileId, version.version);
            dl.rel = "noopener";
            row.appendChild(dl);
            // 復元は「新版として記録」（base_version は ctx 側で現在の版を取得して送る）
            const restore = button("復元", "soft-button compact");
            restore.addEventListener("click", async () => {
              restore.disabled = true;
              try {
                if (typeof ctx.onOfficeRestore !== "function") throw new Error("復元できません");
                await ctx.onOfficeRestore(fileId, version.version);
                status.textContent = `版${version.version} を復元しました（新版として記録）`;
                historyBox.dataset.loaded = "";
              } catch (error) {
                status.textContent = `復元失敗: ${error?.message || error}`;
              } finally {
                restore.disabled = false;
              }
            });
            row.appendChild(restore);
            historyBox.appendChild(row);
          });
        }
        historyBox.dataset.loaded = "1";
      } catch (error) {
        historyBox.textContent = `版の取得に失敗: ${error?.message || error}`;
      }
    });
    wrap.appendChild(historyBox);

    // --- メタ情報の非同期更新（名前・版・更新者＋時刻。失敗しても表示は崩さない） ---
    // 「開いて編集」で新しいタブを開いた後、
    // タブから戻った時（フォーカス復帰）にも取り直して表示を更新する。
    async function refreshMeta() {
      try {
        const payload = await fileEndpoints.get(fileId);
        const file = payload?.file || {};
        nameEl.textContent = file.name || block.text || "（無題）";
        icon.textContent = kindIcon(file.kind);
        versionEl.textContent = `版${file.current_version ?? "?"}`;
        let updater = file.created_by || "";
        let when = file.updated_at || file.created_at || "";
        try {
          const versionsPayload = await fileEndpoints.versions(fileId);
          const latest = Array.isArray(versionsPayload?.versions) ? versionsPayload.versions[0] : null;
          if (latest) {
            updater = latest.saved_by || updater;
            when = latest.created_at || when;
          }
        } catch {
          // 版が読めなくても作成者＋更新時刻は出す
        }
        const who = updaterLabel(updater);
        metaEl.textContent = who ? `${who}・${String(when).slice(0, 16).replace("T", " ")}` : String(when).slice(0, 16).replace("T", " ");
        block.data = { ...(block.data || {}), file_id: fileId, kind: file.kind, name: file.name,
                        current_version: file.current_version, lock: file.lock || null };
        renderDriveSavedLine(savedEl, file.drive_saved);
      } catch {
        metaEl.textContent = "（情報取得失敗）";
      }
    }
    refreshMeta();

    return wrap;
  },
};