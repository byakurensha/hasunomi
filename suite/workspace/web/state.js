// アプリ全体の状態（単一正本）。DOM 触らず node から import できる。

// localStorage はブラウザでのみ使える（node テストでは使わない）。
const storage = typeof localStorage !== "undefined" ? localStorage : null;

export const state = {
  pages: [],
  blocks: {},        // pageId -> blocks（編集バッファ）
  baseBlocks: {},    // pageId -> サーバ確認済みの本文（マージ基準）
  revisions: {},     // pageId -> 版番号
  currentPageId: null,
  currentView: "page", // page | archive | daily | system | app
  currentBlocks: [],
  // 旧版同様に Workspace の直下の子を既定表示（孫は caret で展開）。
  expandedPages: loadJSON("workspaceExpandedPages", ["workspace", "system-map"]),
  favorites: [],     // pageId 一覧（上部固定）
  unsaved: false,
  saveStatus: "読み込み中",
  currentDailyDate: null,
  searchOpen: false,
  historyOpen: false,
};

function loadJSON(key, fallback) {
  if (!storage) return fallback;
  try {
    const raw = storage.getItem(key);
    return raw ? JSON.parse(raw) : fallback;
  } catch {
    return fallback;
  }
}

export function persistExpanded() {
  if (!storage) return;
  try {
    storage.setItem("workspaceExpandedPages", JSON.stringify(state.expandedPages));
  } catch { /* private mode では保存しない */ }
}

export function isExpanded(pageId) {
  return state.expandedPages.includes(pageId);
}

export function toggleExpanded(pageId) {
  const i = state.expandedPages.indexOf(pageId);
  if (i >= 0) state.expandedPages.splice(i, 1);
  else state.expandedPages.push(pageId);
  persistExpanded();
}

export function pageById(id) {
  return state.pages.find((page) => page.id === id) || null;
}

export function childrenOf(id) {
  return state.pages
    .filter((page) => page.parent_id === id && !page.archived_at)
    .sort((a, b) => (a.sort_order ?? 0) - (b.sort_order ?? 0) || String(a.title).localeCompare(String(b.title), "ja"));
}

export function descendantIds(pageId) {
  const ids = new Set();
  const visit = (id) => {
    childrenOf(id).forEach((child) => {
      ids.add(child.id);
      visit(child.id);
    });
  };
  visit(pageId);
  return ids;
}

export function breadcrumbOf(pageId) {
  const chain = [];
  let current = pageById(pageId);
  let guard = 0;
  while (current && guard < 50) {
    chain.unshift(current);
    current = current.parent_id ? pageById(current.parent_id) : null;
    guard += 1;
  }
  return chain;
}

export function archivedPages() {
  return state.pages
    .filter((page) => page.archived_at)
    .sort((a, b) => String(b.archived_at).localeCompare(String(a.archived_at)));
}

export function isFavorite(pageId) {
  return state.favorites.includes(pageId);
}

export function toggleFavorite(pageId) {
  const i = state.favorites.indexOf(pageId);
  if (i >= 0) state.favorites.splice(i, 1);
  else state.favorites.push(pageId);
}

export function clone(value) {
  return JSON.parse(JSON.stringify(value));
}

export function setUnsaved(unsaved) {
  state.unsaved = unsaved;
}