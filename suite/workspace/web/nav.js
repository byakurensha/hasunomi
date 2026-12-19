// B: ページ切替の集約。すべての経路が switchView を通って
// 表示部品を既定状態（隠す）に戻してから描画する（アーカイブ一覧残存等の構造的対策）。
export const DISPLAY_PARTS = [
  "archivePanel", "historyPanel", "systemNotes", "dailyPanel",
  "movePagePanel", "searchPanel", "slashMenu", "emojiPopover",
  "appView", // 子アプリビュー。隠すだけ＝iframe は破棄しない（keep-alive）
  "officeView", // Office 編集ビュー。同じく隠すだけ（keep-alive）
];
// 動的に生成される部品（競合パネル等）。document に在れば同様に隠す。
export const DYNAMIC_PARTS = ["mergePanel"];

export function resetDisplayParts(doc = globalThis.document) {
  for (const id of [...DISPLAY_PARTS, ...DYNAMIC_PARTS]) {
    const node = typeof doc.getElementById === "function" ? doc.getElementById(id) : null;
    if (node) node.classList.add("hidden");
  }
}

// 経路名 → 表示ターゲット。ツリー・パンくず・検索・デイリー・アーカイブ・全体図・戻る/進む。
export const ROUTES = ["tree", "breadcrumb", "search", "daily", "archive", "system", "app", "office", "popstate", "load"];

export function targetForRoute(route, payload = {}) {
  switch (route) {
    case "tree":
    case "breadcrumb":
    case "search":
    case "load":
      return { kind: "page", id: payload.pageId || "workspace", push: payload.push !== false };
    case "daily":
      return { kind: "daily", date: payload.date, push: payload.push !== false };
    case "archive":
      return { kind: "archive", push: false };
    case "system":
      return { kind: "system", id: payload.pageId || "system-map", push: false };
    case "app":
      return { kind: "app", id: payload.appId || payload.pageId, push: payload.push !== false };
    case "office":
      return { kind: "office", id: payload.fileId, push: payload.push !== false };
    case "popstate": {
      const data = payload || {};
      if (data.mode === "app" && data.appId) return { kind: "app", id: data.appId, push: false };
      if (data.mode === "office" && data.fileId) return { kind: "office", id: data.fileId, push: false };
      if (data.mode === "archive") return { kind: "archive", push: false };
      if (data.mode === "system" && data.pageId) return { kind: "system", id: data.pageId, push: false };
      if (data.mode === "page" && data.pageId) return { kind: "page", id: data.pageId, push: false };
      return { kind: "page", id: "workspace", push: false };
    }
    default:
      return { kind: "page", id: "workspace", push: false };
  }
}

// 唯一の切替入口: 表示部品を戻してから描画する。
export function switchView(target, ctx) {
  resetDisplayParts(ctx.doc);
  return ctx.render(target);
}
