// 競合（409）解決: 現行の 3-way マージ経路（resolveConflictWithMerge / commitMerge 相当）。
// deps: { getServerBlocks(pageId) -> {revision, blocks}, saveBlocks(pageId, blocks, baseRevision),
//         renderPanel(...), notify(text) }
// マージできない場合（重なり競合）だけ panel で選ばせる。自動統合できる時はそのまま保存。
import { mergeBlocks, describeServerChanges } from "./merge.js";
import { clone } from "./state.js";

export function createConflictResolver(deps) {
  // pageId -> { base, mine, theirs, serverRevision, conflicts, summary }（panel 用）
  const pendingMerge = new Map();

  function checkLocal(pageId, state, mine) {
    const current = state.currentPageId === pageId ? state.currentBlocks : state.blocks[pageId];
    if (JSON.stringify(current || []) !== JSON.stringify(mine)) {
      throw new Error("編集中に内容が変わりました。最新の内容で再確認してください。");
    }
  }

  async function save(pageId, state, merge, blocks) {
    checkLocal(pageId, state, merge.mine);
    const payload = await deps.saveBlocks(pageId, blocks, merge.serverRevision);
    if (!Number.isInteger(payload?.revision)) throw new Error("統合の保存を確認できません。再確認してください。");
    checkLocal(pageId, state, merge.mine);
    pendingMerge.delete(pageId);
    state.revisions[pageId] = payload.revision;
    state.baseBlocks[pageId] = clone(payload.blocks || blocks);
    state.blocks[pageId] = clone(blocks);
    if (state.currentPageId === pageId) state.currentBlocks = clone(blocks);
  }

  async function resolveConflict(pageId, state) {
    const mine = state.currentPageId === pageId
      ? clone(state.currentBlocks)
      : clone(state.blocks[pageId] || []);
    const base = clone(state.baseBlocks[pageId] || []);
    const server = await deps.getServerBlocks(pageId); // GET blocks（409 のマージ基準）
    checkLocal(pageId, state, mine);
    const merged = mergeBlocks(base, mine, server.blocks, {});
    if (merged.conflicts.length === 0) {
      // 自動統合: サーバの最新版番号で保存（現行 ⑱ と同じ）
      await save(pageId, state, {mine, serverRevision: server.revision}, merged.blocks);
      deps.notify(`他の変更を統合しました（${describeServerChanges(merged.summary)}）。内容を確認してください。`);
      return { autoMerged: true, conflicts: 0 };
    }
    // 重なり競合: panel を出して選ばれるまで保存しない（現行 ㉠ と同じ）
    pendingMerge.set(pageId, {
      base, mine, theirs: clone(server.blocks),
      serverRevision: server.revision,
      conflicts: merged.conflicts,
      summary: merged.summary,
    });
    deps.renderPanel(pageId, pendingMerge.get(pageId));
    return { autoMerged: false, conflicts: merged.conflicts.length };
  }

  // choices: { conflictedIndex: "mine"|"theirs"|"both" }
  async function commitMerge(pageId, choices, state) {
    const merge = pendingMerge.get(pageId);
    if (!merge) throw new Error("競合を再確認してください。");
    if (merge.conflicts.some(c => !["mine", "theirs", "both"].includes(choices[c.index]))) {
      throw new Error("すべての競合で保存内容を選んでください。");
    }
    const merged = mergeBlocks(merge.base, merge.mine, merge.theirs, choices);
    await save(pageId, state, merge, merged.blocks);
    deps.notify("選んだ内容を保存しました。");
    return merged;
  }

  function getPendingMerge(pageId) {
    return pendingMerge.get(pageId) || null;
  }

  function clearPending(pageId) {
    pendingMerge.delete(pageId);
  }

  return { resolveConflict, commitMerge, getPendingMerge, clearPending, pendingMerge };
}