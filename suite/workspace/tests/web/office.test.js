// Office 編集ビュー・office_file ブロック・/ メニュー項目のテスト。
// 既定は新しいタブで全面編集（office.html）・lang=ja・
// 狭い幅の ui_defaults（サイドバー閉）・ディープリンクは案内、に対応。
// DOM は偽 document（app-view.test.js と同じ方式＋form.submit/append/className 同期）。
import test from "node:test";
import assert from "node:assert/strict";
import {
  officeHash, parseOfficeHash, buildEmbedFields, buildEmbedActionUrl,
  createOfficeController, officeTabUrl, openOfficeTab, NARROW_UI_DEFAULTS, isNarrowViewport,
} from "../../web/office-view.js";
import { targetForRoute, DISPLAY_PARTS, resetDisplayParts } from "../../web/nav.js";
import { blockTypeMap } from "../../web/blocks/index.js";
import officeFile, { kindIcon } from "../../web/blocks/office_file.js";
import { OFFICE_MENU_ITEMS } from "../../web/slash.js";

function fakeNode(tag) {
  const node = {
    tagName: tag,
    children: [],
    listeners: {},
    dataset: {},
    attrs: {},
    textContent: "",
    href: "",
    title: "",
    src: "",
    name: "",
    action: "",
    method: "",
    target: "",
    type: "",
    value: "",
    download: "",
    rel: "",
    disabled: false,
    parentNode: null,
    submitted: 0,
    classes: new Set(),
    addEventListener(type, fn) {
      (node.listeners[type] ||= []).push(fn);
    },
    appendChild(child) {
      child.parentNode = node;
      node.children.push(child);
      return child;
    },
    append(...children) {
      for (const child of children) node.appendChild(child);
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
    submit() {
      node.submitted += 1;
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
  // className の代入を classes に同期する（helpers.js の el() は className を使う）
  Object.defineProperty(node, "className", {
    get() {
      return [...node.classes].join(" ");
    },
    set(value) {
      node.classes.clear();
      for (const c of String(value).split(/\s+/).filter(Boolean)) node.classes.add(c);
    },
  });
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

// 非同期ハンドラ（editStart 等）を待つ
const tick = () => new Promise((resolve) => setTimeout(resolve, 0));

// --- ハッシュ・フォーム項目 -------------------------------------------------

test("officeHash / parseOfficeHash: #/office/<id> のみ受理・往復", () => {
  assert.equal(officeHash("abc123"), "#/office/abc123");
  assert.equal(parseOfficeHash(officeHash("abc123")), "abc123");
  assert.equal(parseOfficeHash("#/office/a b"), "a b"); // エンコード往復
  assert.equal(parseOfficeHash("#/app/gallery"), null);
  assert.equal(parseOfficeHash("#/office/"), null);
  assert.equal(parseOfficeHash(""), null);
  assert.equal(parseOfficeHash(null), null);
});

test("buildEmbedFields: Collabora 標準の WOPISrc・access_token", () => {
  assert.deepEqual(
    buildEmbedFields("http://127.0.0.1:8789/wopi/files/f1", "tok"),
    { WOPISrc: "http://127.0.0.1:8789/wopi/files/f1", access_token: "tok" },
  );
  assert.deepEqual(buildEmbedFields(null, null), { WOPISrc: "", access_token: "" });
});

test("buildEmbedFields: narrow のとき ui_defaults でサイドバーを閉じる", () => {
  const fields = buildEmbedFields("w", "t", { narrow: true });
  assert.equal(fields.ui_defaults, NARROW_UI_DEFAULTS);
  assert.equal(NARROW_UI_DEFAULTS,
    "TextSidebar=false;SpreadsheetSidebar=false;PresentationSidebar=false");
  // 広い幅では付けない
  assert.equal(buildEmbedFields("w", "t", { narrow: false }).ui_defaults, undefined);
  assert.equal(buildEmbedFields("w", "t").ui_defaults, undefined);
});

test("buildEmbedActionUrl: lang=ja を付けられる（Collabora の UI 言語）", () => {
  const base = "https://example.test/office/browser/38e5d6ebeb/cool.html?";
  const wopisrc = "http://127.0.0.1:8789/wopi/files/f1";
  assert.equal(
    buildEmbedActionUrl(base, wopisrc, { lang: "ja" }),
    `${base}WOPISrc=${encodeURIComponent(wopisrc)}&lang=ja`,
  );
  // 既存クエリありでも & で足す
  assert.equal(
    buildEmbedActionUrl("https://example.test/office/browser/x/cool.html?a=1", wopisrc, { lang: "ja" }),
    `https://example.test/office/browser/x/cool.html?a=1&WOPISrc=${encodeURIComponent(wopisrc)}&lang=ja`,
  );
  // lang 未指定なら従来どおり
  assert.equal(buildEmbedActionUrl(base, wopisrc), `${base}WOPISrc=${encodeURIComponent(wopisrc)}`);
  // access_token は action に含めない（本文のまま）
  assert.ok(!buildEmbedActionUrl(base, wopisrc, { lang: "ja" }).includes("access_token"));
});

test("officeTabUrl / openOfficeTab: 新しいタブの全面編集ページ", () => {
  // node（location/window 無し）ではプレフィックス空・window.open は null
  assert.equal(officeTabUrl("f1"), "/office.html?file=f1");
  assert.equal(officeTabUrl("a b"), "/office.html?file=a%20b");
  assert.equal(openOfficeTab("f1"), null);
  // window.open がある環境では URL を _blank で開く
  const opened = [];
  globalThis.window = { open: (url, name) => { opened.push({ url, name }); return { ok: true }; } };
  try {
    assert.deepEqual(openOfficeTab("f1"), { ok: true });
    assert.deepEqual(opened, [{ url: "/office.html?file=f1", name: "_blank" }]);
  } finally {
    delete globalThis.window;
  }
});

test("isNarrowViewport: window 無しは false・768px 未満のみ true", () => {
  assert.equal(isNarrowViewport(), false);
  globalThis.window = { innerWidth: 390 };
  try { assert.equal(isNarrowViewport(), true); } finally { delete globalThis.window; }
  globalThis.window = { innerWidth: 1280 };
  try { assert.equal(isNarrowViewport(), false); } finally { delete globalThis.window; }
  globalThis.window = { innerWidth: 768 };
  try { assert.equal(isNarrowViewport(), false); } finally { delete globalThis.window; }
});

// --- nav: office 経路 -------------------------------------------------------

test("targetForRoute: office 経路と popstate の mode=office", () => {
  const t = targetForRoute("office", { fileId: "f1", push: true });
  assert.equal(t.kind, "office");
  assert.equal(t.id, "f1");
  assert.equal(t.push, true);
  const p = targetForRoute("popstate", { mode: "office", fileId: "f1" });
  assert.equal(p.kind, "office");
  assert.equal(p.id, "f1");
  assert.equal(p.push, false);
});

test("DISPLAY_PARTS に officeView があり resetDisplayParts で隠れる", () => {
  assert.ok(DISPLAY_PARTS.includes("officeView"));
  const doc = fakeDoc();
  const view = doc.getElementById("officeView");
  resetDisplayParts(doc);
  assert.ok(view.classList.contains("hidden"));
});

// --- officeController: 案内（既定は新しいタブ）・中央ビュー・フォールバック ----

// 案内の「中央ビューで開く」ボタンを探す（host の子 = 案内 div → actions の button）。
function centerButtonOf(doc) {
  const host = doc.getElementById("officeFrameHost");
  const guidance = host.children.find((c) => c.classes.has("office-guidance"));
  assert.ok(guidance, "案内がある");
  const actions = guidance.children.find((c) => c.classes.has("office-file-actions"));
  return actions.children.find((c) => c.textContent === "中央ビューで開く");
}

test("controller.render: 既定は新しいタブ方式の案内（editStart は呼ばない）", async () => {
  const doc = fakeDoc();
  const history = fakeHistory();
  let closed = 0;
  const calls = [];
  const controller = createOfficeController({
    doc,
    history,
    onClose: () => { closed += 1; },
    api: {
      editStart: async (fileId) => { calls.push(fileId); return { editor_url: "/o", wopisrc: "w", access_token: "t" }; },
      getMeta: async () => ({ file: { name: "報告書.docx" } }),
    },
  });
  await controller.render({ kind: "office", id: "f1", push: true });
  assert.deepEqual(calls, []); // 案内だけ。editStart は「中央ビューで開く」まで呼ばない
  assert.equal(history.pushes.length, 1);
  assert.deepEqual(history.pushes[0].state, { mode: "office", fileId: "f1" });
  assert.equal(history.pushes[0].url, "#/office/f1");
  assert.equal(doc.getElementById("officeViewName").textContent, "報告書.docx");
  const host = doc.getElementById("officeFrameHost");
  assert.ok(host.children.some((c) => c.classes.has("office-guidance")));
  assert.ok(doc.getElementById("officeFallback").classList.contains("hidden"));
});

test("controller: 「中央ビューで開く」で POST フォーム＋iframe を作り submit する", async () => {
  const doc = fakeDoc();
  const history = fakeHistory();
  let closed = 0;
  const calls = [];
  const controller = createOfficeController({
    doc,
    history,
    onClose: () => { closed += 1; },
    api: {
      editStart: async (fileId) => {
        calls.push(fileId);
        return {
          editor_url: "/office/cool/ws/x",
          wopisrc: `http://127.0.0.1:8789/wopi/files/${fileId}`,
          access_token: "tok-1",
        };
      },
      getMeta: async () => ({ file: { name: "報告書.docx" } }),
    },
  });
  await controller.render({ kind: "office", id: "f1", push: true });
  centerButtonOf(doc).fire("click");
  await tick(); // 非同期 editStart を待つ
  assert.deepEqual(calls, ["f1"]);
  // ページ系部品は隠れ、officeView は出る
  assert.ok(doc.getElementById("pageHeader").classList.contains("hidden"));
  assert.ok(doc.getElementById("editor").classList.contains("hidden"));
  assert.ok(doc.getElementById("tocPanel").classList.contains("hidden"));
  assert.ok(doc.getElementById("editorToolbar").classList.contains("hidden"));
  assert.ok(!doc.getElementById("officeView").classList.contains("hidden"));
  // フォールバックは隠れたまま・案内は隠れる
  assert.ok(doc.getElementById("officeFallback").classList.contains("hidden"));
  const host = doc.getElementById("officeFrameHost");
  assert.ok(host.children.find((c) => c.classes.has("office-guidance")).classList.contains("hidden"));
  const [form, iframe] = host.children.filter((c) => c.tagName === "form" || c.tagName === "iframe");
  assert.equal(form.tagName, "form");
  // WOPISrc は action（cool.html のクエリ）へエンコードして付く・lang=ja も付く
  assert.equal(form.action,
    `/office/cool/ws/x?WOPISrc=${encodeURIComponent("http://127.0.0.1:8789/wopi/files/f1")}&lang=ja`);
  assert.equal(form.method, "post");
  assert.equal(form.target, iframe.name);
  assert.equal(form.submitted, 1);
  const inputs = form.children;
  assert.equal(inputs.length, 2); // 広い幅（node: window 無し）では ui_defaults なし
  assert.equal(inputs[0].name, "WOPISrc");
  assert.equal(inputs[0].value, "http://127.0.0.1:8789/wopi/files/f1");
  assert.equal(inputs[1].name, "access_token");
  assert.equal(inputs[1].value, "tok-1");
  assert.equal(iframe.tagName, "iframe");
  // 閉じる → onClose。かつ編集セッション終了（iframe を about:blank へ。
  // 修正: keep-alive のまま閉じると WOPI ロックが解放されなかった）
  const iframeNode = host.children.filter((c) => c.tagName === "iframe")[0];
  doc.getElementById("officeCloseButton").fire("click");
  assert.equal(closed, 1);
  assert.equal(iframeNode.src, "about:blank");
});

test("controller.close: 閉じた後の再表示は新しい iframe を作り直す（セッション再開）", async () => {
  const doc = fakeDoc();
  const history = fakeHistory();
  let closed = 0;
  const controller = createOfficeController({
    doc,
    history,
    onClose: () => { closed += 1; },
    api: {
      editStart: async (fileId) => ({
        editor_url: "/office/cool/ws/x?",
        wopisrc: `http://127.0.0.1:8789/wopi/files/${fileId}`,
        access_token: "tok-1",
      }),
      getMeta: async () => ({ file: { name: "報告書.docx" } }),
    },
  });
  await controller.render({ kind: "office", id: "f1", push: false });
  centerButtonOf(doc).fire("click");
  await tick();
  const host = doc.getElementById("officeFrameHost");
  const firstIframe = host.children.filter((c) => c.tagName === "iframe")[0];
  controller.close();
  assert.equal(closed, 1);
  // 再表示: frames が消えているので案内 → 中央ビューを開き直すと新しい iframe
  await controller.render({ kind: "office", id: "f1", push: false });
  assert.ok(host.children.some((c) => c.classes.has("office-guidance")));
  centerButtonOf(doc).fire("click");
  await tick();
  const iframes = host.children.filter((c) => c.tagName === "iframe");
  assert.equal(iframes.length, 2);
  assert.notEqual(iframes[1], firstIframe);
});

test("controller.render: editStart 失敗（編集エンジン停止中）はフォールバック表示", async () => {
  const doc = fakeDoc();
  const controller = createOfficeController({
    doc,
    history: fakeHistory(),
    onClose: () => {},
    api: {
      editStart: async () => {
        throw new Error("編集エンジン停止中");
      },
    },
  });
  await controller.render({ kind: "office", id: "f1", push: false });
  // 案内までは出ず、editStart 失敗は「中央ビューで開く」クリック時
  assert.ok(doc.getElementById("officeFrameHost").children.some((c) => c.classes.has("office-guidance")));
  assert.ok(doc.getElementById("officeFallback").classList.contains("hidden"));
  centerButtonOf(doc).fire("click");
  await tick();
  const fallback = doc.getElementById("officeFallback");
  assert.ok(!fallback.classList.contains("hidden"));
  assert.equal(doc.getElementById("officeFallbackReason").textContent, "編集エンジン停止中");
  assert.ok(doc.getElementById("officeFrameHost").classList.contains("hidden"));
  // フォールバックの閉じるボタンも onClose する
  let closed = 0;
  const doc2 = fakeDoc();
  const controller2 = createOfficeController({
    doc: doc2,
    history: fakeHistory(),
    onClose: () => { closed += 1; },
    api: { editStart: async () => ({ editor_url: "/o", wopisrc: "w", access_token: "t" }) },
  });
  await controller2.render({ kind: "office", id: "f2", push: false });
  doc2.getElementById("officeFallbackClose").fire("click");
  assert.equal(closed, 1);
});

test("controller: keep-alive（中央ビューの再表示で iframe は作り直さない・submit も再送しない）", async () => {
  const doc = fakeDoc();
  const calls = [];
  const controller = createOfficeController({
    doc,
    history: fakeHistory(),
    onClose: () => {},
    api: {
      editStart: async (fileId) => {
        calls.push(fileId);
        return { editor_url: "/o", wopisrc: `w-${fileId}`, access_token: `t-${fileId}` };
      },
    },
  });
  await controller.render({ kind: "office", id: "f1", push: false });
  centerButtonOf(doc).fire("click");
  await tick();
  const host = doc.getElementById("officeFrameHost");
  const firstForm = host.children.find((c) => c.tagName === "form");
  const firstIframe = host.children.find((c) => c.tagName === "iframe");
  // 別文書 → 案内（f1 の iframe は隠れるだけ）
  await controller.render({ kind: "office", id: "f2", push: false });
  assert.ok(firstIframe.classList.contains("hidden"));
  assert.ok(host.children.some((c) => c.classes.has("office-guidance")));
  // f1 に戻る → 中央ビューのセッションをそのまま再表示（editStart 呼ばない・submit 再送しない）
  await controller.render({ kind: "office", id: "f1", push: false });
  assert.equal(firstForm.submitted, 1);
  assert.ok(!firstIframe.classList.contains("hidden"));
  assert.equal(calls.length, 1);
  const visibleIframes = host.children.filter(
    (c) => c.tagName === "iframe" && !c.classList.contains("hidden"));
  assert.equal(visibleIframes.length, 1);
  assert.equal(visibleIframes[0], firstIframe);
});

// --- office_file ブロック ----------------------------------------------------

test("office_file: 登録・menuHidden・create/serialize/convert", () => {
  assert.ok(blockTypeMap.has("office_file"));
  const definition = blockTypeMap.get("office_file");
  assert.equal(definition.label, "ファイル（Office）");
  assert.equal(definition.menuHidden, true); // / メニューには出ない（slash の office 項目を使う）
  assert.deepEqual(officeFile.create(), { type: "office_file", text: "", data: {} });
  const serialized = officeFile.serialize({ type: "office_file", text: "n", data: { file_id: "f1" }, id: "x" });
  assert.deepEqual(Object.keys(serialized).sort(), ["data", "text", "type"]);
  assert.equal(serialized.data.file_id, "f1");
  const toText = officeFile.convert({ type: "office_file", text: "n", data: {} }, "text");
  assert.equal(toText.type, "text");
  assert.equal(officeFile.convert({ type: "office_file", text: "n", data: {} }, "heading"), null);
});

test("kindIcon: 種類ごとのアイコン", () => {
  assert.equal(kindIcon("docx"), "📄");
  assert.equal(kindIcon("odt"), "📄");
  assert.equal(kindIcon("xlsx"), "📊");
  assert.equal(kindIcon("ods"), "📊");
  assert.equal(kindIcon("pptx"), "📽️");
  assert.equal(kindIcon("odp"), "📽️");
  assert.equal(kindIcon("unknown"), "📎");
  assert.equal(kindIcon(null), "📎");
});

test("OFFICE_MENU_ITEMS: 新規 文書/表計算/プレゼン＋Office ファイルを追加の 4 項目", () => {
  assert.equal(OFFICE_MENU_ITEMS.length, 4);
  assert.deepEqual(OFFICE_MENU_ITEMS.map((item) => item.type),
    ["office_new_docx", "office_new_xlsx", "office_new_pptx", "office_add"]);
  assert.deepEqual(OFFICE_MENU_ITEMS.map((item) => item.title),
    ["新規 文書", "新規 表計算", "新規 プレゼン", "Office ファイルを追加"]);
});

test("office_file render: file_id 無しはプレースホルダー（document スタブ）", () => {
  const doc = fakeDoc();
  globalThis.document = doc;
  try {
    const wrap = officeFile.render({ type: "office_file", text: "", data: {} }, { index: 0 });
    const placeholder = wrap.children.find((c) => c.classes.has("office-placeholder"));
    assert.ok(placeholder, "プレースホルダーがある");
    assert.ok(placeholder.textContent.includes("未連結"));
  } finally {
    delete globalThis.document;
  }
});

test("office_file render: file_id ありはボタン 4 つ＋Drive に保管控件・開いて編集・プレビュー開閉", () => {
  const doc = fakeDoc();
  globalThis.document = doc;
  let edited = null;
  try {
    const wrap = officeFile.render(
      { type: "office_file", text: "報告書", data: { file_id: "f1", kind: "docx", name: "報告書.docx" } },
      { index: 0, onOfficeEdit: (id) => { edited = id; } },
    );
    const actions = wrap.children.find((c) => c.classes.has("office-file-actions"));
    assert.ok(actions);
    // 旧「Drive に書き出し」は共通控件に置き換え
    // （actions は 編集・プレビュー・DL・履歴の 4 つ）。
    assert.equal(actions.children.length, 4);
    const buttons = actions.children.filter((c) => c.tagName === "button");
    assert.equal(buttons.length, 3); // DL は <a>
    buttons[0].fire("click"); // 開いて編集（window 無し→従来経路のフォールバック）
    assert.equal(edited, "f1");
    // プレビュー開閉（src は相対 URL・fetch しない）
    const previewButton = buttons[1];
    previewButton.fire("click");
    const previewBox = wrap.children.find((c) => c.classes.has("office-preview"));
    assert.ok(previewBox);
    assert.ok(!previewBox.classList.contains("hidden"));
    assert.ok(previewBox.children[0].src.includes("/preview"));
    previewButton.fire("click");
    assert.ok(previewBox.classList.contains("hidden"));
    // Drive に保管控件（共通・suggest→確認→save は api 経由のためここでは存在のみ）
    const driveControl = wrap.children.find((c) => c.classes.has("drive-save-control"));
    assert.ok(driveControl, "Drive に保管控件がある");
    const trigger = driveControl.children.find((c) => c.tagName === "button");
    assert.ok(trigger);
    assert.equal(trigger.textContent, "Drive に保管");
  } finally {
    delete globalThis.document;
  }
});

test("office_file: 「開いて編集」は新しいタブを開き、フォーカス復帰でメタ更新", () => {
  const doc = fakeDoc();
  globalThis.document = doc;
  const opened = [];
  const focusHandlers = [];
  globalThis.window = {
    open: (url, name) => { opened.push({ url, name }); return { ok: true }; },
    addEventListener: (type, fn, opts) => { if (type === "focus") focusHandlers.push({ fn, opts }); },
  };
  let edited = null;
  try {
    const wrap = officeFile.render(
      { type: "office_file", text: "報告書", data: { file_id: "f1", kind: "docx", name: "報告書.docx" } },
      { index: 0, onOfficeEdit: (id) => { edited = id; } },
    );
    const actions = wrap.children.find((c) => c.classes.has("office-file-actions"));
    const buttons = actions.children.filter((c) => c.tagName === "button");
    buttons[0].fire("click"); // 開いて編集
    assert.equal(edited, null); // 中央ビュー経路は使わない
    assert.deepEqual(opened, [{ url: "/office.html?file=f1", name: "_blank" }]);
    assert.equal(focusHandlers.length, 1); // タブから戻った時のメタ更新（once）
    assert.equal(focusHandlers[0].opts?.once, true);
    assert.equal(typeof focusHandlers[0].fn, "function");
  } finally {
    delete globalThis.window;
    delete globalThis.document;
  }
});