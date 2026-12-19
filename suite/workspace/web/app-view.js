// 子アプリビュー（: gallery・: upload/crm 追加・
// accounting 追加）。
// 純粋ロジック（ハッシュ解析・読込判定・keep-alive のフレーム再利用）を export し、
// tests/web/app-view.test.js で単体テストする。DOM 配線は createAppController
// （親の document のみを使う。子文書は同一 origin のため contentDocument を読むだけ）。
// 方式の根拠: survey/apps-shell-design.md §2（方式 A・親シェル＋中央 iframe）。
// アプリの追加は APPS に 1 行足すだけ（＋index.html の入口カード 1 行）。

// アプリ台帳。timeoutMs はアプリごとの読込タイムアウト（// gallery は on-demand の初回 socket 活化が遅いので 15 秒、他は 6 秒）。
export const APPS = {
  gallery: { name: "ギャラリー", src: "/gallery/", timeoutMs: 15000 },
  upload: { name: "アップロード", src: "/upload/" },
  crm: { name: "顧客管理", src: "/crm/" },
  // 会計（timeoutMs 無し＝既定の 6 秒）。src は nginx 経由の画面経路。
  accounting: { name: "会計", src: "/accounting/" },
};

// 既定の読込タイムアウト（load しなければフォールバック＋↻ 再読込で回復できる）。
export const LOAD_TIMEOUT_MS = 6000;

export function timeoutFor(appId) {
  const app = APPS[appId];
  return (app && typeof app.timeoutMs === "number") ? app.timeoutMs : LOAD_TIMEOUT_MS;
}

// keep-alive の上限（同時に生かす iframe は最大 3 個。超えたら最も古いものを破棄）。
export const MAX_KEEPALIVE_FRAMES = 3;

export function appHash(appId) {
  return `#/app/${encodeURIComponent(appId)}`;
}

// "#/app/<id>" → id。それ以外は null。
export function parseAppHash(hash) {
  const match = /^#\/app\/([^/]+)$/.exec(String(hash ?? ""));
  if (!match) return null;
  try {
    return decodeURIComponent(match[1]);
  } catch {
    return match[1];
  }
}

export function isKnownApp(appId) {
  return Object.prototype.hasOwnProperty.call(APPS, appId);
}

// 読込判定: 未 load（タイムアウト含む）・contentDocument が読めない（cross-origin＝
// Cloudflare Access のログイン画面へのリダイレクト等）・Access ログイン画面そのもの
// → "fallback"。同一 origin の文書が読めて初めて "ok"。
export function decideEmbedState({ loaded, timedOut, contentDocError, href }) {
  if (timedOut || !loaded) return "fallback";
  if (contentDocError) return "fallback";
  if (href && /cloudflareaccess\.com/i.test(href)) return "fallback";
  return "ok";
}

// load 後の contentDocument 検査（同一 origin なら読める。cross-origin は throw する）。
export function inspectFrameDocument(iframe) {
  try {
    const doc = iframe.contentDocument;
    if (!doc) return { contentDocError: true, href: "" };
    return { contentDocError: false, href: doc.location?.href ?? "", title: doc.title ?? "" };
  } catch {
    return { contentDocError: true, href: "" };
  }
}

// 子アプリ iframe の cache-busting。
// src に ?wv=<値> を付ける。値は Workspace の版（index.html が読み込んだ ?v=）＋
// ページ読み込み時刻（app.js 側で計算して渡す。Date.now() の生成時依存は使わない）。
// wv が空なら src は無変更（旧挙動・テスト互換）。
export function appSrcWithWv(src, wv) {
  const value = String(wv ?? "").trim();
  if (!value) return src;
  const sep = String(src).includes("?") ? "&" : "?";
  return `${src}${sep}wv=${encodeURIComponent(value)}`;
}

// keep-alive: 同一アプリの iframe は再利用する（src をリセットしない＝子の未保存状態を
// ビュー切替で失わない。生成は1回だけ。
export function acquireFrame(frames, appId, src, createFrame) {
  let entry = frames.get(appId);
  if (!entry) {
    entry = {
      appId, iframe: createFrame(appId, src), loaded: false, wired: false,
      verdict: null, reason: "", timer: null, lastUsed: Date.now(),
    };
    frames.set(appId, entry);
  }
  entry.lastUsed = Date.now();
  return entry;
}

// 上限超過時の退避対象: 現在表示中の画面は避け、裏側（非表示）の
// 最も古いエントリを選ぶ。すべてが現在の画面しかない場合のみ oldestFrame にフォールバック。
export function pickDiscardFrame(frames, currentAppId) {
  let victim = null;
  for (const candidate of frames.values()) {
    if (currentAppId && candidate.appId === currentAppId) continue;
    if (!victim || candidate.lastUsed < victim.lastUsed) victim = candidate;
  }
  return victim || oldestFrame(frames);
}

