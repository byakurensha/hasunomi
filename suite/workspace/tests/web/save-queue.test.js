// 保存キューのテスト: 失敗時の自動再試行と 409（競合）時の停止（node --test）。
import test from "node:test";
import assert from "node:assert/strict";
import { createSaveQueue } from "../../web/save-queue.js";

function makeQueue(overrides = {}) {
  const calls = [];
  const statuses = [];
  const conflicts = [];
  const saved = [];
  const sleeps = [];
  const state = { failNext: null };
  const defaultSend = async (pageId, blocks, baseRevision) => {
    if (state.failNext) {
      const error = state.failNext;
      state.failNext = null;
      throw error;
    }
    return { revision: (baseRevision ?? 0) + 1, blocks };
  };
  const { send: customSend, ...rest } = overrides;
  const queue = createSaveQueue({
    onStatus: (text) => statuses.push(text),
    onSaved: (pageId, payload) => saved.push({ pageId, payload }),
    onConflict: (pageId, info) => conflicts.push({ pageId, info }),
    debounceMs: 0,
    retryDelays: [1, 1, 1],
    sleep: async (ms) => { sleeps.push(ms); },
    ...rest,
    send: async (pageId, blocks, baseRevision) => {
      calls.push({ pageId, blocks, baseRevision });
      if (customSend) return customSend(pageId, blocks, baseRevision);
      return defaultSend(pageId, blocks, baseRevision);
    },
  });
  return { queue, calls, statuses, conflicts, saved, sleeps, state };
}

const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

test("正常保存: send 呼び出し・onSaved・版番号", async () => {
  const { queue, calls, saved } = makeQueue();
  await queue.run("p1", [{ type: "text", text: "a", data: {} }], 3);
  await wait(20);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].baseRevision, 3);
  assert.equal(saved.length, 1);
  assert.equal(saved[0].payload.revision, 4);
});

test("失敗時の自動再試行: 2 回失敗→3 回目で成功", async () => {
  let attempts = 0;
  const sleeps = [];
  const statuses = [];
  const queue = createSaveQueue({
    send: async () => {
      attempts += 1;
      if (attempts <= 2) throw Object.assign(new Error("network"), { status: 503 });
      return { revision: 2, blocks: [] };
    },
    onStatus: (text) => statuses.push(text),
    retryDelays: [1, 1, 1],
    sleep: async (ms) => { sleeps.push(ms); },
  });
  await queue.run("p1", [{ type: "text", text: "a", data: {} }], 1);
  await wait(20);
  assert.equal(attempts, 3, "失敗 2 回＋成功 1 回");
  assert.equal(sleeps.length, 2, "再試行のたびにバックオフ");
  assert.ok(statuses.some((s) => s.includes("再試行")));
});

test("失敗が続いた場合は上限回数で止め「Not saved」表示", async () => {
  const { queue, calls, statuses } = makeQueue({
    send: async () => { throw Object.assign(new Error("down"), { status: 500 }); },
  });
  await queue.run("p1", [{ type: "text", text: "a", data: {} }], 1);
  await wait(20);
  assert.equal(calls.length, 4, "初回＋再試行 3 回");
  assert.ok(statuses.some((s) => s.includes("Not saved")));
});

test("409（競合）: 送信を止め・onConflict・サーバ版を無条件採用しない", async () => {
  const { queue, calls, conflicts, statuses } = makeQueue({
    send: async () => {
      throw Object.assign(new Error("conflict"), {
        status: 409,
        payload: { conflict: "page_revision", server_revision: 9 },
      });
    },
  });
  await queue.run("p1", [{ type: "text", text: "a", data: {} }], 3);
  await wait(20);
  assert.equal(calls.length, 1, "409 は再試行しない");
  assert.equal(queue.pageConflicted("p1"), true);
  assert.equal(conflicts.length, 1);
  assert.equal(conflicts[0].info.serverRevision, 9);
  assert.ok(statuses.some((s) => s.includes("Conflict")));
});

test("409 後は同じページの新しい編集でも送信しない（解決まで停止）", async () => {
  const { queue, calls } = makeQueue({
    send: async () => {
      throw Object.assign(new Error("conflict"), { status: 409, payload: { server_revision: 9 } });
    },
  });
  await queue.run("p1", [{ type: "text", text: "a", data: {} }], 3);
  await wait(20);
  queue.flush("p1", [{ type: "text", text: "b", data: {} }], 3);
  await wait(30);
  assert.equal(calls.length, 1, "競合中の 2 件目は送られない");
  // 競合解除後は送信再開
  queue.resolveConflict("p1");
  queue.flush("p1", [{ type: "text", text: "b", data: {} }], 3);
  await wait(30);
  assert.ok(calls.length >= 2);
});

test("版番号が数値でない場合は送らず警告（base_revision 必須）", async () => {
  const { queue, calls, statuses } = makeQueue();
  await queue.run("p1", [{ type: "text", text: "a", data: {} }], undefined);
  await wait(20);
  assert.equal(calls.length, 0);
  assert.ok(statuses.some((s) => s.includes("版番号が不明")));
});

test("デバウンス: flush 連発は最後の 1 回だけ送る", async () => {
  const { queue, calls } = makeQueue({ debounceMs: 30 });
  queue.flush("p1", [{ type: "text", text: "a", data: {} }], 1);
  queue.flush("p1", [{ type: "text", text: "ab", data: {} }], 1);
  queue.flush("p1", [{ type: "text", text: "abc", data: {} }], 1);
  await wait(120);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].blocks[0].text, "abc");
});
test("連続した保存は先行保存の確定後に版を選び、競合統合は照合時の版に固定", async()=>{
  let rev=1;
  const seen=[];
  const queue=createSaveQueue({revisionFor:()=>rev,send:async(id,blocks,r)=>{
    seen.push(r); return {revision:r+1,blocks};
  },onSaved:(id,p)=>{rev=p.revision;}});
  await Promise.all([queue.run("p",[],1),queue.run("p",[],1)]);
  await queue.run("p",[],7,true);
  assert.deepEqual(seen,[1,2,7]);
});
