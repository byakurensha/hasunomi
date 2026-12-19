// 3-way マージ検査（現行 Tests/app_save_logic.test.mjs の ⑪〜⑰・㉘〜㉟・㉡ 等を移植、）。
// 旧テストは vm サンドボックスで app.js 全体を駆動していたが、v2 は純関数＋依存注入で同等の検査を行う。
import test from "node:test";
import assert from "node:assert/strict";
import { mergeBlocks, blockKey, describeServerChanges, addServerChange } from "../../web/merge.js";
import { createConflictResolver } from "../../web/conflict.js";
import { state, clone } from "../../web/state.js";
import { createSaveQueue } from "../../web/save-queue.js";

const B = (text) => ({ type: "text", text, data: {} });

// 旧テストの check(label, actual, expected) 相当（node:assert で 1 検査 = 1 呼出）。
function check(actual, expected) {
  assert.deepStrictEqual(actual, expected);
}

test("⑪ サーバが追記・こちらが別の場所を編集 → 自動統合（競合なし）", () => {
  const base = [B("A"), B("B")];
  const mine = [B("A"), B("B を自分が編集")];
  const theirs = [B("A"), B("B"), B("サーバが追記")];
  const merged = mergeBlocks(base, mine, theirs);
  check(merged.conflicts.length, 0); // 競合なし
  check(merged.blocks.map((b) => b.text), ["A", "B を自分が編集", "サーバが追記"]); // 両方残る
});

test("⑫ 同じブロックを両方が変更 → 競合 1 件・選択で切り替わる", () => {
  const base = [B("A"), B("B")];
  const mine = [B("A"), B("自分の版")];
  const theirs = [B("A"), B("サーバの版")];
  const merged = mergeBlocks(base, mine, theirs);
  check(merged.conflicts.length, 1);
  check(merged.blocks.map((b) => b.text), ["A", "自分の版"]); // 既定は自分の版
  check(mergeBlocks(base, mine, theirs, { 0: "theirs" }).blocks.map((b) => b.text), ["A", "サーバの版"]);
  check(mergeBlocks(base, mine, theirs, { 0: "both" }).blocks.map((b) => b.text), ["A", "自分の版", "サーバの版"]);
});

test("⑬ 同じ変更を両方がした場合は競合にしない", () => {
  const base = [B("A"), B("B")];
  const merged = mergeBlocks(base, [B("A"), B("同じ")], [B("A"), B("同じ")]);
  check(merged.conflicts.length, 0);
  check(merged.blocks.map((b) => b.text), ["A", "同じ"]); // 1 回だけ入る
});

test("⑭ サーバの削除（自分が触っていない）は削除として取り込む", () => {
  const base = [B("A"), B("B"), B("C")];
  const merged = mergeBlocks(base, [B("A"), B("B"), B("C")], [B("A"), B("C")]);
  check(merged.conflicts.length, 0);
  check(merged.blocks.map((b) => b.text), ["A", "C"]); // B が消える
});

test("⑮ 自分が編集したブロックをサーバが削除 → 競合（黙って消さない）", () => {
  const base = [B("A"), B("B")];
  const merged = mergeBlocks(base, [B("A"), B("B 編集")], [B("A")]);
  check(merged.conflicts.length, 1);
  check(merged.blocks.map((b) => b.text), ["A", "B 編集"]); // 既定は自分の版
});

test("⑯ 離れた位置への挿入は両方取り込む", () => {
  const base = [B("A"), B("B"), B("C")];
  const mine = [B("自分の挿入"), B("A"), B("B"), B("C")];
  const theirs = [B("A"), B("B"), B("C"), B("サーバの挿入")];
  const merged = mergeBlocks(base, mine, theirs);
  check(merged.conflicts.length, 0);
  check(merged.blocks.map((b) => b.text), ["自分の挿入", "A", "B", "C", "サーバの挿入"]);
});

test("⑰ 同じ位置に別内容を挿入 → 競合", () => {
  const base = [B("A")];
  const merged = mergeBlocks(base, [B("自分の挿入"), B("A")], [B("サーバの挿入"), B("A")]);
  check(merged.conflicts.length, 1);
});

