// 起動と画面制御（app.js）。bootstrap・ページ開閉・保存キュー・競合解決・popstate。
// ページ操作は page-actions.js、マージは merge.js / conflict.js（分割）。
import { state, pageById, clone, breadcrumbOf } from "./state.js";
import { endpoints, uploadEndpoints } from "./api.js";
import { createSaveQueue } from "./save-queue.js";
import { renderEditor, setPersist, attachEditorKeys, resetHistory, appendOutline } from "./editor.js";
import { initSidebar, renderSidebar, expandAncestors, initSidebarToggle } from "./sidebar.js";
import { initSearch, openSearch } from "./search.js";
import { initHistory } from "./history.js";
import { initDaily, today } from "./daily.js";
import { initSystemmap, openSystemPage, closeSystemView } from "./systemmap.js";
import { switchView, targetForRoute } from "./nav.js";
import { isKnownApp, parseAppHash, createAppController } from "./app-view.js";
import { createOfficeController, parseOfficeHash } from "./office-view.js"; //
import { renderArchiveList } from "./sidebar.js";
import { initAi, openDraftDialog } from "./ai.js";
import { el } from "./blocks/helpers.js";
import { createBlock } from "./blocks/index.js";
import { createConflictResolver } from "./conflict.js";
import * as pageActions from "./page-actions.js";

const systemPageIds = new Set();
const unsavedPages = new Set(); // 未送信編集のあるページ（refresh で本文を上書きしない）
let saveQueue = null;
let conflictResolver = null;

// 共有ドライブ一覧: upload アプリの drives API を boot で読み、
// editorCtx へ渡す。「Drive に保管」ブロックの保管先 select が埋まる。読込失敗は
// drivesError に入れ、ステータスへ分かる日本語を出す（select の既定文言は blocks 側）。
let drivesCache = [];
let drivesError = "";
let drivesLoading = false;
async function loadDrives() {
  if (drivesLoading) return;
  drivesLoading = true;
  try {
    const payload = await uploadEndpoints.drives();
    const list = Array.isArray(payload?.drives) ? payload.drives : [];
    if (!list.length && payload?.error) throw new Error(payload.error);
    drivesCache = list;
    drivesError = "";
  } catch (error) {
    drivesError = String(error?.message || error);
    if (HAS_DOM) {
      setStatus(`保管先一覧を読み込めませんでした（Upload アプリ）: ${drivesError}。Upload アプリを確認してページを再読み込みしてください。`);
    }
  } finally {
    drivesLoading = false;
  }
}

// 保存の送信中件数（beforeunload の判定用。）:
// pendingCount() はデバウンス待ちのみで、送信中は 0 になる隙があった。
let inflightSaves = 0;
function hasPendingEdits() {
  return pageActions.hasMetadataEdits() || unsavedPages.size > 0 || (saveQueue ? saveQueue.pendingCount() : 0) > 0 || inflightSaves > 0;
}

// ページのディープリンク: "#/<page-id>" → デコード済み id。
// #/app/…・#/office/… は此处に命中しない（2 段目のパスを持つため）。node テスト用に export。
export function parsePageHash(hash) {
  const match = /^#\/([^/]+)$/.exec(String(hash ?? ""));
  if (!match) return null;
  try {
    return decodeURIComponent(match[1]);
  } catch {
    return match[1];
  }
}

// 子アプリビュー（: gallery/upload/crm）。iframe は keep-alive（views 切替で
// 破棄しない）。上限超過・↻ 再読込で破棄するときは未保存警告の確認ダイアログを出す。
// 版表示と版不一致警告。
// 版の単一正本はここ（APP_VERSION）。index.html の ?v= リテラルは配备時にこの値へ揃える
// （tests/web/app-view.test.js の「版の一致性」テストが drift を検査する）。
// このモジュールの import.meta.url の ?v= と違えば、読み込んだモジュールの版が混在している
// 疑い → コンソール警告＋版表示を赤くする。
export const APP_VERSION = "20261218-8";

// node テスト（tests/web）から import できるように DOM 無い環境では描画をスキップする。
const HAS_DOM = typeof document !== "undefined";

(function renderVersionBadge() {
  if (!HAS_DOM) return;
  const el = document.getElementById("wsVersion");
  if (!el) return;
  let own = null;
  try {
    own = new URL(import.meta.url).searchParams.get("v");
  } catch {
    own = null;
  }
  const mismatch = !own || own !== APP_VERSION;
  if (window.LT && typeof window.LT.showVersion === "function") {
    window.LT.showVersion(el, APP_VERSION, { mismatch });
  } else {
    // 共有 ui.js が読めていないときでも動くフォールバック（方針）
    el.textContent = `版 ${APP_VERSION}`;
    el.style.cssText =
      "font-size:11px;line-height:1.4;margin-top:8px;padding:0 4px;user-select:text;" +
      (mismatch ? "color:#c5221f;font-weight:600;" : "color:#9aa0a6;");
  }
  if (mismatch) {
    console.warn(
      `[workspace] 版不一致: モジュール ?v=${own ?? "(無)"} ≠ index の版 ${APP_VERSION}（モジュールの混在の疑い）`,
    );
  }
})();

// 子アプリ iframe の cache-busting 値。
// 「index.html が読み込んだ版 ?v=」＋「このページの読み込み時刻」。Date.now() の生成時依存は
// 使わない: performance.timeOrigin はページ読み込み時刻（同一読み込み内では固定・セッション
// 起動ごとに変わる）。版が無ければページ読み込み時刻のみにフォールバック。
// keep-alive（同じ iframe の再利用・src 再設定なし）は従来どおり維持する。
const PAGE_LOAD_MS = Math.round(performance.timeOrigin);
const FRAME_WV = APP_VERSION ? `${APP_VERSION}-${PAGE_LOAD_MS}` : String(PAGE_LOAD_MS);

const appController = createAppController({
  doc: HAS_DOM ? document : null,
  history: HAS_DOM ? window.history : null,
  openTab: (url) => window.open(url, "_blank", "noopener,noreferrer"),
  confirm: (message) => window.confirm(message),
  wv: FRAME_WV,
  wvForReload: () => String(Date.now()), // ↻ 再読込: ?wv= を新しい値に変えてキャッシュを確実回避
  // 2026-12-16: 「← 戻る」は直前に見ていた Workspace のページへ戻す。
  onBack: () => openPage(state.currentPageId || "workspace", { push: true }),
});