// 上限超過時の退避対象（最も古いエントリ）。確認ダイアログの後に discardFrame で破棄する。
export function oldestFrame(frames) {
  let victim = null;
  for (const candidate of frames.values()) {
    if (!victim || candidate.lastUsed < victim.lastUsed) victim = candidate;
  }
  return victim;
}

// 上限超過で退避対象になったエントリを実際に破棄する（DOM・タイマー・台帳から外す）。
export function discardFrame(frames, entry, host) {
  if (entry?.timer) clearTimeout(entry.timer);
  if (host && entry?.iframe?.parentNode === host) host.removeChild(entry.iframe);
  frames.delete(entry?.appId);
}

// DOM 配線（親 document・history・openTab・confirm を注入。node テストは偽 document で回す）。
// confirm は iframe 破棄（上限超過・↻ 再読込）時の確認。crm の保存状態を外から知る方法が
// 無いため、破棄時は常に「未保存の変更が失われる可能性があります」と確認する（親の指示）。
// wv: 初期生成時の cache-busting 値（appSrcWithWv で ?wv= として付ける）。
// wvForReload: ↻ 再読込ごとの新しい値を返す関数（キャッシュ確実回避。无ければ wv を再利用）。
export function createAppController({ doc, history, openTab, confirm = () => true, wv = "", wvForReload = null, onBack = null }) {
  const frames = new Map();
  let currentAppId = null;
  let buttonsWired = false;

  // doc が無い環境（node テストの import 時など）でも壊れない。
  const q = (id) => (doc && typeof doc.getElementById === "function" ? doc.getElementById(id) : null);

  function appCards() {
    return doc && typeof doc.querySelectorAll === "function"
      ? [...doc.querySelectorAll(".sidebar-app-card[data-app]")]
      : [];
  }

  function markActive(appId) {
    for (const card of appCards()) {
      const isCurrent = card.dataset?.app === appId;
      card.classList.toggle("active", isCurrent);
    }
  }

  // フォールバック表示中は iframe を隠す（破棄しない＝keep-alive 維持。表示は中央の
  // メッセージ＋「新しいタブで開く」だけにする）。回復（ok）または再読込で戻す。
  function showFallback(reason) {
    const box = q("appFallback");
    const host = q("appFrameHost");
    if (!box) return;
    if (reason == null) {
      box.classList.add("hidden");
      host?.classList.remove("hidden");
      return;
    }
    const why = q("appFallbackReason");
    if (why) why.textContent = reason;
    box.classList.remove("hidden");
    host?.classList.add("hidden");
  }

  // 読込監視: verdict が決まるまで 6秒タイマーを張り、load 後に contentDocument を判定する。
  // （親の観察事項）: keep-alive で**隠れている**フレームの load/タイムアウトが
  // 現在のビュー之上にフォールバック表示を出さないよう、表示は「そのフレームが現在表示中の
  // ときだけ」にする（判定自体は記録し、表示に戻った時点で反映する）。
  function isCurrentEntry(entry) {
    return entry && entry.appId === currentAppId;
  }

  function watchFrame(entry) {
    if (entry.verdict === "ok") {
      if (isCurrentEntry(entry)) showFallback(null);
      return;
    }
    if (entry.verdict === "fallback") {
      if (isCurrentEntry(entry)) showFallback(entry.reason || "このアプリを埋め込めませんでした");
      return;
    }
    if (entry.timer) clearTimeout(entry.timer);
    showFallback(null);
    const timeoutMs = timeoutFor(entry.appId);
    entry.timer = setTimeout(() => {
      entry.timer = null;
      if (!entry.loaded && entry.verdict == null) {
        entry.verdict = "fallback";
        entry.reason = `読み込みがタイムアウトしました（${Math.round(timeoutMs / 1000)}秒）。接続を確認して再読込してください。`;
        if (isCurrentEntry(entry)) showFallback(entry.reason);
      }
    }, timeoutMs);
    if (!entry.wired) {
      entry.wired = true;
      entry.iframe.addEventListener("load", () => {
        if (entry.timer) {
          clearTimeout(entry.timer);
          entry.timer = null;
        }
        entry.loaded = true;
        const info = inspectFrameDocument(entry.iframe);
        const verdict = decideEmbedState({ loaded: true, timedOut: false, ...info });
        if (verdict === "fallback") {
          entry.verdict = "fallback";
          entry.reason = info.contentDocError
            ? "ログイン画面や別のサイトにリダイレクトされたため、ここに埋め込めませんでした。"
            : "内容を読み取れませんでした。";
          if (isCurrentEntry(entry)) showFallback(entry.reason);
        } else {
          entry.verdict = "ok";
          if (isCurrentEntry(entry)) showFallback(null);
        }
      });
    }
  }

  function wireButtons() {
    if (buttonsWired) return;
    buttonsWired = true;
    q("appReloadButton")?.addEventListener("click", () => reload());
    q("appFallbackOpen")?.addEventListener("click", () => openCurrentTab());
    // 「← 戻る」は直前に見ていた Workspace のページへ戻す。
    q("appBackButton")?.addEventListener("click", () => {
      if (typeof onBack === "function") onBack();
    });
  }

  function reload() {
    const entry = currentAppId ? frames.get(currentAppId) : null;
    const app = currentAppId && APPS[currentAppId];
    if (!entry || !app) return;
    // ↻ 再読込は iframe 内の状態を破棄する。crm の保存状態を外から知る方法が無いため
    // 常に確認する（親の指示）。
    if (!confirm("未保存の変更が失われる可能性があります。再読込しますか？")) return;
    if (entry.timer) clearTimeout(entry.timer);
    entry.timer = null;
    entry.loaded = false;
    entry.verdict = null;
    entry.reason = "";
    entry.iframe.src = appSrcWithWv(
      app.src,
      typeof wvForReload === "function" ? wvForReload() : wv,
    ); // src の再代入で再読込（keep-alive の例外は明示的な再読込のみ・?wv= を新しい値に変える）
    watchFrame(entry);
  }

  function openCurrentTab() {
    const app = currentAppId && APPS[currentAppId];
    if (app && typeof openTab === "function") openTab(app.src);
  }

  return {
    get currentAppId() {
      return currentAppId;
    },

    render(target) {
      const appId = target.id;
      const view = q("appView");
      if (!view) return;
      wireButtons();
      const app = isKnownApp(appId) ? APPS[appId] : null;
      const host = q("appFrameHost");
      // keep-alive 上限: 同時に生かす iframe が上限を超える新規生成のときは最も古い
      // もの（lastUsed 最小）を破棄する。破棄前に必ず確認する（親の指示）。
      // 拒否されたら何も切り替えない（currentAppId・表示・履歴とも無変更）。
      if (app && frames.size >= MAX_KEEPALIVE_FRAMES && !frames.has(appId)) {
        // 破棄対象は裏側の最も古い画面（現在の画面は避ける）。
        // メッセージも「どの画面か・現在の画面は残るか」を明示する（の混乱対策）。
        const victim = pickDiscardFrame(frames, currentAppId);
        const victimName = (APPS[victim.appId] && APPS[victim.appId].name) || victim.appId;
        const currentName = currentAppId && APPS[currentAppId] ? APPS[currentAppId].name : "";
        const tail = currentName ? `（現在表示中の「${currentName}」はそのまま残ります）` : "";
        if (!confirm(`「${victimName}」の裏側画面を破棄します${tail}。未保存の変更が失われる可能性があります。続行しますか？`)) return;
        discardFrame(frames, victim, host);
      }
      currentAppId = appId;
      // ページ系の部品を隠す（#editorToolbar は DISPLAY_PARTS 外＝ここで隠す。
      // 他ビューでは renderPageView/renderHeader がページに応じて再設定する）
      q("pageHeader")?.classList.add("hidden");
      q("editor")?.classList.add("hidden");
      q("tocPanel")?.classList.add("hidden");
      q("editorToolbar")?.classList.add("hidden");
      view.classList.remove("hidden");
      const nameEl = q("appViewName");
      if (nameEl) nameEl.textContent = app ? app.name : appId;
      const crumbs = q("breadcrumbs");
      if (crumbs) crumbs.textContent = app ? `Workspace / ${app.name}` : "Workspace";
      markActive(appId);
      const openTabEl = q("appOpenTab");
      if (openTabEl) {
        if (app) {
          openTabEl.href = app.src;
          openTabEl.classList.remove("hidden");
        } else {
          openTabEl.classList.add("hidden");
        }
      }
      if (!app) {
        showFallback("このアプリはまだ利用できません。");
        if (target.push && history) history.pushState({ mode: "app", appId }, "", appHash(appId));
        return;
      }
      const entry = acquireFrame(frames, appId, appSrcWithWv(app.src, wv), (id, src) => {
        const iframe = doc.createElement("iframe");
        iframe.className = "app-frame";
        iframe.setAttribute("title", APPS[id].name);
        iframe.src = src; // 生成時のみ設定（以降は keep-alive で触らない）
        return iframe;
      });
      if (host && entry.iframe.parentNode !== host) host.appendChild(entry.iframe);
      // 複数アプリ対応の表示切替（keep-alive 上限内のアプリは非表示のまま保持）
      for (const [id, e] of frames) e.iframe.classList.toggle("hidden", id !== appId);
      watchFrame(entry);
      if (target.push && history) history.pushState({ mode: "app", appId }, "", appHash(appId));
    },

    // アプリ入口の選択状態を外す（非 app ビュー描画前に呼ぶ）。
    clearActive() {
      for (const card of appCards()) card.classList.remove("active");
    },

    reload,
    openCurrentTab,
  };
}