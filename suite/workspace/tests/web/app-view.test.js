// 子アプリビューのテスト。
// ハッシュ→ビューの対応・keep-alive（iframe 再利用・上限と破棄確認）・フォールバック判定を網羅する。
// DOM は偽 document（getElementById/createElement/classList/addEventListener のみ）。
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import test from "node:test";
import assert from "node:assert/strict";
import {
  APPS, appHash, parseAppHash, isKnownApp, decideEmbedState, inspectFrameDocument,
  acquireFrame, oldestFrame, pickDiscardFrame, discardFrame, createAppController, appSrcWithWv,
  LOAD_TIMEOUT_MS, timeoutFor, MAX_KEEPALIVE_FRAMES,
} from "../../web/app-view.js";
import { targetForRoute } from "../../web/nav.js";

function fakeNode(tag) {
  const node = {
    tagName: tag,
    children: [],
    listeners: {},
    dataset: {},
    attrs: {},
    className: "",
    textContent: "",
    href: "",
    parentNode: null,
    classes: new Set(),
    addEventListener(type, fn) {
      (node.listeners[type] ||= []).push(fn);
    },
    appendChild(child) {
      child.parentNode = node;
      node.children.push(child);
      return child;
    },
    removeChild(child) {
      const i = node.children.indexOf(child);
      if (i >= 0) node.children.splice(i, 1);
      child.parentNode = null;
      return child;
    },
    setAttribute(key, value) {
      node.attrs[key] = value;
    },
    fire(type) {
      for (const fn of node.listeners[type] || []) fn({});
    },
  };
  node.classList = {
    add: (c) => node.classes.add(c),
    remove: (c) => node.classes.delete(c),
    contains: (c) => node.classes.has(c),
    toggle(c, force) {
      const on = force === undefined ? !node.classes.has(c) : Boolean(force);
      if (on) node.classes.add(c);
      else node.classes.delete(c);
      return on;
    },
  };
  return node;
}

function fakeDoc() {
  const nodes = new Map();
  return {
    nodes,
    getElementById(id) {
      if (!nodes.has(id)) nodes.set(id, fakeNode("div"));
      return nodes.get(id);
    },
    createElement(tag) {
      return fakeNode(tag);
    },
    querySelectorAll() {
      return [];
    },
  };
}

function fakeHistory() {
  return { pushes: [], pushState(state, _unused, url) { this.pushes.push({ state, url }); } };
}

// --- ハッシュ → ビューの対応 -----------------------------------------------

test("parseAppHash: #/app/<id> のみ受理", () => {
  assert.equal(parseAppHash("#/app/gallery"), "gallery");
  assert.equal(parseAppHash(appHash("gallery")), "gallery"); // 往復
  assert.equal(parseAppHash("#/some-page"), null);
  assert.equal(parseAppHash("#/app/"), null);
  assert.equal(parseAppHash(""), null);
  assert.equal(parseAppHash(null), null);
});

test("isKnownApp: gallery/upload/crm/accounting（会計も登録済み）", () => {
  assert.equal(isKnownApp("gallery"), true);
  assert.equal(isKnownApp("crm"), true);
  assert.equal(isKnownApp("upload"), true);
  assert.equal(isKnownApp("accounting"), true);
  assert.equal(isKnownApp("toString"), false); // 素性プロパティ誤認防止
  assert.ok(APPS.gallery.src.endsWith("/gallery/"));
  assert.ok(APPS.upload.src.endsWith("/upload/"));
  assert.ok(APPS.crm.src.endsWith("/crm/"));
  assert.ok(APPS.accounting.src.endsWith("/accounting/"));
});

test("timeoutFor: gallery は 15 秒（on-demand）、他は既定 6 秒", () => {
  assert.equal(LOAD_TIMEOUT_MS, 6000);
  assert.equal(timeoutFor("gallery"), 15000);
  assert.equal(timeoutFor("upload"), 6000);
  assert.equal(timeoutFor("crm"), 6000);
  assert.equal(timeoutFor("accounting"), 6000);
  assert.equal(timeoutFor("unknown"), 6000);
});