// Office 編集ビュー。子アプリビューと同じ中央 iframe 方式。
// 閉じる: 元のページ（currentPageId・無ければルート）へ戻る。keep-alive（隠すだけ）。
const officeController = createOfficeController({
  doc: HAS_DOM ? document : null,
  history: HAS_DOM ? window.history : null,
  onClose: () => openPage(state.currentPageId || "workspace", { push: true }),
  api: {
    editStart: async (fileId) => {
      const { fileEndpoints } = await import("./api.js");
      return fileEndpoints.editStart(fileId);
    },
    getMeta: async (fileId) => {
      const { fileEndpoints } = await import("./api.js");
      return fileEndpoints.get(fileId);
    },
  },
});

async function boot() {
  saveQueue = createSaveQueue({
    revisionFor: (id, base) => state.revisions[id] ?? base,
    send: (pageId, blocks, baseRevision) => {
      inflightSaves += 1;
      return endpoints.saveBlocks(pageId, blocks, baseRevision).then(payload => {
        if (!Number.isInteger(payload?.revision) || !Array.isArray(payload.blocks)) throw new Error("保存応答が不正です");
        return payload;
      }).finally(() => {
        inflightSaves -= 1;
      });
    },
    onStatus: setStatus,
    onSaved: (pageId, payload, submitted) => {
      if (typeof payload?.revision === "number") state.revisions[pageId] = payload.revision;
      if (Array.isArray(payload?.blocks)) state.baseBlocks[pageId] = clone(payload.blocks);
      if (state.blocks[pageId] !== submitted) return;
      unsavedPages.delete(pageId);
      if (pageId === state.currentPageId) {
        state.unsaved = false;
        setStatus("保存済み");
      }
    },
    // 409: 現行と同じ 3-way マージ（自動統合できる時は統合して保存、
    // 重なり競合の時は panel で選ばせる）。マージ不能な場合だけ「競合を解決」に落とす。
    onConflict: (pageId) => {
      if (pageId === state.currentPageId) state.unsaved = true;
      resolveConflictFlow(pageId);
    },
  });
  setPersist(persistCurrent);
  conflictResolver = createConflictResolver({
    getServerBlocks: (pageId) => endpoints.pageBlocks(pageId),
    saveBlocks: (pageId, blocks, baseRevision) => {
      saveQueue.cancel(pageId);
      return saveQueue.run(pageId, blocks, baseRevision, true);
    },
    renderPanel: renderMergePanel,
    notify: (text) => setStatus(text),
  });

  pageActions.initPageActions({
    openPage, refresh, loadPage, setStatus, openSystemPage,
    switchView: (target) => switchView(target, viewCtx),
    editorCtx: () => editorCtx(), persistCurrent,
    renderEditor: (ctx) => renderEditor(ctx),
  });

  initSidebar({
    onOpenPage: (pageId) => openPage(pageId, { push: true }),
    onOpenSystem: () => pageActions.openSystemEntry(),
    onRestorePage: pageActions.restorePage,
    onRestoreOfficeFile: pageActions.restoreOfficeFile,
    onToggleFavorite: pageActions.syncFavorite,
    onReorderPage: pageActions.reorderPage,
  });
  initSidebarToggle();
  initSearch({ onOpenPage: jumpTo, recent, resume });
  initDesk();
  initHistory({ hasPendingEdits, onReloadPage: () => loadPage(state.currentPageId) });
  initDaily({ onOpenDaily: pageActions.openDaily });
  initSystemmap();
  initAi();

  document.querySelector("#newPageButton")?.addEventListener("click", pageActions.createPage);
  document.querySelector("#movePageButton")?.addEventListener("click", pageActions.toggleMovePanel);
  document.querySelector("#deletePageButton")?.addEventListener("click", pageActions.archiveCurrentPage);
  document.querySelector("#archiveButton")?.addEventListener("click", () => switchView({ kind: "archive" }, viewCtx));
  document.querySelector("#confirmMovePageButton")?.addEventListener("click", pageActions.moveCurrentPage);
  document.querySelector("#cancelMovePageButton")?.addEventListener("click", () => document.querySelector("#movePagePanel")?.classList.add("hidden"));
  document.querySelector("#iconButton")?.addEventListener("click", pageActions.toggleEmojiPopover);
  document.querySelector("#pageTitle")?.addEventListener("input", pageActions.trackTitle);
  document.querySelector("#pageTitle")?.addEventListener("blur", pageActions.saveTitle);
  document.querySelector("#pageTitle")?.addEventListener("keydown", (event) => {
    // E2E: Enter 保存時に既定動作（contentEditable への改行挿入）抑止。
    if (event.key === "Enter" && !event.isComposing && event.keyCode !== 229) {
      event.preventDefault();
      pageActions.saveTitle();
    }
  });
  window.__wsSlashHook = applySlashCommand;
  // QA 用フック（保管先確認画面の起動）
  window.__wsDriveConfirmHook = openDriveSaveConfirm;
  // 子アプリ入口: data-app 付きカードは iframe ビューへ（ディープリンク対応）
  document.querySelectorAll(".sidebar-app-card[data-app]").forEach((card) => {
    card.addEventListener("click", (event) => {
      event.preventDefault();
      const appId = card.dataset.app;
      if (!isKnownApp(appId)) {
        setStatus("このアプリはまだ利用できません");
        return;
      }
      openApp(appId, { push: true });
    });
  });
  // 手入力ハッシュ等の安全網（pushState/popstate はここで二重に来ない）
  window.addEventListener("hashchange", () => {
    const appId = parseAppHash(window.location.hash);
    if (appId && isKnownApp(appId) && appController.currentAppId !== appId) {
      openApp(appId, { push: false });
      return;
    }
    const officeId = parseOfficeHash(window.location.hash);
    if (officeId && officeController.currentFileId !== officeId) openOffice(officeId, { push: false });
    // ページのディープリンク: #/<page-id> でそのページへ
    const pageId = parsePageHash(window.location.hash);
    if (pageId && pageId !== state.currentPageId) openPage(pageId, { push: false });
  });
  window.addEventListener("popstate", (event) => handlePopstate(event));
  // 離脱確認: 「保存済みなのに確認が出る」の不具合原因は
  // ページ切替で state.unsaved が戻らないことと送信中の隙。実態（未送信ページ・
  // 予約・送信中）だけで判定する。
  window.addEventListener("beforeunload", (event) => {
    if (hasPendingEdits()) {
      event.preventDefault();
      event.returnValue = "";
    }
  });
  // 新しい版の通知: 5 分毎＋タブ表示時にサーバの版を
  // 確認し、読み込み中の版と違えば画面上部にバナーを出す。
  initVersionBanner();
  attachEditorKeys();

  try {
    await refresh();
    loadDrives(); // 保管先一覧。失敗はステータスへ分かる日本語
    // ディープリンク復元（office）:
    // #/app/<id> なら子アプリ、#/office/<id> なら編集ビュー、#/ <page-id> ならそのページ。
    const initialAppId = parseAppHash(window.location.hash);
    if (initialAppId && isKnownApp(initialAppId)) await openApp(initialAppId, { push: false });
    else {
      const initialOfficeId = parseOfficeHash(window.location.hash);
      if (initialOfficeId) await openOffice(initialOfficeId, { push: false });
      else {
        const initialPageId = parsePageHash(window.location.hash);
        if (initialPageId) {
          await openPage(initialPageId, { push: false });
          // 見つからないページ（アーカイブ済み等）はルートへ戻す
          if (state.currentPageId !== initialPageId) await openPage("workspace", { push: false });
        } else {
          await openPage("workspace", { push: false });
        }
      }
    }
    setStatus("保存済み");
  } catch (error) {
    setStatus(`読込失敗: ${error.message}`);
  }
}

