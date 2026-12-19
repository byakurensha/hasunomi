// Office 編集ビュー。中央の全画面ビュー
// （子アプリビュー app-view.js と同じ仕組み・左列はそのまま残る）。
// 埋め込み方式: Collabora 標準の POST フォーム（WOPISrc + access_token）を
// iframe 宛に submit する（GET URL にトークンを載せない・フォームは隠す）。
// editor_url は POST /api/v2/files/<id>/edit の返値（coolwsd discovery 由来・
// /office 接頭辞付き相対パス）。編集エンジン停止中は 503 → フォールバック表示。
// 純ロジック（ハッシュ・フォーム項目）を export し tests/web/office.test.js で単体テストする。
//
// // - 既定の編集は「新しいタブで全面編集」（office.html?file=<id> を window.open）。
//   中央ビューは残す（ディープリンク #/office/<id> は案内＋「中央ビューで開く」）。
// - editor_url に lang=ja を付ける（Collabora の UI 言語は coolParams の lang。
//   bundle.js: String.locale=coolParams.get("lang")||"en-US"）。
// - 狭い幅（<768px）では ui_defaults=TextSidebar=false;… で
//   Properties サイドバーを閉じた状態で開く（スマホ幅で文書が細くなる問題への対策）。
//   キ名は coolwsd の FileServerRequestHandler::uiDefaultsToJSON（UIMode・
//   Text/Spreadsheet/Presentation + Ruler/Sidebar/Statusbar）準拠。

export function officeHash(fileId) {
  return `#/office/${encodeURIComponent(fileId)}`;
}

// "#/office/<id>" → id。それ以外は null。
export function parseOfficeHash(hash) {
  const match = /^#\/office\/([^/]+)$/.exec(String(hash ?? ""));
  if (!match) return null;
  try {
    return decodeURIComponent(match[1]);
  } catch {
    return match[1];
  }
}

// 配備経路のプレフィックス（api.js の APP_PREFIX と同じ方式）。
function appPrefix() {
  if (typeof location === "undefined") return "";
  return location.pathname.replace(/\/(?:index\.html)?\/?$/, "");
}

// 新しいタブで全面編集を開くページ（web/office.html・同一オリジン）。
export function officeTabUrl(fileId) {
  return `${appPrefix()}/office.html?file=${encodeURIComponent(String(fileId ?? ""))}`;
}

// 新しいタブを開く（クリックの同期処理から呼ぶ＝ポップアップ ブロッカーを回避。
// API 呼び出しは新しいタブ側（office.html）が行う）。window が無い環境は null。
export function openOfficeTab(fileId) {
  if (typeof window === "undefined" || typeof window.open !== "function") return null;
  return window.open(officeTabUrl(fileId), "_blank");
}

// iframe へ送るフォームの隠し項目（Collabora の標準項目名）。
// access_token は POST 本文へ（URL に載せない）。WOPISrc は cool.html の
// クエリ文字列へ載せる: Collabora の
// FileServer::preprocessFile は WOPISrc を GET/POST URI のクエリからのみ読み、
// access_token 等はフォーム本文（HTMLForm）から読む。本文のみの WOPISrc は
// 「WOPISrc パラメータが間違っているか不足しています」になる（実ブラウザで検出）。
// narrow のとき ui_defaults を付け、狭い幅で Properties サイドバーを閉じる
// 。
export const NARROW_UI_DEFAULTS =
  "TextSidebar=false;SpreadsheetSidebar=false;PresentationSidebar=false";

export function buildEmbedFields(wopisrc, accessToken, opts = {}) {
  const fields = { WOPISrc: String(wopisrc || ""), access_token: String(accessToken || "") };
  if (opts.narrow) fields.ui_defaults = NARROW_UI_DEFAULTS;
  return fields;
}