test("targetForRoute: app 経路と popstate の mode=app", () => {
  const t = targetForRoute("app", { appId: "gallery", push: true });
  assert.equal(t.kind, "app");
  assert.equal(t.id, "gallery");
  assert.equal(t.push, true);
  const p = targetForRoute("popstate", { mode: "app", appId: "gallery" });
  assert.equal(p.kind, "app");
  assert.equal(p.id, "gallery");
  assert.equal(p.push, false);
});

// --- フォールバック判定 ----------------------------------------------------

test("decideEmbedState: タイムアウト・cross-origin・Access は fallback", () => {
  assert.equal(decideEmbedState({ loaded: false, timedOut: false }), "fallback");
  assert.equal(decideEmbedState({ loaded: false, timedOut: true }), "fallback");
  assert.equal(decideEmbedState({ loaded: true, timedOut: false, contentDocError: true }), "fallback");
  assert.equal(
    decideEmbedState({ loaded: true, timedOut: false, contentDocError: false, href: "https://team.cloudflareaccess.com/cdn-cgi/access/login" }),
    "fallback",
  );
  assert.equal(decideEmbedState({ loaded: true, timedOut: false, contentDocError: false, href: "http://127.0.0.1:8789/gallery/" }), "ok");
});

test("inspectFrameDocument: 読める文書と throw（cross-origin）と null", () => {
  assert.deepEqual(inspectFrameDocument({ contentDocument: { location: { href: "https://x/gallery/" }, title: "写真ギャラリー" } }),
    { contentDocError: false, href: "https://x/gallery/", title: "写真ギャラリー" });
  const throwing = { get contentDocument() { throw new Error("SecurityError"); } };
  assert.deepEqual(inspectFrameDocument(throwing), { contentDocError: true, href: "" });
  assert.deepEqual(inspectFrameDocument({ contentDocument: null }), { contentDocError: true, href: "" });
});

// --- keep-alive（acquireFrame と controller） ------------------------------

test("acquireFrame: 同一 appId は再利用・生成は1回", () => {
  const frames = new Map();
  let created = 0;
  const make = () => { created += 1; return fakeNode("iframe"); };
  const a = acquireFrame(frames, "gallery", "/gallery/", make);
  const b = acquireFrame(frames, "gallery", "/gallery/", make);
  assert.equal(a, b);
  assert.equal(created, 1);
  acquireFrame(frames, "crm", "/crm/", make);
  assert.equal(frames.size, 2); // 別アプリは別エントリ（将来の拡張用）
  assert.equal(created, 2);
});

test("controller: 描画で iframe 生成・pushState・表示。再描画しても iframe は再利用（keep-alive）", () => {
  const doc = fakeDoc();
  const history = fakeHistory();
  const opened = [];
  const controller = createAppController({ doc, history, openTab: (url) => opened.push(url) });

  controller.render({ id: "gallery", push: true });
  const view = doc.getElementById("appView");
  assert.equal(view.classes.has("hidden"), false);
  const host = doc.getElementById("appFrameHost");
  const iframe = host.children[0];
  assert.equal(iframe.tagName, "iframe");
  assert.equal(iframe.src, "/gallery/");
  assert.equal(doc.getElementById("appViewName").textContent, "ギャラリー");
  assert.equal(doc.getElementById("breadcrumbs").textContent, "Workspace / ギャラリー");
  assert.deepEqual(history.pushes, [{ state: { mode: "app", appId: "gallery" }, url: "#/app/gallery" }]);
  // ページ系部品は隠す（#editorToolbar は DISPLAY_PARTS 外なので controller が隠す）
  assert.equal(doc.getElementById("pageHeader").classes.has("hidden"), true);
  assert.equal(doc.getElementById("editor").classes.has("hidden"), true);
  assert.equal(doc.getElementById("editorToolbar").classes.has("hidden"), true);

  // 他ビューへ切り替えても iframe は破棄されない（host の子に残る）
  view.classList.add("hidden");
  controller.render({ id: "gallery", push: false });
  assert.equal(host.children.length, 1);
  assert.equal(host.children[0], iframe); // 同一オブジェクト＝src 再設定なし・状態保持
  assert.equal(view.classes.has("hidden"), false);
  assert.equal(history.pushes.length, 1); // push:false では履歴を残さない

  // 未読込 load を発火させて ok にし、タイマーを片付ける
  iframe.contentDocument = { location: { href: "http://127.0.0.1:8789/gallery/" }, title: "写真ギャラリー" };
  iframe.fire("load");
  assert.equal(doc.getElementById("appFallback").classes.has("hidden"), true);
  assert.equal(doc.getElementById("appFrameHost").classes.has("hidden"), false); // ok なら host 表示

  // 再読込ボタン経路: src 再設定で loaded 判定が再開する
  controller.reload();
  assert.equal(doc.getElementById("appFallback").classes.has("hidden"), true);
  controller.openCurrentTab();
  assert.deepEqual(opened, ["/gallery/"]);
});