// --- 新しい版の通知 ---
// 開きっぱなしのタブが古い画面のまま動き続ける問題への対策（実例: 古い office-view.js が
// WOPISrc を付けずに cool.html へ POST）。サーバの版（/api/version＝配备先の web/app.js の
// APP_VERSION）と読み込み中の APP_VERSION が違えばバナーを出し、再読み込みを促す。
// 未保存の変更がある時は保存してから再読み込みする。
const VERSION_CHECK_MS = 5 * 60 * 1000;

function initVersionBanner() {
  const check = () => checkVersion();
  setInterval(check, VERSION_CHECK_MS);
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") check();
  });
  document.querySelector("#versionReload")?.addEventListener("click", () => reloadForNewVersion());
}

async function checkVersion() {
  try {
    const payload = await endpoints.version();
    const serverVersion = payload?.version;
    const banner = document.querySelector("#versionBanner");
    if (!banner) return;
    if (serverVersion && serverVersion !== APP_VERSION) {
      const text = document.querySelector("#versionBannerText");
      if (text) text.textContent = `新しい版があります（${serverVersion}）。読み込み中の画面は ${APP_VERSION} です。`;
      banner.classList.remove("hidden");
    } else {
      banner.classList.add("hidden");
    }
  } catch {
    // 確認できない時は黙って従来どおり（バナーは出さない）
  }
}

async function reloadForNewVersion() {
  const button = document.querySelector("#versionReload");
  if (hasPendingEdits()) {
    if (button) button.disabled = true;
    setStatus("変更を保存しています…");
    persistCurrent();
    for (let i = 0; i < 34; i += 1) {
      if (!hasPendingEdits()) break;
      await new Promise((resolve) => setTimeout(resolve, 300));
    }
    if (hasPendingEdits()) {
      setStatus("保存が完了していません。保存完了後に再読み込みしてください。");
      if (button) button.disabled = false;
      return;
    }
    setStatus("保存済み。再読み込みします…");
  }
  window.location.reload();
}

async function refresh() {
  const payload = await endpoints.bootstrap();
  state.pages = Array.isArray(payload?.pages) ? payload.pages : [];
  const blocks = payload?.blocks || {};
  // bootstrap は「未送信編集・競合のないページ」だけ上書きする（現行 0-1 の作法）。
  state.pages.forEach((page) => {
    const protectedPage = saveQueue.pageConflicted(page.id) || unsavedPages.has(page.id);
    if (protectedPage && state.blocks[page.id]) return;
    state.blocks[page.id] = clone(blocks[page.id] || []);
    state.revisions[page.id] = page.revision;
    state.baseBlocks[page.id] = clone(blocks[page.id] || []);
  });
  try {
    const { v2Endpoints } = await import("./api.js");
    const favorites = await v2Endpoints.favorites();
    state.favorites = (Array.isArray(favorites?.favorites) ? favorites.favorites : []).map((page) => page.id);
    const system = await v2Endpoints.systemPages();
    systemPageIds.clear();
    (Array.isArray(system?.pages) ? system.pages : []).forEach((page) => systemPageIds.add(page.id));
  } catch {
    setStatus("お気に入り・全体図情報の取得に失敗（ページは使えます）");
  }
  renderSidebar();
}

const resolving = new Set();
async function resolveConflictFlow(pageId, choices) {
  if (resolving.has(pageId)) return;
  resolving.add(pageId);
  try {
    if (choices) await conflictResolver.commitMerge(pageId, choices, state);
    else if (!(await conflictResolver.resolveConflict(pageId, state)).autoMerged) return;
    saveQueue.resolveConflict(pageId);
    unsavedPages.delete(pageId);
    if (pageId === state.currentPageId) {
      state.unsaved = false;
      document.querySelector("#toastStack")?.replaceChildren();
      document.querySelector("#mergePanel")?.classList.add("hidden");
      setStatus("保存済み");
      renderEditor(editorCtx());
    }
  } catch (error) {
    setStatus("統合未保存: " + error.message, {
      label: "競合を再確認", onClick: () => resolveConflictFlow(pageId),
    });
  } finally {
    resolving.delete(pageId);
  }
}

// --- ページ表示 ---

// B: ページ切替を switchView（nav.js）に集約。全経路が描画前に表示部品を戻す。
export function openPage(pageId, options = {}) {
  return switchView({ kind: "page", id: pageId, push: !!options.push }, viewCtx);
}

const viewCtx = { doc: HAS_DOM ? document : null, render: (target) => renderView(target) };