// form.action: editor_url（discovery の urlsrc・"…cool.html?" 込み）に
// WOPISrc と lang をエンコードして付ける。access_token は本文のまま。
// lang=ja: Collabora の UI 言語（coolParams.get("lang")）。未指定なら従来どおり。
export function buildEmbedActionUrl(editorUrl, wopisrc, opts = {}) {
  const url = String(editorUrl || "");
  if (!url) return url;
  const parts = [`WOPISrc=${encodeURIComponent(String(wopisrc || ""))}`];
  const lang = String(opts.lang || "").trim();
  if (lang) parts.push(`lang=${encodeURIComponent(lang)}`);
  const encoded = parts.join("&");
  if (url.endsWith("?") || url.endsWith("&")) return `${url}${encoded}`;
  return url.includes("?") ? `${url}&${encoded}` : `${url}?${encoded}`;
}

// 狭い幅（スマホ）かどうか。node テスト（window 無し）では false。
export function isNarrowViewport() {
  if (typeof window === "undefined" || typeof window.innerWidth !== "number") return false;
  return window.innerWidth < 768;
}

export function createOfficeController({ doc, history, onClose, api }) {
  const frames = new Map(); // fileId → iframe（再表示時に作り直さない。編集状態を保持）
  let currentFileId = null;
  let buttonsWired = false;

  const q = (id) => (typeof doc.getElementById === "function" ? doc.getElementById(id) : null);

  // 「閉じる」＝編集セッションの終了。
  // 従来は keep-alive で iframe を残すため WebSocket セッションが生き、
  // WOPI ロックが解放されなかった（復元・エージェント保存が 423 で塞がる。
  // 実ブラウザ試験で検出）。iframe を about:blank へ寄越してセッションを終了し、
  // coolwsd の終了時保存（always_save_on_exit）とアンロック走的に働かせる。
  // ビュー切替（サイドバー移動等）の keep-alive は従来どおり（clearActive 無操作）。
  function destroyFrames() {
    for (const [, entry] of frames) {
      try { entry.iframe.src = "about:blank"; } catch { /* 無視 */ }
    }
    frames.clear();
  }

  function close() {
    destroyFrames();
    if (typeof onClose === "function") onClose();
  }

  function wireButtons() {
    if (buttonsWired) return;
    buttonsWired = true;
    q("officeCloseButton")?.addEventListener("click", close);
    q("officeFallbackClose")?.addEventListener("click", close);
  }

  function showFallback(reason) {
    const box = q("officeFallback");
    const host = q("officeFrameHost");
    if (!box) return;
    if (reason == null) {
      box.classList.add("hidden");
      host?.classList.remove("hidden");
      return;
    }
    const why = q("officeFallbackReason");
    if (why) why.textContent = reason;
    box.classList.remove("hidden");
    host?.classList.add("hidden");
  }

  // POST フォーム＋iframe を host に作って submit する（1 文書 1 フォーム。
  // 再表示では作り直さず iframe を残す＝編集中の状態を維持）。
  // lang=ja・狭い幅では ui_defaults。
  function mountEmbed(fileId, result) {
    const host = q("officeFrameHost");
    if (!host) return;
    let entry = frames.get(fileId);
    if (!entry) {
      const iframeName = `officeFrame_${fileId}`;
      const form = doc.createElement("form");
      form.action = buildEmbedActionUrl(result.editor_url, result.wopisrc, { lang: "ja" });
      form.method = "post";
      form.target = iframeName;
      form.className = "office-embed-form hidden";
      const fields = buildEmbedFields(result.wopisrc, result.access_token, { narrow: isNarrowViewport() });
      for (const [name, value] of Object.entries(fields)) {
        const input = doc.createElement("input");
        input.type = "hidden";
        input.name = name;
        input.value = value;
        form.appendChild(input);
      }
      const iframe = doc.createElement("iframe");
      iframe.className = "office-frame";
      iframe.name = iframeName;
      iframe.title = "Office 編集";
      host.appendChild(form);
      host.appendChild(iframe);
      entry = { form, iframe };
      frames.set(fileId, entry);
      form.submit(); // 隠しフォームを submit（Collabora 標準の POST 埋め込み）
    }
    // 複数文書の表示切替（keep-alive: 隠すだけ）。案内は隠す。
    for (const [id, e] of frames) e.iframe.classList.toggle("hidden", id !== fileId);
    if (guidanceEl) guidanceEl.classList.add("hidden");
    showFallback(null);
  }

  // ディープリンク #/office/<id> の案内。
  // 既定の編集は新しいタブ（office.html）。ディープリンクは window.open を
  // 同期処理で呼べない（ポップアップ ブロッカー）ため、案内とボタンを出す。
  // 「中央ビューで開く」は従来経路（editStart → POST フォーム＋iframe）を残す。
  // 中央ビューの iframe は破棄しない（keep-alive: 隠すだけ）。
  let guidanceEl = null;
  function showGuidance(fileId) {
    const host = q("officeFrameHost");
    if (!host) return;
    for (const [, e] of frames) e.iframe.classList.add("hidden");
    if (guidanceEl) {
      try { host.removeChild(guidanceEl); } catch { /* 無視 */ }
      guidanceEl = null;
    }
    const box = doc.createElement("div");
    box.className = "office-guidance";
    const note = doc.createElement("p");
    note.className = "office-guidance-note";
    note.textContent = "編集は新しいタブで開きます（全面表示）。";
    const actions = doc.createElement("div");
    actions.className = "office-file-actions";
    const tabButton = doc.createElement("button");
    tabButton.className = "primary-button";
    tabButton.textContent = "新しいタブで開く";
    tabButton.addEventListener("click", () => {
      const opened = openOfficeTab(fileId);
      if (!opened) note.textContent = "新しいタブを開けませんでした（ポップアップ ブロッカー）。許可して再度開いてください。";
    });
    const centerButton = doc.createElement("button");
    centerButton.className = "soft-button";
    centerButton.textContent = "中央ビューで開く";
    centerButton.addEventListener("click", async () => {
      centerButton.disabled = true;
      try {
        const result = await api.editStart(fileId);
        mountEmbed(fileId, result || {});
      } catch (error) {
        centerButton.disabled = false;
        showFallback(error?.message || "編集を開始できませんでした");
      }
    });
    actions.append(tabButton, centerButton);
    box.append(note, actions);
    host.appendChild(box);
    guidanceEl = box;
    showFallback(null);
  }

  return {
    get currentFileId() {
      return currentFileId;
    },

    // テストと呼び出し側からの明示的な終了（閉じるボタンと同じ経路）。
    close,

    async render(target) {
      const fileId = target.id;
      const view = q("officeView");
      if (!view) return;
      wireButtons();
      // ページ系の部品を隠す（app-view と同じ。他ビューでは renderPageView が戻す）
      q("pageHeader")?.classList.add("hidden");
      q("editor")?.classList.add("hidden");
      q("tocPanel")?.classList.add("hidden");
      q("editorToolbar")?.classList.add("hidden");
      view.classList.remove("hidden");
      currentFileId = fileId;
      const crumbs = q("breadcrumbs");
      if (crumbs) crumbs.textContent = "Workspace / 編集";
      const nameEl = q("officeViewName");
      if (nameEl) nameEl.textContent = fileId;
      if (target.push && history) {
        history.pushState({ mode: "office", fileId }, "", officeHash(fileId));
      }
      // 名前的非同期取得（失敗しても編集は試みる）
      try {
        const meta = await api.getMeta?.(fileId);
        if (currentFileId === fileId && meta?.file?.name && nameEl) {
          nameEl.textContent = meta.file.name;
        }
      } catch {
        // 無視（編集ビューはファイル ID だけで開ける）
      }
      // 既定は新しいタブ方式（ディープリンクは案内。）。
      // ブロックの「開いて編集」は office_file.js 側で同期的に window.open する。
      if (currentFileId !== fileId) return; // 離脱済みなら出さない
      if (frames.has(fileId)) {
        // 中央ビューにこの文書のセッションがある → 再表示（keep-alive・editStart 不要）
        for (const [id, e] of frames) e.iframe.classList.toggle("hidden", id !== fileId);
        if (guidanceEl) guidanceEl.classList.add("hidden");
        showFallback(null);
        return;
      }
      showGuidance(fileId);
    },

    // ビューを離れるときは何も破棄しない（keep-alive。閉じるで戻っただけでは
    // 編集状態を維持。再 editStart は同じトークン方式で再 submit される）。
    clearActive() {},
  };
}