test("controller: cross-origin load（Access ログイン画面）でフォールバック表示", () => {
  const doc = fakeDoc();
  const controller = createAppController({ doc, history: fakeHistory(), openTab: () => {} });
  controller.render({ id: "gallery", push: false });
  const iframe = doc.getElementById("appFrameHost").children[0];
  Object.defineProperty(iframe, "contentDocument", {
    get() { throw new Error("SecurityError: cross-origin"); },
  });
  iframe.fire("load");
  const fallback = doc.getElementById("appFallback");
  assert.equal(fallback.classes.has("hidden"), false);
  assert.match(doc.getElementById("appFallbackReason").textContent, /リダイレクト/);
  // フォールバック中は iframe（host）を隠す＝表示はメッセージだけ（keep-alive は維持）
  assert.equal(doc.getElementById("appFrameHost").classes.has("hidden"), true);
  // verdict 決定後は再描画してもフォールバック表示が維持される（再監視で消さない）
  controller.render({ id: "gallery", push: false });
  assert.equal(fallback.classes.has("hidden"), false);
  assert.equal(doc.getElementById("appFrameHost").classes.has("hidden"), true);
});

test("controller: 未知アプリはフォールバック（入口を間違って押しても壊れない）", () => {
  const doc = fakeDoc();
  const controller = createAppController({ doc, history: fakeHistory(), openTab: () => {} });
  // accounting は登録済みになったので、未知アプリの例を別の名前にする
  controller.render({ id: "unknown-app", push: false });
  assert.equal(doc.getElementById("appFallback").classes.has("hidden"), false);
  assert.equal(doc.getElementById("appOpenTab").classes.has("hidden"), true);
});

test("decideEmbedState: load 済み＋同一 origin 文書なら ok（負例は上記で網羅）", () => {
  assert.equal(
    decideEmbedState({ loaded: true, timedOut: false, contentDocError: false, href: "http://127.0.0.1:8789/gallery/" }),
    "ok",
  );
});
// --- keep-alive 上限と確認ダイアログ ---------------------

test("oldestFrame/discardFrame: lastUsed 最小を選択・台帳から外す", () => {
  const frames = new Map();
  frames.set("a", { appId: "a", lastUsed: 1 });
  frames.set("b", { appId: "b", lastUsed: 5 });
  frames.set("c", { appId: "c", lastUsed: 3 });
  assert.equal(oldestFrame(frames).appId, "a");
  discardFrame(frames, { appId: "a", iframe: {}, timer: null });
  assert.equal(frames.has("a"), false);
});