function childHooks() {
  return { onOpenChild: (id) => openPage(id, { push: true }) };
}

// 子アプリを開く（サイドバーの入口・ディープリンク・popstate から使う）。
export function openApp(appId, options = {}) {
  return switchView({ kind: "app", id: appId, push: !!options.push }, viewCtx);
}

// Office 編集ビューを開く（ブロックの「開いて編集」・ディープリンク・popstate から）。
export function openOffice(fileId, options = {}) {
  return switchView({ kind: "office", id: fileId, push: !!options.push }, viewCtx);
}

const recentIds = [];
const positions = new Map();
function recent() {
  return recentIds.map(pageById).filter(p => p && !p.archived_at && !systemPageIds.has(p.id));
}
function rememberPosition() {
  if (state.currentView !== "page" || !state.currentPageId) return;
  const node = Array.from(document.querySelectorAll("#editor .block[data-index]")).find(n => n.getBoundingClientRect().bottom > 0);
  const index = Number(node?.dataset.index);
  positions.set(state.currentPageId, {y:scrollY,index,id:state.currentBlocks[index]?.id,top:node?.getBoundingClientRect().top});
}
function restorePosition(id) {
  const pos = positions.get(id);
  if (!pos || pos.y < 10) return window.scrollTo(0,0);
  const i = pos.id ? state.currentBlocks.findIndex(b => b.id === pos.id) : pos.index;
  const node = document.querySelector('#editor .block[data-index="'+i+'"]');
  if (!node) return window.scrollTo(0,pos.y);
  window.scrollBy(0,node.getBoundingClientRect().top-pos.top);
}
function collapseMenu() {
  if (matchMedia("(max-width:768px)").matches) document.querySelector(".app-shell")?.classList.add("sidebar-collapsed");
}
function resume(id) {
  collapseMenu();
  if (state.currentPageId !== id || state.currentView !== "page") return openPage(id,{push:true});
}
async function jumpTo(id,blockId,index) {
  collapseMenu();
  if (state.currentPageId !== id || !["page","system"].includes(state.currentView)) await openPage(id,{push:true});
  if (state.currentPageId !== id) return;
  const nodes = document.querySelectorAll("#editor > .block");
  if (!blockId && index == null) return window.scrollTo(0,0);
  let i = index ?? (state.currentView === "system" ? Array.from(nodes).findIndex(n => n.dataset.bid === blockId) : state.currentBlocks.findIndex(b => b.id === blockId));
  // 保存ごとにサーバーがIDを再採番する。保存済みの並びと内容が一致する場合だけ位置で補う。
  if (i < 0 && state.currentView === "page") {
    const base = state.baseBlocks[id] || [];
    const at = base.findIndex(b => b.id === blockId);
    const current = state.currentBlocks[at];
    if (current && current.type === base[at].type && current.text === base[at].text) i = at;
  }
  const node = nodes[i];
  if (!node) return showToast("該当箇所が変更されています。ページを確認してください。");
  node.scrollIntoView({block:"center"});
  node.classList.add("found-block");
  setTimeout(() => node.classList.remove("found-block"),2600);
}

async function renderView(target) {
  rememberPosition();
  if (target.kind === "app") {
    state.currentView = "app";
    appController.render(target);
    return;
  }
  if (target.kind === "office") {
    state.currentView = "office";
    officeController.render(target);
    return;
  }
  // 非 app ビューではページ系の部品を戻す（renderAppView が隠した #pageHeader/#editor 等）
  document.querySelector("#pageHeader")?.classList.remove("hidden");
  document.querySelector("#editor")?.classList.remove("hidden");
  appController.clearActive();
  if (target.kind === "system") return openSystemPage(target.id, childHooks());
  if (target.kind === "archive") return renderArchiveView();
  if (target.kind === "daily") return renderDailyView(target);
  return renderPageView(target);
}

function renderArchiveView() {
  state.currentView = "archive";
  renderArchiveList();
  document.querySelector("#archivePanel")?.classList.remove("hidden");
  document.querySelector("#breadcrumbs").textContent = "Workspace / アーカイブ";
}

async function renderDailyView(target) {
  const date = target.date || state.currentDailyDate;
  try {
    const payload = await endpoints.dailyNote(date);
    const page = payload?.page;
    if (!page) return;
    state.blocks[page.id] = clone(Array.isArray(payload?.blocks) ? payload.blocks : []);
    state.baseBlocks[page.id] = clone(Array.isArray(payload?.blocks) ? payload.blocks : []);
    if (typeof page.revision === "number") state.revisions[page.id] = page.revision;
    state.currentDailyDate = date;
    state.currentView = "daily";
    const dateInput = document.querySelector("#dailyDateInput");
    if (dateInput) dateInput.value = date;
    await renderPageView({ id: page.id, push: !!target.push });
  } catch (error) {
    setStatus(`デイリーノート取得失敗: ${error.message}`);
  }
}

async function renderPageView(target) {
  const pageId = target.id;
  const page = pageById(pageId);
  if (!page || page.archived_at) {
    setStatus("ページが見つかりません");
    return;
  }
  if (systemPageIds.has(pageId)) {
    return openSystemPage(pageId, childHooks()); // 読み取り専用
  }
  closeSystemView();
  state.currentView = "page";
  // E2E: 本番挙動に合わせる — デイリーパネルは daily ページのときだけ表示（renderToolbar 相当）。
  document.querySelector("#dailyPanel")?.classList.toggle("hidden", !String(page.id).startsWith("daily-"));
  if (state.currentPageId !== pageId) document.querySelector("#mergePanel")?.classList.add("hidden");
  state.currentPageId = pageId;
  // 未保存フラグをページごとに実態へ戻す（切替で古いフラグが残ると
  // 「保存済みなのに離脱確認が出る」原因になっていた）。
  state.unsaved = unsavedPages.has(pageId);
  state.currentBlocks = state.blocks[pageId] ? clone(state.blocks[pageId]) : [];
  resetHistory();
  expandAncestors(pageId);
  renderSidebar();
  renderHeader(page);
  renderEditor(editorCtx());
  renderBreadcrumbs(page);
  recentIds.splice(0,recentIds.length,pageId,...recentIds.filter(id => id!==pageId).slice(0,4));
  restorePosition(pageId);
  if (saveQueue.pageConflicted(pageId)) {
    setStatus("他の場所で更新されています（保存は停止中）", {
      label: "競合を解決",
      onClick: () => resolveConflictFlow(pageId),
    });
  }
  if (target.push) {
    history.pushState({ mode: "page", pageId }, "", `#/${encodeURIComponent(pageId)}`);
  }
}

