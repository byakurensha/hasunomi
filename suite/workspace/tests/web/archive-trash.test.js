// アーカイブ画面の Office 文書（ゴミ箱）テスト。
// DOM は偽 document（office.test.js と同じ方式）。
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { initSidebar, renderOfficeArchiveRows, refreshArchiveOfficeList } from "../../web/sidebar.js";

function fakeNode(tag) {
  const node = {
    tagName: tag,
    children: [],
    listeners: {},
    dataset: {},
    attrs: {},
    textContent: "",
    type: "",
    draggable: false,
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
    fire(type, event) {
      for (const fn of node.listeners[type] || []) fn(event || {});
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
    createElement(tag) {
      return fakeNode(tag);
    },
    querySelector(sel) {
      if (!nodes.has(sel)) nodes.set(sel, fakeNode("div"));
      return nodes.get(sel);
    },
    querySelectorAll() {
      return [];
    },
  };
}

function collectText(node) {
  let text = node.textContent || "";
  for (const child of node.children) text += collectText(child);
  return text;
}

function findButton(node) {
  if (node.tagName === "button") return node;
  for (const child of node.children) {
    const found = findButton(child);
    if (found) return found;
  }
  return null;
}

const SAMPLE_FILES = [
  { id: "f1", name: "文書A", kind: "docx", page_title: "ページX",
    archived_at: "2026-12-16T02:00:00.000000+09:00" },
  { id: "f2", name: "表B", kind: "xlsx", page_title: null,
    archived_at: "2026-12-16T01:30:00.000000+09:00" },
];

test("アーカイブ画面: Office 文書（ゴミ箱）が行として出る（名前・種類・元ページ・日時）", () => {
  const doc = fakeDoc();
  globalThis.document = doc;
  initSidebar({});
  const host = doc.querySelector("#archiveOfficeList");
  renderOfficeArchiveRows(host, SAMPLE_FILES);
  assert.equal(host.children.length, 2);
  const row0 = collectText(host.children[0]);
  assert.ok(row0.includes("文書A"), row0);
  assert.ok(row0.includes("docx"), row0);
  assert.ok(row0.includes("ページX"), row0);
  assert.ok(row0.includes("2026-12-16 02:00"), row0);
  const row1 = collectText(host.children[1]);
  assert.ok(row1.includes("表B"), row1);
  assert.ok(row1.includes("xlsx"), row1);
  // page_title が無ければ「—」
  assert.ok(row1.includes("—"), row1);
});

test("アーカイブ画面: 復元ボタンで hooks.onRestoreOfficeFile が発火する", () => {
  const doc = fakeDoc();
  globalThis.document = doc;
  let restored = null;
  initSidebar({ onRestoreOfficeFile: (id) => { restored = id; } });
  const host = doc.querySelector("#archiveOfficeList");
  renderOfficeArchiveRows(host, SAMPLE_FILES);
  const button = findButton(host.children[0]);
  assert.ok(button, "復元ボタンが見つからない");
  button.fire("click");
  assert.equal(restored, "f1");
});

test("アーカイブ画面: ゴミ箱が空のときの表示", () => {
  const doc = fakeDoc();
  globalThis.document = doc;
  initSidebar({});
  const host = doc.querySelector("#archiveOfficeList");
  renderOfficeArchiveRows(host, []);
  assert.ok(collectText(host).includes("ゴミ箱は空です"));
});

test("アーカイブ画面: refreshArchiveOfficeList が ?archived=1 を取りに行く", async () => {
  const doc = fakeDoc();
  globalThis.document = doc;
  const calls = [];
  globalThis.fetch = async (url) => {
    calls.push(String(url));
    return { ok: true, json: async () => ({ ok: true, files: SAMPLE_FILES }) };
  };
  initSidebar({});
  const host = doc.querySelector("#archiveOfficeList");
  await refreshArchiveOfficeList();
  assert.equal(calls.length, 1);
  assert.ok(calls[0].includes("/api/v2/files?archived=1"), calls[0]);
  assert.equal(host.children.length, 2);
  assert.ok(collectText(host).includes("文書A"));
});

test("index.html にゴミ箱欄（#archiveOfficeList）がある", () => {
  const html = readFileSync(new URL("../../web/index.html", import.meta.url), "utf8");
  assert.ok(html.includes('id="archiveOfficeList"'));
});