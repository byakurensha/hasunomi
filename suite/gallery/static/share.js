// 公開共有ページ（トークンURL）用スクリプト（MIT）。/share/<token>/data を読む。
const token = document.body.dataset.shareToken;
let photos = [];

const els = {
  title: document.getElementById("galleryTitle"),
  meta: document.getElementById("meta"),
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
};

const escapeHtml = (value) => String(value || "").replace(/[&<>"']/g, (ch) => ({
  "&": "&amp;",
  "<": "&lt;",
  ">": "&gt;",
  '"': "&quot;",
  "'": "&#39;",
}[ch]));

function setSelectOptions(select, values, label) {
  select.replaceChildren(new Option(label, ""));
  values.filter(Boolean).sort().forEach((value) => select.append(new Option(value, value)));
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

function render() {
  const visible = photos.filter(matches);
  els.summary.textContent = `${visible.length} / ${photos.length} 枚を表示`;
  els.grid.replaceChildren(...visible.map(card));
}

async function load() {
  const res = await fetch(`/share/${token}/data`, { cache: "no-store" });
  const data = await res.json();
  if (!res.ok || !data.ok) throw new Error(data.error || "共有リンクを開けません");
  photos = data.photos || [];
  els.title.textContent = data.gallery.title || "Photo Gallery";
  els.meta.textContent = `photos: ${photos.length}${data.share.expires_at ? ` / until ${data.share.expires_at}` : ""}`;
  setSelectOptions(els.category, [...new Set(photos.map((row) => row.category))], "カテゴリすべて");
  setSelectOptions(els.use, [...new Set(photos.map((row) => row.recommended_use))], "用途すべて");
  render();
}

document.getElementById("closeViewer").addEventListener("click", () => els.viewer.close());
[els.q, els.category, els.use, els.priority, els.select].forEach((element) => element.addEventListener("input", render));
load().catch((err) => {
  els.meta.textContent = err.message;
});