async function loadPage(pageId) {
  try {
    const payload = await endpoints.pageBlocks(pageId);
    state.blocks[pageId] = clone(Array.isArray(payload?.blocks) ? payload.blocks : []);
    state.revisions[pageId] = payload?.revision;
    state.baseBlocks[pageId] = clone(Array.isArray(payload?.blocks) ? payload.blocks : []);
    await openPage(pageId, { push: false });
    state.unsaved = false;
    setStatus("保存済み");
  } catch (error) {
    setStatus(`読込失敗: ${error.message}`);
  }
}

function editorCtx() {
  // 保管先一覧を補充する（boot の loadDrives＋遅延再試行）。
  if (!drivesCache.length && !drivesLoading && !drivesError) loadDrives();
  return {
    drives: drivesCache,
    drivesError,
    attachmentUrl: (id) => endpoints.attachmentUrl(id),
    onUploadFile: pageActions.uploadAttachment,
    onUploadFiles: pageActions.uploadGalleryFiles,
    onUploadSaved: pageActions.insertUploadedLink,
    uploadSuggest: async (file, driveKey) => {
      const { uploadEndpoints } = await import("./api.js");
      return uploadEndpoints.suggest(file, driveKey);
    },
    uploadSave: async (uploadId, driveKey, filename) => {
      const { uploadEndpoints } = await import("./api.js");
      return uploadEndpoints.save(uploadId, driveKey, filename);
    },
    onOpenPage: (pageId) => openPage(pageId, { push: true }),
    // Office ファイル
    onOfficeEdit: (fileId) => openOffice(fileId, { push: true }),
    onOfficeRestore: restoreOfficeVersion,
  };
}

// 版の復元（新版として記録。base_version は現在の版を取得して送る・不一致は 409）。
async function restoreOfficeVersion(fileId, version) {
  const { fileEndpoints } = await import("./api.js");
  const meta = await fileEndpoints.get(fileId);
  const current = meta?.file?.current_version ?? 0;
  await fileEndpoints.restore(fileId, version, current);
  setStatus(`版${version} を復元しました（新版として記録）`);
}

// 2026-12-16: 旧「Drive に書き出し」（exportOfficeToDrive）は
// 共通の「Drive に保管」（web/drive-store.js の createDriveSaveControl＋
// fileEndpoints.driveSave の記録）に置き換えた。

function renderHeader(page) {
  const icon = document.querySelector("#pageIcon");
  const title = document.querySelector("#pageTitle");
  const meta = document.querySelector("#pageMeta");
  if (icon) { icon.textContent = page.icon || "📄"; icon.dataset.expected = page.icon; }
  if (title) {
    pageActions.showTitle(page, title);
    title.contentEditable = page.id !== "workspace" && !String(page.id).startsWith("daily-") ? "true" : "false";
  }
  if (meta) meta.textContent = page.id === "workspace" ? "読み取り専用" : "編集可";
  document.querySelector("#editorToolbar")?.classList.toggle("hidden", page.id === "workspace");
  // 全体図から戻したときにアイコンボタンを再表示（openSystemPage で隠すため）
  document.querySelector("#iconButton")?.classList.remove("hidden");
}

function renderBreadcrumbs(page) {
  const crumbs = document.querySelector("#breadcrumbs");
  if (!crumbs) return;
  crumbs.innerHTML = "";
  breadcrumbOf(page.id).forEach((node, i) => {
    if (i > 0) crumbs.appendChild(el("span", "crumb-sep", "/"));
    const link = el("button", "crumb", node.title || "（無題）");
    link.type = "button";
    link.addEventListener("click", () => openPage(node.id, { push: true }));
    crumbs.appendChild(link);
  });
}



// --- 保存 ---

function persistCurrent() {
  const pageId = state.currentPageId;
  if (!pageId) return;
  state.blocks[pageId] = clone(state.currentBlocks);
  state.unsaved = true;
  unsavedPages.add(pageId);
  setStatus("未保存");
  saveQueue.flush(pageId, state.blocks[pageId], state.revisions[pageId]);
}

// 状態表示: 上部バーのチップには**短い状態だけ**を
// 載せ（超過は … 省略）。長い文（エラー・案内）はトースト（数秒で消える・閉じる×）
// に出すので、上部バーが押し広げられて折り返さない。競合など操作つきの文は
// トーストに固定表示（自動で消えない・× で閉じる）。
const STATUS_CHIP_MAX = 12;
let toastTimer = null;

function setStatus(text, action) {
  if (text === "保存済み" && (pageActions.hasMetadataEdits() || unsavedPages.has(state.currentPageId))) text = "未保存の変更あり";
  const chip = document.querySelector("#saveStatus");
  if (!chip) return;
  const short = text.length > STATUS_CHIP_MAX ? `${text.slice(0, STATUS_CHIP_MAX - 1)}…` : text;
  chip.textContent = short;
  chip.classList.toggle("conflict", Boolean(action));
  if (action) {
    const actionButton = document.createElement("button");
    actionButton.type = "button";
    actionButton.className = "status-action";
    actionButton.textContent = action.label;
    actionButton.addEventListener("click", action.onClick);
    chip.appendChild(actionButton);
  }
  if (text.length > STATUS_CHIP_MAX || action) showToast(text, { action });
}

// 小さなトースト（画面右下・1 件ずつ・6 秒で消える・× で閉じる）。競合（action あり）は固定。
function showToast(text, { action } = {}) {
  if (!HAS_DOM) return;
  const stack = document.querySelector("#toastStack");
  if (!stack) return;
  const close = () => {
    if (toastTimer) { clearTimeout(toastTimer); toastTimer = null; }
    stack.innerHTML = "";
  };
  stack.innerHTML = "";
  const toast = el("div", "toast");
  toast.setAttribute("role", "status");
  toast.appendChild(el("span", "toast-text", text));
  if (action) {
    const actionButton = document.createElement("button");
    actionButton.type = "button";
    actionButton.className = "toast-action-button";
    actionButton.textContent = action.label;
    actionButton.addEventListener("click", () => { close(); action.onClick(); });
    toast.appendChild(actionButton);
  }
  const closeButton = document.createElement("button");
  closeButton.type = "button";
  closeButton.className = "toast-close";
  closeButton.textContent = "×";
  closeButton.setAttribute("aria-label", "閉じる");
  closeButton.addEventListener("click", close);
  toast.appendChild(closeButton);
  stack.appendChild(toast);
  if (!action) {
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(close, 6000);
  }
}

