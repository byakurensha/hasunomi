// ページ操作（作成・タイトル・アイコン・移動・アーカイブ・お気に入り・並べ替え・
// デイリー・全体図入口・アップロード）。app.js から分割。
import { state, pageById, clone, descendantIds } from "./state.js";
import { endpoints, v2Endpoints, fileEndpoints } from "./api.js";
import { el, button } from "./blocks/helpers.js";
import { renderSidebar, renderArchiveList } from "./sidebar.js";

const EMOJIS = "😀 😃 😄 😁 😆 😅 😂 🙂 🙃 😉 😊 😇 🥰 😍 🤩 😘 😋 😌 😎 🤓 🧐 🤔 🤗 🤝 🙏 👏 🙌 👍 👎 👌 ✌️ 👋 👤 👥 🧑 👨 👩 🧓 👶 🧑‍💼 🧑‍💻 🧑‍🏫 🧑‍🔧 🧑‍🎨 🧘 🌸 🌼 🌻 🌷 🌲 🌳 🌴 🌿 🍀 🪷 🌙 ⭐ ✨ ⚡ 🔥 💧 🌊 ☀️ ☁️ 🌈 🍎 🍊 🍋 🍌 🍇 🍓 🍑 🍒 🍙 🍚 🍜 🍣 🍵 ☕ 🍺 🍻 🍷 🎂 🎉 🎊 🎈 🎁 🎵 🎧 🎤 🎬 🎨 📷 📻 🏆 🚗 🚌 🚃 🚄 ✈️ 🚢 🚲 🏠 🏢 🏫 🏥 🏦 ⛩️ 🛕 ⛰️ 💻 🖥️ ⌨️ 🖱️ 📱 ☎️ 📞 📠 🔋 💡 🔦 🕯️ 🧭 ⏰ ⌛ 🔑 🔒 🔓 🔨 🪛 ⚙️ 🧰 💊 🧾 💰 💳 📦 📌 📍 ✂️ ✏️ 🖊️ 📝 📄 📃 📑 📊 📈 📉 🗂️ 📁 📂 🗃️ 🗒️ 📅 📆 📚 🔖 ❤️ 🧡 💛 💚 💙 💜 🤍 🤎 🖤 💯 ✅ ☑️ ✔️ ❌ ⚠️ ❓ ❗ 🔔 🔕 🔴 🟠 🟡 🟢 🔵 🟣 ⚫ ⚪ ⬆️ ⬇️ ➡️ ⬅️".split(" ");

let hooks = {};
export function initPageActions(h = {}) {
  hooks = h; // { openPage, refresh, loadPage, setStatus, openSystemPage, editorCtx, persistCurrent }
}

export async function createPage() {
  const parentId = state.currentPageId || "workspace";
  try {
    const payload = await endpoints.createPage({ parent_id: parentId, title: "無題" });
    await hooks.refresh();
    if (payload?.page_id) await hooks.openPage(payload.page_id, { push: true });
  } catch (error) {
    hooks.setStatus(`作成失敗: ${error.message}`);
  }
}

const titleDrafts = new Map();
const metadataBusy = new Set();
export function hasMetadataEdits() {
  return metadataBusy.size > 0 || titleDrafts.size > 0;
}

export function showTitle(page, element) {
  const draft = titleDrafts.get(page.id);
  element.dataset.pageId = page.id;
  element.dataset.expected = draft?.expected ?? page.title;
  element.textContent = draft?.title ?? (page.title || "（無題）");
}

export function trackTitle() {
  const el = document.querySelector("#pageTitle");
  if (!el?.isContentEditable || !el.dataset.pageId) return;
  const title = el.textContent.trim();
  if (title === el.dataset.expected) titleDrafts.delete(el.dataset.pageId);
  else titleDrafts.set(el.dataset.pageId, {title, expected: el.dataset.expected});
}

function recordMetadata(id, result, field) {
  const page = pageById(id);
  if (page) page[field] = result[field];
  // 他の端末の本文変更を読み飛ばさない。
  if (state.revisions[id] === result.previous_revision) state.revisions[id] = result.revision;
  renderSidebar();
}

