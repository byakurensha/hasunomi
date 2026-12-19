// 汎用 写真ギャラリー 管理画面（MIT）。API は同一オリジンの /api/* を使う。
const state = {
  galleries: [],
  selectedGalleryId: "",
  photos: [],
};

const els = {
  meta: document.getElementById("meta"),
  tabs: document.getElementById("tabs"),
  summary: document.getElementById("summary"),
  grid: document.getElementById("grid"),
  q: document.getElementById("q"),
  category: document.getElementById("category"),
  use: document.getElementById("use"),
  priority: document.getElementById("priority"),
  select: document.getElementById("select"),
  viewer: document.getElementById("viewer"),
  viewerTitle: document.getElementById("viewerTitle"),
  viewerImage: document.getElementById("viewerImage"),
  toast: document.getElementById("toast"),
  importDialog: document.getElementById("importDialog"),
  shareDialog: document.getElementById("shareDialog"),
};

const escapeHtml = (value) => String(value || "").replace(/[&<>"']/g, (ch) => ({
  "&": "&amp;",
  "<": "&lt;",
  ">": "&gt;",
  '"': "&quot;",
  "'": "&#39;",
}[ch]));

function toast(message) {
  els.toast.textContent = message;
  els.toast.hidden = false;
  window.clearTimeout(toast.timer);
  toast.timer = window.setTimeout(() => { els.toast.hidden = true; }, 3500);
}