// --- 競合パネル（重なり競合の選択。現行 resolveConflictWithMerge の panel 相当・簡素版） ---

function renderMergePanel(pageId, merge) {
  if (pageId !== state.currentPageId) return;
  let panel = document.querySelector("#mergePanel");
  if (!panel) {
    panel = el("section", "merge-panel");
    panel.id = "mergePanel";
    document.querySelector("#editor")?.before(panel);
  }
  const choices = {};
  const submit = el("button", "soft-button", "選択した内容を保存");
  submit.type = "button";
  submit.disabled = true;
  panel.replaceChildren(el("strong", "merge-title", "競合 " + merge.conflicts.length + " 件。各箇所で残す内容を選んでください。"));
  const describe = parts => parts.map(b => b.text || JSON.stringify(b.data || {}) + " (" + b.type + ")").join("\n") || "（削除）";
  for (const conflict of merge.conflicts) {
    const row = el("fieldset", "merge-conflict");
    row.append(el("legend", "", "競合 " + (conflict.index + 1)));
    for (const [key, label] of [["mine","自分の版"],["theirs","サーバの版"],["both","両方残す"]]) {
      const item = el("label", "");
      const radio = document.createElement("input");
      radio.type = "radio";
      radio.name = "merge-" + conflict.index;
      radio.value = key;
      radio.addEventListener("change", () => {
        choices[conflict.index] = key;
        submit.disabled = Object.keys(choices).length !== merge.conflicts.length;
      });
      item.append(radio, document.createTextNode(label));
      if (key !== "both") item.append(el("div", "merge-preview", describe(conflict[key])));
      row.append(item);
    }
    panel.append(row);
  }
  submit.addEventListener("click", async () => {
    submit.disabled = true;
    try { await resolveConflictFlow(pageId, {...choices}); }
    finally { submit.disabled = false; }
  });
  panel.append(submit);
  panel.classList.remove("hidden");
}

// --- / メニュー適用 ---

function applySlashCommand(index, command) {
  // AI に書いてもらう（特殊項目・ブロックではない）: 指示入力ダイアログを開く
  if (command.type === "ai_draft") {
    openDraftDialog(index);
    return;
  }
  // Office ファイルの項目: 新規作成・ファイル追加は非同期で
  // ブロックを挿入する（office_file 種）。失敗時はページ状態を触らない。
  if (command.type === "office_add" || command.type.startsWith("office_new_")) {
    handleOfficeSlash(index, command);
    return;
  }
  // ファイルの項目: その他のファイルを保存して
  // 「ファイル」ブロックを挿入する（file 種）。
  if (command.type === "file_add") {
    handleFileSlash(index, command);
    return;
  }
  const blocks = state.currentBlocks;
  const block = blocks[index];
  if (!block) return;
  // 第2巡: / メニューの見出し 2・3（heading_2/heading_3）を level 付き見出しにする。
  const headingLevel = { heading: 1, heading_2: 2, heading_3: 3 }[command.type];
  if (headingLevel) {
    if (block.text === "/" || block.text === "") {
      blocks[index] = { type: "heading", text: "", data: { level: headingLevel } };
    } else {
      blocks.splice(index + 1, 0, { type: "heading", text: "", data: { level: headingLevel } });
    }
  } else if (block.text === "/" || block.text === "") {
    blocks[index] = { type: command.type, text: "", data: command.type === "heading" ? { level: 1 } : {} };
  } else {
    blocks.splice(index + 1, 0, createBlock(command.type));
  }
  renderEditor(editorCtx());
  persistCurrent();
}

// / メニューの Office 項目（office_new_docx/xlsx/pptx・office_add）。
function handleOfficeSlash(index, command) {
  const pageId = state.currentPageId || "workspace";
  if (command.type === "office_add") {
    pickOfficeFile(index, pageId);
    return;
  }
  const kind = command.type === "office_new_docx" ? "docx"
    : command.type === "office_new_xlsx" ? "xlsx" : "pptx";
  (async () => {
    try {
      const { fileEndpoints } = await import("./api.js");
      const payload = await fileEndpoints.create(kind, pageId);
      insertOfficeBlock(index, payload?.file);
    } catch (error) {
      setStatus(`Office ファイルの作成に失敗: ${error.message}`);
    }
  })();
}

function pickOfficeFile(index, pageId) {
  const input = document.createElement("input");
  input.type = "file";
  input.accept = ".docx,.xlsx,.pptx,.odt,.ods,.odp";
  input.addEventListener("change", () => {
    const file = input.files?.[0];
    if (!file) return;
    (async () => {
      try {
        const { fileEndpoints } = await import("./api.js");
        const payload = await fileEndpoints.upload(pageId, file);
        insertOfficeBlock(index, payload?.file);
      } catch (error) {
        setStatus(`Office ファイルの追加に失敗: ${error.message}`);
      }
    })();
  });
  input.click();
}

// / メニューの「ファイルを追加」。ファイルの
// 種類で自動振り分けする:
//   ① 画像・PDF・Office（docx/xlsx/pptx/odt/ods/odp/odg）→ Workspace 保存（各ブロック）
//   ② それ以外（音声・動画・zip 等）→ Drive へ保管（確認画面・保管先の提案）し、
//      保存成功後にリンクカードを挿入。kind=other の Workspace 保存は廃止。
const OFFICE_EXTS = ["docx", "xlsx", "pptx", "odt", "ods", "odp", "odg"];
const IMAGE_EXTS = ["png", "jpg", "jpeg", "gif", "webp", "avif", "svg"];

export function classifyFileKind(filename) {
  const ext = String(filename || "").split(".").pop().toLowerCase();
  if (OFFICE_EXTS.includes(ext)) return "office";
  if (IMAGE_EXTS.includes(ext)) return "image";
  if (ext === "pdf") return "pdf";
  return "other";
}