export async function saveTitle() {
  const el = document.querySelector("#pageTitle");
  const id = el?.dataset.pageId;
  const key = "title:" + id;
  if (!id || metadataBusy.has(key)) return;
  const draft = titleDrafts.get(id);
  if (!draft) return;
  if (!draft.title) {
    titleDrafts.delete(id);
    el.textContent = draft.expected;
    return;
  }
  metadataBusy.add(key);
  let success = false;
  try {
    const result = await endpoints.setTitle(id, draft.title, draft.expected);
    recordMetadata(id, result, "title");
    const latest = titleDrafts.get(id);
    if (latest === draft) titleDrafts.delete(id);
    else if (latest) latest.expected = result.title;
    else if (el.dataset.pageId === id && el.textContent.trim() !== result.title) {
      titleDrafts.set(id, {title: el.textContent.trim(), expected: result.title});
    }
    if (el.dataset.pageId === id) {
      el.dataset.expected = result.title;
      if (!titleDrafts.has(id)) el.textContent = result.title;
    }
    success = true;
  } catch (error) {
    hooks.setStatus("タイトル未保存: " + error.message);
  } finally {
    metadataBusy.delete(key);
  }
  if (success && el.dataset.pageId === id && !titleDrafts.has(id)) hooks.setStatus("タイトル保存済み");
  if (success && titleDrafts.has(id) && el.dataset.pageId === id && document.activeElement !== el) await saveTitle();
}

export async function setIcon(icon) {
  const page = pageById(state.currentPageId);
  const key = "icon:" + page?.id;
  if (!page || metadataBusy.has(key)) return;
  metadataBusy.add(key);
  try {
    const result = await endpoints.setIcon(page.id, icon, document.querySelector("#pageIcon").dataset.expected);
    recordMetadata(page.id, result, "icon");
    if (page.id === state.currentPageId) {
      const element = document.querySelector("#pageIcon");
      element.textContent = result.icon;
      element.dataset.expected = result.icon;
    }
  } catch (error) {
    hooks.setStatus("アイコン未保存: " + error.message);
  } finally {
    metadataBusy.delete(key);
  }
  document.querySelector("#emojiPopover")?.classList.add("hidden");
}

export function toggleEmojiPopover() {
  const popover = document.querySelector("#emojiPopover");
  if (!popover) return;
  if (!popover.classList.contains("hidden")) {
    popover.classList.add("hidden");
    return;
  }
  popover.innerHTML = "";
  EMOJIS.forEach((emoji) => {
    const entry = button(emoji, "emoji-entry");
    entry.addEventListener("click", () => setIcon(emoji));
    popover.appendChild(entry);
  });
  popover.classList.remove("hidden");
}

export function toggleMovePanel() {
  const panel = document.querySelector("#movePagePanel");
  const select = document.querySelector("#movePageSelect");
  if (!panel || !select || !state.currentPageId) return;
  if (!panel.classList.contains("hidden")) {
    panel.classList.add("hidden");
    return;
  }
  select.innerHTML = "";
  const excluded = new Set([state.currentPageId, ...descendantIds(state.currentPageId)]);
  state.pages
    .filter((candidate) => !candidate.archived_at && !excluded.has(candidate.id)
      && candidate.id !== "workspace" && !String(candidate.id).startsWith("daily-"))
    .forEach((candidate) => {
      const option = document.createElement("option");
      option.value = candidate.id;
      option.textContent = `${candidate.icon || "📄"} ${candidate.title || "（無題）"}`;
      select.appendChild(option);
    });
  panel.classList.remove("hidden");
}

export async function moveCurrentPage() {
  const select = document.querySelector("#movePageSelect");
  const parentId = select?.value;
  if (!parentId || !state.currentPageId) return;
  try {
    await endpoints.movePage(state.currentPageId, parentId);
    document.querySelector("#movePagePanel")?.classList.add("hidden");
    await hooks.refresh();
    await hooks.openPage(state.currentPageId, { push: false });
  } catch (error) {
    hooks.setStatus(`移動失敗: ${error.message}`);
  }
}

export async function archiveCurrentPage() {
  const page = pageById(state.currentPageId);
  if (!page || page.id === "workspace") return;
  if (!window.confirm(`「${page.title}」をアーカイブしますか？（削除扱い・復元できます）`)) return;
  try {
    await endpoints.archivePage(page.id);
    await hooks.refresh();
    await hooks.openPage(page.parent_id || "workspace", { push: true });
  } catch (error) {
    hooks.setStatus(`アーカイブ失敗: ${error.message}`);
  }
}

export async function restorePage(pageId) {
  try {
    await endpoints.restorePage(pageId);
    await hooks.refresh();
    showArchive();
  } catch (error) {
    hooks.setStatus(`復元失敗: ${error.message}`);
  }
}

// ゴミ箱からの Office 文書復元: 元のページの末尾にブロックが戻る。
export async function restoreOfficeFile(fileId) {
  try {
    await fileEndpoints.trashRestore(fileId);
    hooks.setStatus("復元しました（元のページの末尾にブロックを戻しました）");
    await hooks.refresh();
    renderArchiveList();
  } catch (error) {
    hooks.setStatus(`復元失敗: ${error.message}`);
  }
}