test("㉘ [A,B,C] 例 — 自分が A→X、サーバが B→Y（部分重なり）→ 競合 1 件", () => {
  const base = [B("A"), B("B"), B("C")];
  const mine = [B("X"), B("C")];
  const theirs = [B("A"), B("Y"), B("C")];
  const merged = mergeBlocks(base, mine, theirs);
  check(merged.conflicts.length, 1); // 黙って自動統合されない
  check(merged.blocks.map((b) => b.text), ["X", "C"]); // 既定は自分の版
  check(mergeBlocks(base, mine, theirs, { 0: "theirs" }).blocks.map((b) => b.text), ["A", "Y", "C"]);
});

test("㉙ サーバの広い変更が自分の変更を含んでいる（包含）→ 競合", () => {
  const base = [B("A"), B("B"), B("C")];
  const mine = [B("A"), B("X"), B("C")]; // B → X
  const theirs = [B("Z"), B("C")]; // A,B → Z（自分の変更領域を含む）
  const merged = mergeBlocks(base, mine, theirs);
  check(merged.conflicts.length, 1);
  check(merged.blocks.map((b) => b.text), ["A", "X", "C"]); // 既定は自分の版（A は消されない）
  check(mergeBlocks(base, mine, theirs, { 0: "theirs" }).blocks.map((b) => b.text), ["Z", "C"]);
});

test("㉚ 削除 vs 編集 — 自分が B を削除、サーバが B を編集 → 競合", () => {
  const base = [B("A"), B("B"), B("C")];
  const mine = [B("A"), B("C")];
  const theirs = [B("A"), B("Y"), B("C")];
  const merged = mergeBlocks(base, mine, theirs);
  check(merged.conflicts.length, 1); // 削除と編集が黙って片方を通さない
  check(merged.blocks.map((b) => b.text), ["A", "C"]); // 既定は自分の版（B は消えたまま）
  check(mergeBlocks(base, mine, theirs, { 0: "theirs" }).blocks.map((b) => b.text), ["A", "Y", "C"]);
});

test("㉛ 重ならない連鎖変更（自分が 2 か所、サーバが別の 1 か所）→ 自動統合", () => {
  const base = [B("A"), B("B"), B("C")];
  const mine = [B("X"), B("B"), B("C を編集")];
  const theirs = [B("A"), B("Y"), B("C")];
  const merged = mergeBlocks(base, mine, theirs);
  check(merged.conflicts.length, 0);
  check(merged.blocks.map((b) => b.text), ["X", "Y", "C を編集"]); // 全変更が入る
});

test("㉜ 挿入 vs 編集 — 自分が B の直前に挿入、サーバが B を編集 → 競合", () => {
  const base = [B("A"), B("B"), B("C")];
  const mine = [B("A"), B("挿入"), B("B"), B("C")];
  const theirs = [B("A"), B("Y"), B("C")];
  check(mergeBlocks(base, mine, theirs).conflicts.length, 1);
});

test("㉝ 空ページの挿入（両方が先頭追加）→ 競合", () => {
  const base = [];
  const mine = [B("自分の挿入")];
  const theirs = [B("サーバの挿入")];
  const merged = mergeBlocks(base, mine, theirs);
  check(merged.conflicts.length, 1);
  check(merged.blocks.map((b) => b.text), ["自分の挿入"]); // 既定は自分の版
});

test("㉞ 末尾挿入 vs 離れた位置の編集 → 競合なし", () => {
  const base = [B("A"), B("B")];
  const mine = [B("A"), B("B"), B("末尾の自分の挿入")];
  const theirs = [B("A を編集"), B("B")];
  const merged = mergeBlocks(base, mine, theirs);
  check(merged.conflicts.length, 0);
  check(merged.blocks.map((b) => b.text), ["A を編集", "B", "末尾の自分の挿入"]); // 両方が入る
});

test("㉟ トップレベル id のみの差分（サーバが採番する）は競合しない", () => {
  const D = (id) => ({ id, type: "text", text: "B", data: {} });
  check(mergeBlocks([D(1)], [D(2)], [D(3)]).conflicts.length, 0);
  check(mergeBlocks([D(1)], [D(2)], [D(3)]).blocks.length, 1); // ブロックは 1 つのまま
  check(mergeBlocks(
    [{ type: "text", text: "B", data: {} }],
    [{ type: "text", text: "B2", data: {} }],
    [{ type: "text", text: "B3", data: {} }],
  ).conflicts.length, 1); // 本文の差分は競合になる
});