function handleFileSlash(index, command) {
  const input = document.createElement("input");
  input.type = "file";
  input.addEventListener("change", () => {
    const file = input.files?.[0];
    if (!file) return;
    const kind = classifyFileKind(file.name);
    if (kind === "office") uploadOfficeFile(index, file);
    else if (kind === "image" || kind === "pdf") uploadAndAttach(index, kind, file);
    else openDriveSaveConfirm(index, file);
  });
  input.click();
}

async function uploadOfficeFile(index, file) {
  const pageId = state.currentPageId || "workspace";
  try {
    const { fileEndpoints } = await import("./api.js");
    const payload = await fileEndpoints.upload(pageId, file);
    insertOfficeBlock(index, payload?.file);
  } catch (error) {
    setStatus(`ファイルの追加に失敗: ${error.message}`);
  }
}

async function uploadAndAttach(index, kind, file) {
  const pageId = state.currentPageId || "workspace";
  try {
    const { endpoints } = await import("./api.js");
    const result = kind === "image"
      ? await endpoints.uploadImage(pageId, file)
      : await endpoints.uploadPdf(pageId, file);
    const attachment = result?.attachment || {};
    insertBlockAt(index, {
      type: kind,
      text: attachment.original_name || file.name,
      data: { attachment_id: attachment.id },
    });
  } catch (error) {
    setStatus(`ファイルの追加に失敗: ${error.message}`);
  }
}

function insertBlockAt(index, block) {
  const blocks = state.currentBlocks;
  const existing = blocks[index];
  if (existing && (existing.text === "/" || existing.text === "")) {
    blocks[index] = block;
  } else {
    blocks.splice(index + 1, 0, block);
  }
  renderEditor(editorCtx());
  persistCurrent();
}

// ② の保管先確認画面（Drive 保管・保管先の提案 → 保存後にリンクカード）。
// Drive への実保存はユーザーが「Drive へ保存」を押したときだけ行う。
function openDriveSaveConfirm(index, file) {
  const overlay = document.createElement("div");
  overlay.className = "drive-save-overlay";
  const card = document.createElement("div");
  card.className = "drive-save-card";
  const title = document.createElement("h2");
  title.textContent = "Drive へ保管";
  const desc = document.createElement("p");
  desc.className = "small-muted";
  desc.textContent = "このファイルは Workspace には保存しません。保管先と名前を確認してから Drive へ保存します。";
  const fileLine = document.createElement("p");
  fileLine.className = "drive-save-file";
  fileLine.textContent = file.name || "";
  const driveLabel = document.createElement("label");
  driveLabel.textContent = "共有ドライブ";
  const driveSelect = document.createElement("select");
  const nameInput = document.createElement("input");
  nameInput.placeholder = "保存名";
  const status = document.createElement("p");
  status.className = "small-muted";
  const row = document.createElement("div");
  row.className = "drive-save-actions";
  const cancelButton = document.createElement("button");
  cancelButton.className = "soft-button";
  cancelButton.textContent = "キャンセル";
  const saveButton = document.createElement("button");
  saveButton.className = "primary-button";
  saveButton.textContent = "Drive へ保存";
  saveButton.disabled = true;
  row.append(cancelButton, saveButton);
  card.append(title, desc, fileLine, driveLabel, driveSelect, nameInput, status, row);
  overlay.appendChild(card);
  document.body.appendChild(overlay);

  let uploadId = "";
  const close = () => overlay.remove();
  const populate = () => {
    driveSelect.textContent = "";
    if (drivesCache.length) {
      for (const drive of drivesCache) {
        const option = document.createElement("option");
        option.value = drive.key;
        option.textContent = drive.name || drive.key;
        driveSelect.appendChild(option);
      }
    } else {
      const option = document.createElement("option");
      option.value = "";
      option.textContent = "保管先一覧を読み込めませんでした";
      driveSelect.appendChild(option);
      status.textContent = drivesError || "保管先一覧を読み込めませんでした。";
    }
  };
  const suggestNow = async () => {
    const driveKey = driveSelect.value;
    if (!driveKey) return;
    saveButton.disabled = true;
    status.textContent = "名前を考えています…";
    try {
      const { uploadEndpoints } = await import("./api.js");
      const result = await uploadEndpoints.suggest(file, driveKey);
      uploadId = result.upload_id || "";
      nameInput.value = result.suggested_name || "";
      status.textContent = `${result.drive_name || driveSelect.options[driveSelect.selectedIndex]?.textContent || ""} · ${result.extraction_status || ""}`;
      saveButton.disabled = !uploadId;
    } catch (error) {
      status.textContent = `提案の取得に失敗: ${error.message}`;
    }
  };
  populate();
  if (drivesCache.length) suggestNow();
  driveSelect.addEventListener("change", suggestNow);
  cancelButton.addEventListener("click", close);
  overlay.addEventListener("keydown", (event) => {
    if (event.key === "Escape") close();
  });
  saveButton.addEventListener("click", async () => {
    if (!uploadId) return;
    saveButton.disabled = true;
    status.textContent = "Drive へ保存しています…";
    try {
      const { uploadEndpoints } = await import("./api.js");
      const result = await uploadEndpoints.save(uploadId, driveSelect.value, nameInput.value);
      insertBlockAt(index, {
        type: "link_card",
        text: result.filename || file.name || "",
        data: {
          url: result.web_view_link || "",
          kind: "drive_file",
          drive_key: result.drive_key,
          drive_name: result.drive_name,
          file_id: result.file_id,
        },
      });
      close();
      setStatus("Drive へ保管しました。");
    } catch (error) {
      status.textContent = `保存に失敗: ${error.message}`;
      saveButton.disabled = false;
    }
  });
}

function insertOfficeBlock(index, file) {
  if (!file?.id) {
    setStatus("Office ファイルの応答に ID がありません");
    return;
  }
  const blocks = state.currentBlocks;
  const block = {
    type: "office_file",
    text: file.name || "",
    data: { file_id: file.id, kind: file.kind, name: file.name,
            current_version: file.current_version },
  };
  const existing = blocks[index];
  if (existing && (existing.text === "/" || existing.text === "")) {
    blocks[index] = block;
  } else {
    blocks.splice(index + 1, 0, block);
  }
  renderEditor(editorCtx());
  persistCurrent();
}