export function showArchive() {
  // B: 切替は switchView に集約（表示部品を戻してから描画）。
  hooks.switchView({ kind: "archive" });
}

export async function syncFavorite(pageId) {
  // v2 API §2.2。失敗してもローカル表示は維持。
  try {
    await v2Endpoints.favorite(pageId, state.favorites.includes(pageId));
  } catch {
    hooks.setStatus("お気に入りの同期に失敗（ローカルには反映済み）");
  }
}

export async function reorderPage(draggedId, targetId) {
  //  POST /api/v2/pages/<id>/sort に {"before_id"} か {"after_id"}。
  const parent = pageById(draggedId)?.parent_id;
  if (!parent || draggedId === targetId) return;
  const siblings = state.pages
    .filter((page) => page.parent_id === parent && !page.archived_at)
    .sort((a, b) => (a.sort_order ?? 0) - (b.sort_order ?? 0));
  const fromIndex = siblings.findIndex((page) => page.id === draggedId);
  const toIndex = siblings.findIndex((page) => page.id === targetId);
  if (fromIndex < 0 || toIndex < 0) return;
  const position = fromIndex < toIndex ? { after_id: targetId } : { before_id: targetId };
  try {
    await v2Endpoints.sortPage(draggedId, position);
    await hooks.refresh();
  } catch (error) {
    hooks.setStatus(`並べ替えの同期に失敗: ${error.message}`);
    await hooks.refresh().catch(() => {});
  }
}

export async function openSystemEntry() {
  // 全体図は独立ツリー（ルート id=system-map・kind=system）。
  let targetId = "system-map";
  if (!pageById(targetId)) {
    try {
      const payload = await v2Endpoints.systemPages();
      const pages = Array.isArray(payload?.pages) ? payload.pages : [];
      if (!pages.length) {
        hooks.setStatus("全体図ページがまだありません");
        return;
      }
      targetId = pages[0].id;
    } catch (error) {
      hooks.setStatus(`全体図の取得に失敗: ${error.message}`);
      return;
    }
  }
  await hooks.openPage(targetId, { push: true });
}

export async function openDaily(date) {
  try {
    const payload = await endpoints.dailyNote(date);
    const page = payload?.page;
    if (!page) return;
    // page は同じ 8 キー（revision 入り）。
    state.blocks[page.id] = clone(Array.isArray(payload?.blocks) ? payload.blocks : []);
    state.baseBlocks[page.id] = clone(Array.isArray(payload?.blocks) ? payload.blocks : []);
    if (typeof page.revision === "number") state.revisions[page.id] = page.revision;
    state.currentDailyDate = date;
    state.currentView = "daily";
    // E2E: 本番挙動に合わせる — デイリーページではパネルを開いたままにする
    // （以前はここで隠しており、←/→・日付入力が連続使用できなかった）。
    await hooks.switchView({ kind: "daily", date, push: true });
  } catch (error) {
    hooks.setStatus(`デイリーノート取得失敗: ${error.message}`);
  }
}

// --- upload / 添付 ---

export async function uploadAttachment(block, file, kind) {
  const pageId = state.currentPageId;
  try {
    const result = kind === "image" ? await endpoints.uploadImage(pageId, file) : await endpoints.uploadPdf(pageId, file);
    block.data = { ...(block.data || {}), attachment_id: result.attachment.id };
    block.text = result.attachment.original_name;
    hooks.persistCurrent();
    hooks.renderEditor?.(); // E2E: 再描画しないとプレビュー（img）が出ない
  } catch (error) {
    hooks.setStatus(`アップロード失敗: ${error.message}`);
  }
}

export async function uploadGalleryFiles(block, files) {
  const pageId = state.currentPageId;
  try {
    for (const file of files) {
      const result = await endpoints.uploadImage(pageId, file);
      block.data = { ...(block.data || {}), images: [...(block.data?.images || []), { attachment_id: result.attachment.id, caption: result.attachment.original_name }] };
    }
    hooks.persistCurrent();
  } catch (error) {
    hooks.setStatus(`アップロード失敗: ${error.message}`);
  }
}

export function insertUploadedLink(block, index, result) {
  // Drive 保存成功後に link_card を挿入（失敗時はページ状態を触らない）。
  const linkBlock = {
    type: "link_card",
    text: result.filename || "",
    data: { url: result.web_view_link || "", kind: "drive_file", drive_key: result.drive_key, drive_name: result.drive_name, file_id: result.file_id },
  };
  state.currentBlocks.splice(index + 1, 0, linkBlock);
  hooks.renderEditor(hooks.editorCtx());
  hooks.persistCurrent();
}