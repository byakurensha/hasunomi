// サイドバー: ページツリー・お気に入り・デイリーノート・アーカイブ・アプリ入口・全体図入口。
// 展開状態は localStorage（workspaceExpandedPages）。同じ親の中はドラッグで並べ替え。
// 2026-12-16: アーカイブ画面に Office 文書（ゴミ箱）を一覧表示・復元。
import { state, pageById, childrenOf, archivedPages, isFavorite, toggleFavorite, isExpanded, toggleExpanded } from "./state.js";
import { el } from "./blocks/helpers.js";
import { kindIcon } from "./blocks/office_file.js";
import { fileEndpoints } from "./api.js";

let hooks = {};
let dragPageId = null;

export function initSidebar(h = {}) {
  hooks = h;
  renderSidebar();
}

export function renderSidebar() {
  const tree = document.querySelector("#pageTree");
  if (!tree) return;
  tree.innerHTML = "";

  // お気に入り
  if (state.favorites.length) {
    const group = el("div", "sidebar-group");
    group.appendChild(el("div", "sidebar-group-title", "お気に入り"));
    state.favorites.forEach((id) => {
      const page = pageById(id);
      if (!page || page.archived_at) return;
      group.appendChild(pageRow(page, true));
    });
    tree.appendChild(group);
  }

  // 全体図（独立ツリー・ルート id=system-map・別枠表示）
  const systemRoot = pageById("system-map");
  const systemGroup = el("div", "sidebar-group sidebar-system");
  // F: 全体図のルート行に展開 caret を付け、子 8 ページをツリーから開ける。
  const systemRow = el("div", "tree-row");
  const systemCaret = el("button", "tree-caret");
  systemCaret.type = "button";
  systemCaret.textContent = isExpanded(systemRoot?.id || "system-map") ? "▾" : "▸";
  systemCaret.setAttribute("aria-label", systemCaret.textContent === "▾" ? "折りたたむ" : "展開");
  systemCaret.addEventListener("click", (event) => {
    event.stopPropagation();
    toggleExpanded(systemRoot?.id || "system-map");
    renderSidebar();
  });
  if (!(systemRoot && childrenOf(systemRoot.id).length)) systemCaret.classList.add("invisible");
  systemRow.appendChild(systemCaret);
  const systemLabel = el("button", "tree-label");
  systemLabel.type = "button";
  systemLabel.append(el("span", "tree-icon", "📘"), el("span", "tree-title", "全体図"));
  systemLabel.addEventListener("click", () => hooks.onOpenSystem?.());
  systemRow.appendChild(systemLabel);
  systemGroup.appendChild(systemRow);
  if (systemRoot && isExpanded(systemRoot.id)) {
    childrenOf(systemRoot.id).forEach((child) => systemGroup.appendChild(pageRow(child, false, 1)));
  }
  tree.appendChild(systemGroup);

  // ツリー（ルート=workspace）
  const root = pageById("workspace");
  if (root) appendPageRows(tree, root, 0);
  else tree.appendChild(el("div", "sidebar-empty", "ページがありません"));

  // アーカイブ件数バッジ
  const badge = document.querySelector("#archiveCount");
  if (badge) {
    const count = archivedPages().length;
    badge.textContent = String(count);
    badge.classList.toggle("hidden", count === 0);
  }
}

function pageRow(page, isFavoriteRow, depth = 0) {
  const row = el("div", `tree-row depth-${Math.min(depth, 6)}${isFavoriteRow ? " favorite-row" : ""}`);
  row.dataset.pageId = page.id;
  if (!isFavoriteRow) {
    row.draggable = true;
    // E2E: dragstart/dragend は bubbling で祖先行の handler にも届き、
    // 最外周行（workspace 等）の id で dragPageId が上書きされ並べ替えが機能しないだった。
    // 発火元行自身だけを受理する。
    row.addEventListener("dragstart", (event) => {
      if (event.target !== row) return;
      dragPageId = page.id;
      row.classList.add("dragging");
    });
    row.addEventListener("dragend", (event) => {
      if (event.target !== row) return;
      dragPageId = null;
      row.classList.remove("dragging");
    });
    row.addEventListener("dragover", (event) => {
      if (!dragPageId || dragPageId === page.id) return;
      const source = pageById(dragPageId);
      // 同じ親の中のみ（循環・別親への移動は Move ページ経路に任せる）
      if (source?.parent_id === page.parent_id) {
        event.preventDefault();
        row.classList.add("drop-target");
      }
    });
    row.addEventListener("dragleave", () => row.classList.remove("drop-target"));
    row.addEventListener("drop", (event) => {
      event.preventDefault();
      row.classList.remove("drop-target");
      if (!dragPageId || dragPageId === page.id) return;
      const source = pageById(dragPageId);
      if (source?.parent_id !== page.parent_id) return;
      hooks.onReorderPage?.(dragPageId, page.id);
    });
  }

  const caret = el("button", "tree-caret");
  caret.type = "button";
  caret.textContent = isExpanded(page.id) ? "▾" : "▸";
  caret.setAttribute("aria-label", isExpanded(page.id) ? "折りたたむ" : "展開");
  const children = childrenOf(page.id);
  caret.addEventListener("click", (event) => {
    event.stopPropagation();
    if (!children.length) return;
    toggleExpanded(page.id);
    renderSidebar();
  });
  if (!children.length) caret.classList.add("invisible");
  row.appendChild(caret);

  const label = el("button", "tree-label");
  label.type = "button";
  const icon = el("span", "tree-icon", page.icon || "📄");
  const title = el("span", "tree-title", page.title || "（無題）");
  label.append(icon, title);
  label.addEventListener("click", () => hooks.onOpenPage?.(page.id));
  row.appendChild(label);

  const star = el("button", "tree-star");
  star.type = "button";
  star.textContent = isFavorite(page.id) ? "★" : "☆";
  star.setAttribute("aria-label", isFavorite(page.id) ? "お気に入り解除" : "お気に入り登録");
  star.addEventListener("click", (event) => {
    event.stopPropagation();
    toggleFavorite(page.id);
    hooks.onToggleFavorite?.(page.id);
    renderSidebar();
  });
  row.appendChild(star);

  return row;
}