test("㉡ 連鎖競合 — 自分の複数の変更が全部残る", () => {
  const base = [B("A"), B("B"), B("C"), B("D"), B("E")];
  const mine = [B("X"), B("B"), B("Z"), B("D"), B("E")]; // A→X, C→Z（2 か所）
  const theirs = [B("Y"), B("E")]; // A,B,C,D→Y（広い変更）
  const merged = mergeBlocks(base, mine, theirs);
  check(merged.conflicts.length, 1);
  check(merged.blocks.map((b) => b.text), ["X", "B", "Z", "D", "E"]); // 既定（自分の版）
  check(mergeBlocks(base, mine, theirs, { 0: "theirs" }).blocks.map((b) => b.text), ["Y", "E"]);
});

test("blockKey: data のキー順は無視・トップレベル id は比較に含めない", () => {
  const a = { id: 1, type: "text", text: "x", data: { a: 1, b: 2 } };
  const b = { id: 9, type: "text", text: "x", data: { b: 2, a: 1 } };
  check(blockKey(a), blockKey(b));
  const c = { type: "text", text: "x", data: { b: 3 } };
  check(blockKey(a) === blockKey(c), false);
});

test("addServerChange / describeServerChanges: サーバ変更の集計", () => {
  const summary = { serverAdded: 0, serverUpdated: 0, serverRemoved: 0 };
  addServerChange(summary, { start: 0, end: 1, replacement: [B("A を編集")] }); // 更新 1
  addServerChange(summary, { start: 2, end: 2, replacement: [B("新規")] }); // 追加 1
  addServerChange(summary, { start: 3, end: 5, replacement: [] }); // 削除 2
  check(summary, { serverAdded: 1, serverUpdated: 1, serverRemoved: 2 });
  check(describeServerChanges(summary), "追加 1 / 更新 1 / 削除 2");
  check(describeServerChanges({ serverAdded: 0, serverUpdated: 0, serverRemoved: 0 }), "変更なし");
});

// --- 実経路（依存注入版）: 409 → 自動統合 or パネル ---

function makeState() {
  state.pages = [];
  state.blocks = {};
  state.baseBlocks = {};
  state.revisions = {};
  state.favorites = [];
  state.currentPageId = null;
  state.currentBlocks = [];
  state.unsaved = false;
}

test("⑱ 実経路: 409 のあと自動統合されて保存される（日次追記のシナリオ）", async () => {
  makeState();
  const baseBlocks = [B("A"), B("B")];
  const mineBlocks = [B("A"), B("B を自分が編集")];
  const serverBlocks = [B("A"), B("B"), B("外部からの追記")];
  state.currentPageId = "p1";
  state.currentBlocks = clone(mineBlocks);
  state.blocks = { p1: clone(baseBlocks) };
  state.baseBlocks = { p1: clone(baseBlocks) };
  state.revisions = { p1: 3 };

  const posts = [];
  let postCount = 0;
  const queue = createSaveQueue({
    send: async (pageId, blocks, baseRevision) => {
      posts.push({ pageId, blocks, baseRevision });
      if (postCount === 0) {
        postCount += 1;
        throw Object.assign(new Error("conflict"), { status: 409, payload: { server_revision: 9 } });
      }
      return { revision: 10, blocks };
    },
    onStatus: () => {},
    onSaved: (pageId, payload) => {
      if (typeof payload?.revision === "number") state.revisions[pageId] = payload.revision;
    },
    onConflict: () => {},
    debounceMs: 0,
    retryDelays: [1],
    sleep: async () => {},
  });

  // 1 件目: 409 で競合記録
  await queue.run("p1", clone(mineBlocks), 3);
  await new Promise((r) => setTimeout(r, 10));
  check(queue.pageConflicted("p1"), true); // 競合として記録された

  // 自動統合経路: サーバ本文取得 → マージ → 最新版番号で保存
  const notifications = [];
  const panels = [];
  const resolver = createConflictResolver({
    getServerBlocks: async () => ({ revision: 9, blocks: serverBlocks }),
    saveBlocks: (pageId, blocks, baseRevision) => {
      queue.resolveConflict(pageId);
      return queue.run(pageId, blocks, baseRevision);
    },
    renderPanel: (pageId, merge) => panels.push(merge),
    notify: (text) => notifications.push(text),
  });
  const result = await resolver.resolveConflict("p1", state);
  await new Promise((r) => setTimeout(r, 20));

  check(result.autoMerged, true); // 自動統合された
  check(queue.pageConflicted("p1"), false); // 競合が解消された
  check(panels.length, 0); // 統合パネルは出ない（重なりなし）
  check(notifications.some((t) => t.includes("他の変更を統合しました")), true);
  const saveCall = posts[posts.length - 1];
  check(saveCall.blocks.map((b) => b.text), ["A", "B を自分が編集", "外部からの追記"]); // 統合後の本文が保存された
  check(saveCall.baseRevision, 9); // 保存はサーバの最新版番号で行う
  check(state.revisions.p1, 10); // 版番号はサーバ応答に従う
});