async function api(path, options = {}) {
  const res = await fetch(`/api/${path}`, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  const data = await res.json();
  if (!res.ok || !data.ok) throw new Error(data.error || `HTTP ${res.status}`);
  return data;
}

function selectedGallery() {
  return state.galleries.find((item) => item.id === state.selectedGalleryId) || null;
}

function setSelectOptions(select, values, label) {
  const current = select.value;
  select.replaceChildren(new Option(label, ""));
  values.filter(Boolean).sort().forEach((value) => select.append(new Option(value, value)));
  select.value = values.includes(current) ? current : "";
}

function refreshFilters() {
  setSelectOptions(els.category, [...new Set(state.photos.map((row) => row.category))], "カテゴリすべて");
  setSelectOptions(els.use, [...new Set(state.photos.map((row) => row.recommended_use))], "用途すべて");
}

function matches(row) {
  const q = els.q.value.trim().toLowerCase();
  const haystack = [row.filename, row.relative_path, row.category, row.recommended_use, row.visual_note, row.cautions].join("\n").toLowerCase();
  if (q && !haystack.includes(q)) return false;
  if (els.category.value && row.category !== els.category.value) return false;
  if (els.use.value && row.recommended_use !== els.use.value) return false;
  if (els.priority.value && row.priority !== els.priority.value) return false;
  if (els.select.value && row.in_select !== els.select.value) return false;
  return true;
}

function card(row) {
  const article = document.createElement("article");
  article.className = "card";
  const tags = [
    row.category,
    row.recommended_use,
    row.priority ? `優先度 ${row.priority}` : "",
    row.in_select === "yes" ? "選定" : "",
  ].filter(Boolean);
  article.innerHTML = `
    <img class="thumb" loading="lazy" src="${row.thumb_src}" alt="${escapeHtml(row.filename)}">
    <div class="body">
      <div class="filename">${escapeHtml(row.filename)}</div>
      <div class="tags">${tags.map((tag) => `<span class="tag ${tag === "選定" ? "select" : ""}">${escapeHtml(tag)}</span>`).join("")}</div>
      <dl>
        ${row.visual_note ? `<dt>メモ</dt><dd>${escapeHtml(row.visual_note)}</dd>` : ""}
        ${row.cautions ? `<dt>注意</dt><dd>${escapeHtml(row.cautions)}</dd>` : ""}
      </dl>
    </div>`;
  article.querySelector(".thumb").addEventListener("click", () => {
    els.viewerTitle.textContent = row.filename;
    els.viewerImage.src = row.image_src || row.thumb_src;
    els.viewerImage.alt = row.filename;
    els.viewer.showModal();
  });
  return article;
}

function renderTabs() {
  els.tabs.replaceChildren(...state.galleries.map((gallery) => {
    const button = document.createElement("button");
    button.className = `tab ${gallery.id === state.selectedGalleryId ? "active" : ""}`;
    button.textContent = `${gallery.title} (${gallery.photo_count || 0})`;
    button.addEventListener("click", () => load(gallery.id).catch(err => toast(err.message)));
    return button;
  }));
}

function render() {
  const visible = state.photos.filter(matches);
  const gallery = selectedGallery();
  els.meta.textContent = gallery ? `${gallery.title} / photos: ${state.photos.length}` : "ギャラリーがありません";
  els.summary.textContent = `${visible.length} / ${state.photos.length} 枚を表示`;
  els.grid.replaceChildren(...visible.map(card));
  renderTabs();
}

let loadSeq = 0;
let shareTarget = null;
let savingShare = false;
async function load(galleryId = "") {
  const seq = ++loadSeq;
  document.getElementById("openShare").disabled = true;
  if (els.shareDialog.open) els.shareDialog.close();
  shareTarget = null;
  const query = galleryId ? `?gallery=${encodeURIComponent(galleryId)}` : "";
  const data = await api(`state${query}`);
  if (seq !== loadSeq) return;
  document.getElementById("openShare").disabled = false;
  state.galleries = data.galleries || [];
  state.selectedGalleryId = data.selected_gallery_id || "";
  state.photos = data.photos || [];
  refreshFilters();
  render();
}

function toLocalDatetime(value) {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  const local = new Date(date.getTime() - date.getTimezoneOffset() * 60000);
  return local.toISOString().slice(0, 16);
}

function fromLocalDatetime(value) {
  if (!value) return "";
  return new Date(value).toISOString();
}

function openShare() {
  const gallery = selectedGallery();
  if (!gallery) return toast("ギャラリーがありません");
  if (!gallery.share_version || savingShare) return toast("共有設定を読み込み直してください");
  shareTarget = {id: gallery.id, version: gallery.share_version};
  document.getElementById("shareHeading").textContent = "共有設定 — " + gallery.title;
  document.getElementById("shareMessage").textContent = "";
  document.getElementById("saveShare").disabled = false;
  document.getElementById("shareEnabled").checked = Boolean(gallery.share_enabled);
  document.getElementById("shareExpires").value = toLocalDatetime(gallery.expires_at);
  document.getElementById("shareNote").value = gallery.share_note || "";
  document.getElementById("shareRegenerate").checked = false;
  document.getElementById("shareUrl").textContent = gallery.token ? `${window.location.origin}/share/${gallery.token}/` : "";
  els.shareDialog.showModal();
}

async function renameGallery() {
  const gallery = selectedGallery();
  if (!gallery) return toast("ギャラリーがありません");
  const title = window.prompt("新しいギャラリー名", gallery.title);
  if (title === null) return;
  const trimmed = title.trim();
  if (!trimmed) return toast("名前を入力してください");
  const data = await api("gallery-update", {
    method: "POST",
    body: JSON.stringify({
      gallery_id: gallery.id,
      title: trimmed,
    }),
  });
  state.galleries = data.galleries || state.galleries;
  state.photos = data.photos || state.photos;
  render();
  toast("ギャラリー名を変更しました");
}

async function saveShare() {
  const target = shareTarget;
  const message = document.getElementById("shareMessage");
  const button = document.getElementById("saveShare");
  if (savingShare || !target || target.id !== state.selectedGalleryId) return;
  savingShare = true;
  button.disabled = true;
  message.textContent = "保存中…";
  try {
    const data = await api("share-update", {
      method: "POST",
      body: JSON.stringify({
        gallery_id: target.id,
        share_version: target.version,
        enabled: document.getElementById("shareEnabled").checked,
        expires_at: fromLocalDatetime(document.getElementById("shareExpires").value),
        note: document.getElementById("shareNote").value,
        regenerate: document.getElementById("shareRegenerate").checked,
      }),
    });
    if (target !== shareTarget || target.id !== state.selectedGalleryId) return;
    state.galleries = data.galleries;
    target.version = selectedGallery().share_version;
    document.getElementById("shareRegenerate").checked = false;
    document.getElementById("shareUrl").textContent = data.share_url || "";
    document.getElementById("shareExpires").value = toLocalDatetime(selectedGallery().expires_at);
    message.textContent = "共有設定を保存しました";
    render();
  } catch (err) {
    if (target === shareTarget) {
      shareTarget = null;
      message.textContent = "保存を確認できません。閉じて画面を再読み込みしてください。" + err.message;
    }
  } finally {
    savingShare = false;
    button.disabled = !shareTarget;
  }
}

async function importHtml() {
  const title = document.getElementById("importTitle").value;
  const sourcePath = document.getElementById("importHtmlPath").value.trim();
  if (!sourcePath) return toast("ギャラリーHTMLのパスを入力してください");
  const data = await api("import-html", {
    method: "POST",
    body: JSON.stringify({ title, source_path: sourcePath, source_label: sourcePath }),
  });
  toast(`${data.photo_count}枚を取り込みました`);
  await load(data.gallery_id);
}

async function importFolder() {
  const folder = document.getElementById("importFolderName").value.trim();
  const data = await api("import-folder", {
    method: "POST",
    body: JSON.stringify(folder ? { inbox_folder: folder } : {}),
  });
  const galleryCount = data.gallery_count || 1;
  toast(`${galleryCount}件のギャラリー、${data.photo_count}枚を取り込みました`);
  await load(data.gallery_id);
}

document.getElementById("refresh").addEventListener("click", () => load(state.selectedGalleryId).catch((err) => toast(err.message)));
document.getElementById("renameGallery").addEventListener("click", () => renameGallery().catch((err) => toast(err.message)));
document.getElementById("openImport").addEventListener("click", () => els.importDialog.showModal());
document.getElementById("openShare").addEventListener("click", openShare);
document.getElementById("importHtml").addEventListener("click", () => importHtml().catch((err) => toast(err.message)));
document.getElementById("importFolder").addEventListener("click", () => importFolder().catch((err) => toast(err.message)));
document.getElementById("saveShare").addEventListener("click", () => saveShare().catch((err) => toast(err.message)));
document.getElementById("closeViewer").addEventListener("click", () => els.viewer.close());
[els.q, els.category, els.use, els.priority, els.select].forEach((element) => element.addEventListener("input", render));

load().catch((err) => toast(err.message));