test("上限 3: 4 個目は確認→最古を破棄。拒否なら何もしない", () => {
  assert.equal(MAX_KEEPALIVE_FRAMES, 3);
  const doc = fakeDoc();
  const asks = [];
  let allow = true;
  const history = fakeHistory();
  const controller = createAppController({
    doc, history, openTab: () => {},
    confirm: (message) => { asks.push(message); return allow; },
  });
  APPS.__cap4 = { name: "テスト4", src: "/t4/" }; // 一時的な 4 番目のアプリ（削除して复原）
  try {
    controller.render({ id: "gallery", push: false });
    controller.render({ id: "upload", push: false });
    controller.render({ id: "crm", push: false });
    const host = doc.getElementById("appFrameHost");
    assert.equal(host.children.length, 3);
    assert.equal(asks.length, 0); // 上限内では確認しない
    // 拒否: 何も切り替わらない（フレーム・currentAppId・確認回数のみ増加）
    allow = false;
    controller.render({ id: "__cap4", push: true });
    assert.equal(asks.length, 1);
    assert.equal(host.children.length, 3); // 破棄も生成もされていない
    assert.equal(controller.currentAppId, "crm");
    assert.equal(history.pushes.length, 0); // pushState されない
    // 承認: 最古（gallery）を破棄して新規生成
    allow = true;
    controller.render({ id: "__cap4", push: true });
    assert.equal(asks.length, 2);
    assert.match(asks[1], /ギャラリー/);
    assert.match(asks[1], /未保存の変更が失われる可能性/);
    assert.equal(host.children.length, 3); // gallery 除去＋__cap4 追加
    const titles = host.children.map((n) => n.attrs.title);
    assert.equal(titles.includes("ギャラリー"), false);
    assert.equal(titles.includes("テスト4"), true);
  } finally {
    delete APPS.__cap4;
  }
});

test("↻ 再読込: 常に確認（crm の保存状態を外から知る方法がないため）", () => {
  const doc = fakeDoc();
  let asked = 0;
  const controller = createAppController({
    doc, history: fakeHistory(), openTab: () => {},
    confirm: () => { asked += 1; return false; }, // 拒否して src 不変を確かめる
  });
  controller.render({ id: "gallery", push: false });
  const iframe = doc.getElementById("appFrameHost").children[0];
  iframe.contentDocument = { location: { href: "http://127.0.0.1:8789/gallery/" }, title: "" };
  iframe.fire("load");
  iframe.src = "/gallery/?marker"; // 目印
  controller.reload();
  assert.equal(asked, 1);
  assert.equal(iframe.src, "/gallery/?marker"); // 拒否なら再読込されない

  // 承認なら src 再設定で再読込される（loaded 判定が再開する）
  const doc3 = fakeDoc();
  let asked2 = 0;
  const controller3 = createAppController({
    doc: doc3, history: fakeHistory(), openTab: () => {},
    confirm: () => { asked2 += 1; return true; },
  });
  controller3.render({ id: "gallery", push: false });
  const iframe3 = doc3.getElementById("appFrameHost").children[0];
  iframe3.contentDocument = { location: { href: "http://127.0.0.1:8789/gallery/" }, title: "" };
  iframe3.fire("load");
  controller3.reload();
  assert.equal(asked2, 1);
  assert.equal(iframe3.src, "/gallery/"); // src 再設定＝再読込
});

// ---  ---------------------------------

test("controller: 隠れている keep-alive フレームの load/リダイレクトは現在のビューにフォールバックを出さない", () => {
  const doc = fakeDoc();
  const controller = createAppController({ doc, history: fakeHistory(), openTab: () => {} });
  controller.render({ id: "gallery", push: false });
  const host = doc.getElementById("appFrameHost");
  const galleryFrame = host.children[0];
  // 別ビューへ切替（gallery は隠れて keep-alive・currentAppId は upload）
  controller.render({ id: "upload", push: false });
  const uploadFrame = host.children[1];
  // upload が cross-origin リダイレクト → 現在のビューはフォールバック表示
  Object.defineProperty(uploadFrame, "contentDocument", {
    get() { throw new Error("SecurityError"); },
  });
  uploadFrame.fire("load");
  assert.equal(doc.getElementById("appFallback").classes.has("hidden"), false);
  // 隠れている gallery が成功 load しても、現在のフォールバック表示を消さない
  galleryFrame.contentDocument = { location: { href: "http://127.0.0.1:8789/gallery/" }, title: "" };
  galleryFrame.fire("load");
  assert.equal(doc.getElementById("appFallback").classes.has("hidden"), false);
  assert.equal(doc.getElementById("appFrameHost").classes.has("hidden"), true);

  // 隠れているフレームが fallback 判定に至っても「表示」はせず、記録だけする
  const doc2 = fakeDoc();
  const controller2 = createAppController({ doc: doc2, history: fakeHistory(), openTab: () => {} });
  controller2.render({ id: "gallery", push: false });
  const g2 = doc2.getElementById("appFrameHost").children[0];
  controller2.render({ id: "crm", push: false });
  Object.defineProperty(g2, "contentDocument", {
    get() { throw new Error("SecurityError"); },
  });
  g2.fire("load");
  assert.equal(doc2.getElementById("appFallback").classes.has("hidden"), true); // 現在のビューには出さない
  // gallery に戻ると、記録された fallback が反映される（現在のビューには出さず、戻った時点で反映）
  controller2.render({ id: "gallery", push: false });
  assert.equal(doc2.getElementById("appFallback").classes.has("hidden"), false);
  assert.match(doc2.getElementById("appFallbackReason").textContent, /リダイレクト/);
});