// --- ブラウザ履歴 ---

function handlePopstate(event) {
  const data = event.state || {};
  // state 無し（ハッシュのみ履歴）でもディープリンクを復元する（office 追加）
  if (!data.mode && !data.pageId) {
    const appId = parseAppHash(window.location.hash);
    if (appId && isKnownApp(appId)) {
      switchView({ kind: "app", id: appId, push: false }, viewCtx);
      return;
    }
    const officeId = parseOfficeHash(window.location.hash);
    if (officeId) {
      switchView({ kind: "office", id: officeId, push: false }, viewCtx);
      return;
    }
    // ページのディープリンク: 履歴に state のない #/<page-id> も復元する
    const pageId = parsePageHash(window.location.hash);
    if (pageId) {
      switchView({ kind: "page", id: pageId, push: false }, viewCtx);
      return;
    }
  }
  switchView(targetForRoute("popstate", data), viewCtx);
}

// node テスト（tests/web）から import できるように、DOM の無い環境では起動しない。
if (HAS_DOM) boot();
async function quickDay() {
  collapseMenu();
  const date = today(), id = "daily-"+date;
  if (pageById(id)?.archived_at) return showToast("今日のノートはアーカイブにあります");
  if (!pageById(id)) {
    try {
      const note = await endpoints.dailyNote(date);
      if (note.page?.id !== id) throw Error();
      if (!pageById(id)) {
        state.pages.push(note.page);
        state.blocks[id] = clone(note.blocks);
        state.baseBlocks[id] = clone(note.blocks);
        state.revisions[id] = note.page.revision;
      }
    } catch { return showToast("今日のノートを取得できませんでした"); }
  }
  state.currentDailyDate = date;
  document.querySelector("#dailyDateInput").value = date;
  if (state.currentPageId !== id || state.currentView !== "page") await openPage(id,{push:true});
  const last = Array.from(document.querySelectorAll("#editor textarea")).at(-1);
  last?.focus();
  last?.setSelectionRange(last.value.length,last.value.length);
  last?.scrollIntoView({block:"center"});
}

function initDesk() {
  const desk = document.querySelector("#desk");
  document.querySelector("#quickDay").onclick = quickDay;
  document.querySelector("#quickSearch").onclick = openSearch;
  if (/Mac|iPad|iPhone/.test(navigator.platform)) document.querySelector("#searchButton span:last-child").textContent="検索（⌘K）";
  document.querySelector(".desk-open").onclick = () => {
    const id = state.currentPageId;
    const page = pageById(id);
    const editable = id !== "workspace" && state.currentView === "page" && page && !page.archived_at && !systemPageIds.has(id);
    desk.replaceChildren();
    function section(label) {
      desk.append(el("h3","desk-label",label));
      const box = el("div","desk-items");
      desk.append(box);
      return box;
    }
    function action(box,label,fn) {
      const btn = el("button","desk-item",label);
      btn.type="button";
      btn.onclick = () => { desk.close(); collapseMenu(); fn(); };
      box.append(btn);
      return btn;
    }
    const head = el("div","desk-head");
    head.append(el("h2","","ホーム"),el("span","",new Date().toLocaleDateString("ja-JP",{month:"long",day:"numeric",weekday:"short"})));
    action(head,"閉じる",()=>{});
    desk.append(head);
    const start = section("すぐに開く");
    action(start,"今日のノート",quickDay);
    action(start,"検索",openSearch);
    action(start,"全体図",pageActions.openSystemEntry);
    const pages = section("最近開いたページ");
    pages.classList.add("desk-list");
    for (const p of recent()) action(pages,(p.icon || "📄")+"  "+p.title,()=>resume(p.id));
    if (!pages.childElementCount) pages.textContent="このタブで開いたページが並びます";
    const apps = section("アプリ");
    apps.classList.add("desk-apps");
    document.querySelectorAll(".sidebar-app-card[data-app]").forEach(a => {
      const item = action(apps,a.querySelector(".app-name").textContent,()=>a.click());
      item.prepend(a.querySelector(".app-icon").cloneNode(true));
      item.style.backgroundColor = a.style.getPropertyValue("--app-tint");
    });
    if (editable) {
      const tasks = section("このページの未完了項目");
      tasks.classList.add("desk-list");
      state.currentBlocks.forEach((b,i) => {
        if (b.type==="checklist" && !b.data?.checked) action(tasks,"□  "+(b.text||"未記入"),()=>jumpTo(id,b.id,i));
      });
      if (!tasks.childElementCount) tasks.textContent="未完了の項目はありません";
      const templates = section("このページの末尾に追加");
      for (const [name,items] of Object.entries({"議事録":["議題","決定事項","担当・期限","次の作業"],"案件":["目的","進捗","次の作業"],"日報":["今日の記録","申し送り","次の作業"]})) {
        action(templates,"＋ "+name,()=>{
          if (id!==state.currentPageId || saveQueue.pageConflicted(id)) return showToast("ページの状態を確認してください");
          appendOutline(items);
        });
      }
      const links = section("このページへのリンク元");
      for (const p of state.pages) {
        if (!p.archived_at && !systemPageIds.has(p.id) && state.blocks[p.id]?.some(b=>b.type==="page_link" && b.data?.page_id===id)) {
          action(links,p.title,()=>resume(p.id));
        }
      }
      if (!links.childElementCount) links.textContent="ページリンクはありません";
      const reqSec = section("依頼文");
      const draft = el("textarea","desk-draft");
      draft.value="Workspace「"+page.title+"」を確認してください。\n"+location.origin+location.pathname+"#/"+encodeURIComponent(id)+"\n依頼内容：";
      draft.setAttribute("aria-label","依頼文の下書き");
      const copy = el("button","desk-item","依頼文をコピー");
      copy.onclick=async()=>{
        try { await navigator.clipboard.writeText(draft.value); copy.textContent="コピーしました"; }
        catch { draft.select(); copy.textContent="選択した文をコピーしてください"; }
      };
      reqSec.append(draft,copy);
    }
    desk.showModal();
    desk.scrollTop=0;
  };
}