test("㉠ 実経路: 重なり競合は panel を出し、選択するまで保存しない", async () => {
  makeState();
  state.currentPageId = "p1";
  state.currentBlocks = [B("X"), B("C")];
  state.blocks = { p1: [B("A"), B("B"), B("C")] };
  state.baseBlocks = { p1: [B("A"), B("B"), B("C")] };
  state.revisions = { p1: 3 };

  const posts = [];
  const queue = createSaveQueue({
    send: async (pageId, blocks, baseRevision) => {
      posts.push({ pageId, blocks, baseRevision });
      return { revision: 5, blocks };
    },
    onStatus: () => {},
    onSaved: () => {},
    debounceMs: 0,
    retryDelays: [1],
    sleep: async () => {},
  });
  const notifications = [];
  const panels = [];
  const resolver = createConflictResolver({
    getServerBlocks: async () => ({ revision: 4, blocks: [B("A"), B("Y"), B("C")] }),
    saveBlocks: (pageId, blocks, baseRevision) => {
      queue.resolveConflict(pageId);
      return queue.run(pageId, blocks, baseRevision);
    },
    renderPanel: (pageId, merge) => panels.push({ pageId, merge }),
    notify: (text) => notifications.push(text),
  });
  const result = await resolver.resolveConflict("p1", state);
  check(result.conflicts, 1);
  check(panels.length, 1); // パネルが出た
  check(resolver.getPendingMerge("p1").conflicts.length, 1); // panel 用の競合が保持された
  check(posts.length, 0); // 選択するまで POST が 0 件

  // 「自分の版」を選ぶ
  await resolver.commitMerge("p1", { 0: "mine" }, state);
  check(posts.length, 1);
  check(posts[0].blocks.map((b) => b.text), ["X", "C"]); // 選択後に自分の版で保存された
  check(posts[0].baseRevision, 4); // サーバの最新版番号で保存
  check(resolver.getPendingMerge("p1"), null); // panel は解消
});

test("㉤ 実経路: 統合前にスケジュールされた保存は利用者の選択を上書きしない", async () => {
  makeState();
  state.currentPageId = "p1";
  state.currentBlocks = [B("X")];
  state.blocks = { p1: [B("A")] };
  state.baseBlocks = { p1: [B("A")] };
  state.revisions = { p1: 3 };

  const posts = [];
  let conflicted = false;
  const queue = createSaveQueue({
    send: async (pageId, blocks, baseRevision) => {
      posts.push({ pageId, blocks, baseRevision });
      if (!conflicted) {
        conflicted = true;
        throw Object.assign(new Error("conflict"), { status: 409, payload: { server_revision: 4 } });
      }
      return { revision: 6, blocks };
    },
    onStatus: () => {},
    onSaved: () => {},
    debounceMs: 0,
    retryDelays: [1],
    sleep: async () => {},
  });
  // 1 件目: 409 で競合
  await queue.run("p1", [B("X")], 3);
  await new Promise((r) => setTimeout(r, 10));
  check(queue.pageConflicted("p1"), true);

  // panel 表示中にユーザーがさらに入力（遅延保存がスケジュールされる）
  state.currentBlocks = [B("X2")];
  queue.schedule("p1", [B("X2")], 3);

  // ユーザーはパネルで「サーバ側」を選択（resolveConflict は予約済み保存をキャンセルする）
  const resolver = createConflictResolver({
    getServerBlocks: async () => ({ revision: 4, blocks: [B("Y")] }),
    saveBlocks: (pageId, blocks, baseRevision) => {
      queue.cancel(pageId); // 古い遅延保存の火事場泥範を防ぐ（現行 ㉤）
      queue.resolveConflict(pageId);
      return queue.run(pageId, blocks, baseRevision);
    },
    renderPanel: () => {},
    notify: () => {},
  });
  const result = await resolver.resolveConflict("p1", state);
  check(result.conflicts, 1); // mine=[X] vs theirs=[Y] → 競合（panel 経路）
  await resolver.commitMerge("p1", { 0: "theirs" }, state);
  await new Promise((r) => setTimeout(r, 30)); // 遅延タイマーの発火を待つ
  check(posts.length, 2); // 409 の 1 件＋選択保存の 1 件のみ（古い遅延保存が発火しない）
  check(posts[posts.length - 1].blocks.map((b) => b.text), ["Y"]); // 保存された内容は利用者の選択
});