// 以前は子行を親行要素内にネストしており、.tree-row が display:flex
// のため横並びになりツリーが壊れ＋横スクロールバーが出ていた。同階層の兄弟としてフラットに並べる。
function appendPageRows(container, page, depth) {
  container.appendChild(pageRow(page, false, depth));
  if (isExpanded(page.id)) {
    childrenOf(page.id).forEach((child) => appendPageRows(container, child, depth + 1));
  }
}

// 選択ページの祖先を自動展開。
export function expandAncestors(pageId) {
  let current = pageById(pageId);
  let guard = 0;
  while (current?.parent_id && guard < 50) {
    if (!isExpanded(current.parent_id)) toggleExpanded(current.parent_id);
    current = pageById(current.parent_id);
    guard += 1;
  }
}

export function renderArchiveList() {
  const list = document.querySelector("#archiveList");
  if (!list) return;
  list.innerHTML = "";
  const pages = archivedPages();
  if (!pages.length) {
    list.appendChild(el("div", "small-muted", "アーカイブはありません"));
  } else {
    pages.forEach((page) => {
      const row = el("div", "archive-row");
      row.appendChild(el("span", "archive-icon", page.icon || "📄"));
      row.appendChild(el("strong", "archive-title", page.title || "（無題）"));
      const restore = el("button", "soft-button", "復元");
      restore.type = "button";
      restore.addEventListener("click", () => hooks.onRestorePage?.(page.id));
      row.appendChild(restore);
      list.appendChild(row);
    });
  }
  // Office 文書（ゴミ箱）は非同期で追記（取得失敗してもページ一覧は崩さない）
  refreshArchiveOfficeList();
}

// ゴミ箱（Office 文書）の取得と描画。
export async function refreshArchiveOfficeList() {
  const host = document.querySelector("#archiveOfficeList");
  if (!host) return;
  try {
    const payload = await fileEndpoints.archivedList();
    renderOfficeArchiveRows(host, Array.isArray(payload?.files) ? payload.files : []);
  } catch {
    host.innerHTML = "";
    host.appendChild(el("div", "small-muted", "ゴミ箱の取得に失敗しました"));
  }
}

export function renderOfficeArchiveRows(host, files) {
  host.innerHTML = "";
  if (!files.length) {
    host.appendChild(el("div", "small-muted", "ゴミ箱は空です"));
    return;
  }
  files.forEach((file) => {
    const row = el("div", "archive-row archive-office-row");
    row.appendChild(el("span", "archive-icon", kindIcon(file.kind)));
    row.appendChild(el("strong", "archive-title", file.name || "（無題）"));
    row.appendChild(el("span", "archive-meta small-muted",
      `${file.kind || "?"}・元のページ: ${file.page_title || "—"}`));
    row.appendChild(el("span", "archive-meta small-muted",
      `アーカイブ ${String(file.archived_at || "").slice(0, 16).replace("T", " ")}`));
    const restore = el("button", "soft-button", "復元");
    restore.type = "button";
    restore.addEventListener("click", () => hooks.onRestoreOfficeFile?.(file.id));
    row.appendChild(restore);
    host.appendChild(row);
  });
}

// サイドバー開閉（スマホ幅〜768px）。
export function initSidebarToggle() {
  const shell = document.querySelector(".app-shell");
  const open = document.querySelector("#openSidebarButton");
  const close = document.querySelector("#closeSidebarButton");
  const narrow = window.matchMedia("(max-width: 768px)");
  function apply() {
    shell?.classList.toggle("sidebar-collapsed", narrow.matches);
  }
  open?.addEventListener("click", () => shell?.classList.remove("sidebar-collapsed"));
  close?.addEventListener("click", () => shell?.classList.add("sidebar-collapsed"));
  narrow.addEventListener?.("change", apply);
  apply();
}