// --- cache-busting（?wv=）と版表示 ----------

test("appSrcWithWv: ?wv= を付ける・空値は src 無変更・既存クエリには & で足す", () => {
  assert.equal(appSrcWithWv("/crm/", "20261214-1-123"), "/crm/?wv=20261214-1-123");
  assert.equal(appSrcWithWv("/crm/", ""), "/crm/");
  assert.equal(appSrcWithWv("/crm/", null), "/crm/");
  assert.equal(appSrcWithWv("/gallery/?embed=1", "wv2"), "/gallery/?embed=1&wv=wv2");
  assert.equal(appSrcWithWv("/upload/", "a b"), "/upload/?wv=a%20b"); // encodeURIComponent
});

test("controller: 初期生成の iframe src に ?wv= が付く", () => {
  const doc = fakeDoc();
  const controller = createAppController({ doc, history: fakeHistory(), openTab: () => {}, wv: "V1" });
  controller.render({ kind: "app", id: "crm", push: true });
  const frame = doc.getElementById("appFrameHost").children[0];
  assert.equal(frame.src, "/crm/?wv=V1");
});

test("controller: keep-alive では src を変えない（再描画で同一 iframe・同一 ?wv=）", () => {
  const doc = fakeDoc();
  const controller = createAppController({ doc, history: fakeHistory(), openTab: () => {}, wv: "V1" });
  controller.render({ kind: "app", id: "crm", push: true });
  const frame = doc.getElementById("appFrameHost").children[0];
  const srcBefore = frame.src;
  controller.render({ kind: "page", id: "x", push: true }); // 別ビューへ
  controller.render({ kind: "app", id: "crm", push: true }); // 戻る
  const host = doc.getElementById("appFrameHost");
  assert.equal(host.children.length, 1); // 破棄せず再利用
  assert.equal(host.children[0], frame);
  assert.equal(frame.src, srcBefore); // src 再設定なし（keep-alive 維持）
});

test("controller: ↻ 再読込で ?wv= が新しい値に変わる（wvForReload）", () => {
  const doc = fakeDoc();
  let next = 100;
  const controller = createAppController({
    doc, history: fakeHistory(), openTab: () => {}, confirm: () => true,
    wv: "V1", wvForReload: () => String(next++),
  });
  controller.render({ kind: "app", id: "crm", push: true });
  const frame = doc.getElementById("appFrameHost").children[0];
  assert.equal(frame.src, "/crm/?wv=V1");
  controller.reload();
  assert.equal(frame.src, "/crm/?wv=100");
  controller.reload();
  assert.equal(frame.src, "/crm/?wv=101"); // 再読込ごとに新しい値
});

test("controller: ↻ 再読込を拒否すると src は不変（wv も据え置き）", () => {
  const doc = fakeDoc();
  const controller = createAppController({
    doc, history: fakeHistory(), openTab: () => {}, confirm: () => false,
    wv: "V1", wvForReload: () => "999",
  });
  controller.render({ kind: "app", id: "crm", push: true });
  const frame = doc.getElementById("appFrameHost").children[0];
  controller.reload();
  assert.equal(frame.src, "/crm/?wv=V1");
});