test("㉣ 実経路: 競合ページの本文は refresh でもローカルを保持する（saveQueue::pageConflicted）", async () => {
  makeState();
  state.blocks = { p1: [B("自分の編集")] };
  state.revisions = { p1: 3 };
  const queue = createSaveQueue({
    send: async () => {
      throw Object.assign(new Error("conflict"), { status: 409, payload: { server_revision: 9 } });
    },
    onStatus: () => {},
    debounceMs: 0,
    retryDelays: [1],
    sleep: async () => {},
  });
  await queue.run("p1", [B("自分の編集")], 3);
  await new Promise((r) => setTimeout(r, 10));
  check(queue.pageConflicted("p1"), true); // 競合は未解決のまま
  check(state.blocks.p1[0].text, "自分の編集"); // 本文はローカルを保持
  check(state.revisions.p1, 3); // サーバ側の版番号は採用しない
});
test("複数競合は全選択が必要。失敗時も選択対象を保持し、再送できる", async () => {
  const mine = ["a","mid","b"].map(B);
  const s = {currentPageId:"p",currentBlocks:mine,blocks:{p:mine},revisions:{p:1},baseBlocks:{p:["1","mid","2"].map(B)}};
  let fail = true, calls = 0;
  const queue = createSaveQueue({retryDelays:[], send:async (id,blocks) => {
    calls++;
    if (fail) throw Error("offline");
    return {revision:3,blocks};
  }});
  const resolver = createConflictResolver({
    getServerBlocks:async()=>({revision:2,blocks:["A","mid","B"].map(B)}),
    saveBlocks:(...args)=>queue.run(...args,true),renderPanel:()=>{},notify:()=>{},
  });
  assert.equal((await resolver.resolveConflict("p",s)).conflicts,2);
  await assert.rejects(resolver.commitMerge("p",{0:"theirs"},s));
  assert.equal(calls,0);
  const choices = {0:"theirs",1:"both"};
  await assert.rejects(resolver.commitMerge("p",choices,s));
  assert.equal(s.revisions.p,1);
  assert.ok(resolver.getPendingMerge("p"));
  fail = false;
  await resolver.commitMerge("p",choices,s);
  assert.deepEqual(s.currentBlocks.map(x=>x.text),["A","mid","b","B"]);
  assert.equal(s.revisions.p,3);
});

test("自動統合の保存失敗と通信中の追加入力を成功扱いしない", async ()=>{
  const s = {currentPageId:"p",currentBlocks:[B("mine")],blocks:{p:[]},revisions:{p:1},baseBlocks:{p:[B("x")]}};
  let edit = false;
  const resolver = createConflictResolver({
    getServerBlocks:async()=>({revision:2,blocks:[B("x")]}),
    saveBlocks:async()=>{if(edit){s.currentBlocks=[B("latest")];return {revision:3};}},
    notify:()=>assert.fail("false success"),
  });
  await assert.rejects(resolver.resolveConflict("p",s),/保存/);
  edit = true;
  await assert.rejects(resolver.resolveConflict("p",s),/編集中/);
  assert.equal(s.currentBlocks[0].text,"latest");
});
