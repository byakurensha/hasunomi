// B: ページ切替の集約テスト。表示部品 × 経路の組合せで
// 「開いた状態から各経路で移動したら全部消える」ことを網羅確認する。
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs/promises";
import { DISPLAY_PARTS, DYNAMIC_PARTS, ROUTES, resetDisplayParts, switchView, targetForRoute } from "../../web/nav.js";

function fakeDoc() {
  const parts = {};
  for (const id of [...DISPLAY_PARTS, ...DYNAMIC_PARTS]) {
    const part = { hidden: false };
    part.classList = {
      add(cls) { if (cls === "hidden") part.hidden = true; },
      remove(cls) { if (cls === "hidden") part.hidden = false; },
      contains(cls) { return cls === "hidden" ? part.hidden : false; },
    };
    parts[id] = part;
  }
  return { parts, getElementById: (id) => parts[id] || null };
}

test("resetDisplayParts は全表示部品を既定状態（隠す）に戻す", () => {
  const doc = fakeDoc();
  resetDisplayParts(doc);
  for (const id of [...DISPLAY_PARTS, ...DYNAMIC_PARTS]) {
    assert.equal(doc.parts[id].hidden, true, id);
  }
});

test("表示部品 × 経路: 各経路の切替で全部品がリセットされ、描画は 1 回だけ", () => {
  for (const route of ROUTES) {
    const doc = fakeDoc();
    let renders = 0;
    const ctx = { doc, render: () => { renders += 1; } };
    const target = targetForRoute(route, { pageId: "p1", date: "2026-12-13", push: true });
    switchView(target, ctx);
    assert.equal(renders, 1, route);
    for (const id of [...DISPLAY_PARTS, ...DYNAMIC_PARTS]) {
      assert.equal(doc.parts[id].hidden, true, `${route}/${id}`);
    }
  }
});

test("開いていた部品からでもリセットされる（逆順で開いた想定）", () => {
  const doc = fakeDoc();
  const ids = [...DISPLAY_PARTS, ...DYNAMIC_PARTS];
  for (const id of ids) doc.parts[id].hidden = false; // 全部開いた状態
  switchView(targetForRoute("archive", {}), { doc, render: () => {} });
  for (const id of ids) assert.equal(doc.parts[id].hidden, true, id);
});

test("経路 → ターゲットの対応", () => {
  assert.equal(targetForRoute("tree", { pageId: "x" }).kind, "page");
  assert.equal(targetForRoute("breadcrumb", { pageId: "x" }).kind, "page");
  assert.equal(targetForRoute("search", { pageId: "x" }).kind, "page");
  assert.equal(targetForRoute("daily", { date: "2026-12-13" }).kind, "daily");
  assert.equal(targetForRoute("archive", {}).kind, "archive");
  assert.equal(targetForRoute("system", { pageId: "system-map" }).kind, "system");
  assert.equal(targetForRoute("popstate", { mode: "archive" }).kind, "archive");
  assert.equal(targetForRoute("popstate", { mode: "system", pageId: "system-map" }).kind, "system");
  assert.equal(targetForRoute("popstate", { mode: "page", pageId: "x" }).kind, "page");
  assert.equal(targetForRoute("popstate", {}).kind, "page");
  assert.equal(targetForRoute("unknown", {}).kind, "page");
});

test("DISPLAY_PARTS の静的な ID は index.html に実在する（mergePanel は動的生成）", async () => {
  const html = await fs.readFile(new URL("../../web/index.html", import.meta.url), "utf8");
  for (const id of DISPLAY_PARTS) {
    assert.ok(html.includes(`id="${id}"`), id);
  }
  assert.ok(!DISPLAY_PARTS.includes("mergePanel")); // 動的生成は DYNAMIC_PARTS 側
});