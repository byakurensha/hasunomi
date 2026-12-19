// 全文検索（Ctrl+K）。ページ名・本文を検索し、結果から該当ページへ移動する。
import { el } from "./blocks/helpers.js";
import { v2Endpoints } from "./api.js";
import { state } from "./state.js";

let handlers, selected = 0;
const expanded = new Set();
let panelEl = null;
let inputEl = null;

export function initSearch(hooks = {}) {
  handlers = hooks;
  panelEl = document.querySelector("#searchPanel");
  inputEl = document.querySelector("#searchInput");
  document.querySelector("#searchCloseButton")?.addEventListener("click", closeSearch);
  document.querySelector("#searchButton")?.addEventListener("click", openSearch);
  const schedule = debounce(() => runSearch(hooks), 200);
  inputEl?.addEventListener("input", () => {
    selected = 0;
    expanded.clear();
    document.querySelector("#searchResults").replaceChildren();
    schedule();
  });
  panelEl.addEventListener("keydown", event => {
    if (event.isComposing || event.keyCode === 229) return;
    if (event.key === "Escape") closeSearch();
    if (event.target !== inputEl) return;
    if (event.key === "Enter") {
      event.preventDefault();
      options()[selected]?.click();
    }
    if (["ArrowDown","ArrowUp"].includes(event.key)) {
      event.preventDefault();
      select(selected + (event.key === "ArrowDown" ? 1 : -1));
    }
  });
  document.addEventListener("pointerdown", e => {
    if (state.searchOpen && !panelEl.contains(e.target)) closeSearch();
  });
  window.addEventListener("keydown", (event) => {
    if ((event.ctrlKey || event.metaKey) && String(event.key).toLowerCase() === "k") {
      event.preventDefault();
      openSearch();
    }
  });
  // 「開かない回がある」の原因調査・対策。
  // 親ドキュメントの window ハンドラは上記で確実。フォーカスが子アプリ・Office の iframe に
  // あるときは親の window へイベントが届かないため、同一オリジンの iframe には
  // Ctrl+K を親の openSearch へ中継する（クロスオリジンなら中継できず、従来動作のまま）。
  const wireFrame = (frame) => {
    if (frame.__wsSearchWired) return;
    frame.__wsSearchWired = true;
    frame.addEventListener("load", () => {
      try {
        const doc = frame.contentDocument;
        if (!doc || doc.__wsSearchWired) return;
        doc.__wsSearchWired = true;
        doc.addEventListener("keydown", (event) => {
          if ((event.ctrlKey || event.metaKey) && String(event.key).toLowerCase() === "k") {
            event.preventDefault();
            openSearch();
          }
        });
      } catch { /* クロスオリジン iframe は中継できない（黙認） */ }
    });
  };
  const scanFrames = () => document.querySelectorAll("iframe").forEach(wireFrame);
  scanFrames();
  new MutationObserver(scanFrames).observe(document.body, { childList: true, subtree: true });
}

export function openSearch() {
  state.searchOpen = true;
  panelEl?.classList.remove("hidden");
  inputEl?.focus();
  inputEl?.select();
  runSearch(handlers);
}

export function closeSearch() {
  state.searchOpen = false;
  panelEl?.classList.add("hidden");
  const results = document.querySelector("#searchResults");
  if (results) results.innerHTML = "";
}

async function runSearch(hooks) {
  const query = inputEl?.value.trim();
  const results = document.querySelector("#searchResults");
  if (!results) return;
  results.innerHTML = "";
  if (!state.searchOpen) return;
  if (!query) {
    const recent = hooks.recent();
    results.append(el("div","find-label",recent.length ? "最近開いたページ" : "ページ名や本文を2文字以上で検索"));
    recent.forEach(p => addRow(results,p,null,hooks,""));
    select(0);
    return;
  }
  if (Array.from(query).length < 2) {
    results.append(el("div","small-muted","2文字以上で検索できます"));
    return;
  }
  try {
    const payload = await v2Endpoints.search(query);
    if (inputEl.value.trim() !== query || !state.searchOpen) return;
    results.replaceChildren();
    const pages = payload?.results || [];
    if (!pages.length) results.append(el("div","small-muted","該当なし"));
    pages.forEach(page => {
      const rows = (page.matches || []).map(m => {
        const local = state.baseBlocks[page.page_id]?.find(b => b.id === m.block_id);
        return {...m, text:local?.text || m.text || ""};
      });
      const hits = rows.filter(m => m.text.toLowerCase().includes(query.toLowerCase()));
      const items = hits.length ? hits : page.title?.toLowerCase().includes(query.toLowerCase()) ? [null] : rows.length ? rows : [null];
      if (items[0]) results.append(el("div","find-label",(page.icon || "📄")+" "+page.title));
      items.slice(0,expanded.has(page.page_id) ? items.length : 3).forEach(m => addRow(results,page,m,hooks,query));
      if (items.length > 3 && !expanded.has(page.page_id)) {
        const more = el("button","search-result more","ほかの一致を表示（"+(items.length-3)+"）");
        more.onclick = () => {
          expanded.add(page.page_id);
          const extra = document.createDocumentFragment();
          items.slice(3).forEach(m => addRow(extra,page,m,hooks,query));
          more.replaceWith(extra);
          inputEl.focus();
          select(selected);
        };
        results.append(more);
      }
    });
    select(selected);
  } catch (error) {
    results.appendChild(el("div", "small-muted", `検索に失敗: ${error.message}`));
  }
}

function debounce(fn, ms) {
  let timer = null;
  return () => {
    clearTimeout(timer);
    timer = setTimeout(fn, ms);
  };
}

function options() { return panelEl.querySelectorAll(".search-result"); }
function select(i) {
  const rows = options();
  selected = Math.max(0,Math.min(i,rows.length-1));
  rows.forEach((item,j) => item.classList.toggle("chosen",j === selected));
  rows[selected]?.scrollIntoView({block:"nearest"});
}
function addRow(parent,page,m,hooks,query) {
  const row = el("button","search-result");
  row.type = "button";
  const text = m?.text || "";
  const at = text.toLowerCase().indexOf(query.toLowerCase());
  if (!m) row.textContent = (page.icon || "📄")+" "+page.title;
  else if (at < 0) row.textContent = text.slice(0,90) || page.title;
  else {
    const start = Math.max(0,at-24), end = at+query.length;
    row.append((start ? "…" : "")+text.slice(start,at), el("mark","",text.slice(at,end)),text.slice(end,end+50)+(text.length>end+50?"…":""));
  }
  row.onclick = () => {
    selected = Array.from(options()).indexOf(row);
    closeSearch();
    if (page.page_id) hooks.onOpenPage(page.page_id,m?.block_id);
    else hooks.resume(page.id);
  };
  parent.append(row);
}