test("版の一致性: web/index.html の ?v= は app.js の APP_VERSION とすべて同じ", () => {
  const read = (rel) => readFileSync(fileURLToPath(new URL(rel, import.meta.url)), "utf8");
  const html = read("../../web/index.html");
  const appJs = read("../../web/app.js");
  const declared = /export const APP_VERSION = "(\d{8}-\d+)"/.exec(appJs);
  assert.ok(declared, "app.js に APP_VERSION 定数が見つからない");
  const allLiterals = [...html.matchAll(/v=(\d{8}-\d+)/g)].map((m) => m[1]);
  const literals = [...new Set(allLiterals)];
  assert.deepEqual(literals, [declared[1]], "index.html の ?v= が APP_VERSION とずれている");
  assert.ok(allLiterals.length >= 2, "index.html の ?v= 参照が少なすぎる（style.css・app.js 必須）");
});

// --- （/ /）---
test("pickDiscardFrame: 現在表示中の画面を避けて裏側の最古を選ぶ", () => {
  const frames = new Map();
  frames.set("gallery", { appId: "gallery", lastUsed: 1 });
  frames.set("crm", { appId: "crm", lastUsed: 2 });
  frames.set("upload", { appId: "upload", lastUsed: 3 });
  assert.equal(pickDiscardFrame(frames, "upload").appId, "gallery");
  assert.equal(pickDiscardFrame(frames, "gallery").appId, "crm");
  // すべてが現在の画面しかない場合（実運用では起きない）は oldestFrame へフォールバック
  const only = new Map([["a", { appId: "a", lastUsed: 1 }]]);
  assert.equal(pickDiscardFrame(only, "a").appId, "a");
});

test("破棄確認の文言: 裏側画面と現在の画面の保持を明示する", () => {
  const doc = fakeDoc();
  const asks = [];
  const controller = createAppController({
    doc, history: fakeHistory(), openTab: () => {},
    confirm: (message) => { asks.push(message); return true; },
  });
  APPS.__cap5 = { name: "テスト5", src: "/t5/" };
  try {
    controller.render({ id: "gallery", push: false });
    controller.render({ id: "upload", push: false });
    controller.render({ id: "crm", push: false });
    controller.render({ id: "__cap5", push: true });
    assert.equal(asks.length, 1);
    assert.match(asks[0], /ギャラリー/); // 破棄される裏側の画面
    assert.match(asks[0], /顧客管理/);   // 現在の画面は残る旨
    assert.match(asks[0], /裏側画面/);
    assert.match(asks[0], /未保存の変更が失われる可能性/);
  } finally {
    delete APPS.__cap5;
  }
});

test("← 戻る: onBack を呼ぶ", () => {
  const doc = fakeDoc();
  let back = 0;
  const controller = createAppController({
    doc, history: fakeHistory(), openTab: () => {},
    onBack: () => { back += 1; },
  });
  controller.render({ id: "upload", push: false });
  doc.getElementById("appBackButton").fire("click");
  assert.equal(back, 1);
});

test("parsePageHash: #/<page-id> のディープリンク", async () => {
  const { parsePageHash } = await import("../../web/app.js");
  assert.equal(parsePageHash("#/abc-123"), "abc-123");
  assert.equal(parsePageHash("#/"), null);
  assert.equal(parsePageHash("#/app/crm"), null);
  assert.equal(parsePageHash("#/office/x"), null);
  assert.equal(parsePageHash(""), null);
  assert.equal(parsePageHash(undefined), null);
  assert.equal(parsePageHash("#/%E8%A8%AD%E5%AE%9A"), "設定");
});

test("classifyFileKind: ファイル種類の自動振り分け", async () => {
  const { classifyFileKind } = await import("../../web/app.js");
  assert.equal(classifyFileKind("図.odg"), "office");
  assert.equal(classifyFileKind("表.ODS"), "office");
  assert.equal(classifyFileKind("メモ.docx"), "office");
  assert.equal(classifyFileKind("写真.PNG"), "image");
  assert.equal(classifyFileKind("報告.pdf"), "pdf");
  assert.equal(classifyFileKind("音源.mp3"), "other");
  assert.equal(classifyFileKind("archive.zip"), "other");
  assert.equal(classifyFileKind("拡張子なし"), "other");
});
