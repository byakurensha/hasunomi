// 保存キュー（純関数・DOM なしでテスト可能）。
// - 編集はデバウンスして自動保存（現行の作法を踏襲）。
// - 失敗時は自動再試行（バックオフ・上限回数）。
// - 409（競合）時はそのページの送信を止め、競合情報を報告（現行：サーバ版を無条件採用しない）。
// - 「未保存」表示的状态は onUnsaved / onSaved で通知。

export function createSaveQueue(options = {}) {
  const {
    revisionFor,
    send,                  // (pageId, blocks, baseRevision) -> Promise<{revision, blocks}>
    onStatus,              // (text, action?) 状態表示
    onUnsaved,             // (pageId) 未保存マーク
    onSaved,               // (pageId, payload) 保存成功
    onConflict,            // (pageId, info) 409 検出
    debounceMs = 700,
    retryDelays = [800, 2000, 5000],
    sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms)),
  } = options;

  const timers = new Map();     // pageId -> timeout id
  const conflicts = new Map();  // pageId -> server_revision
  const failures = new Map();   // pageId -> message
  let chain = Promise.resolve(); // ページ横断の直列化（現行 saveQueue と同じ考え方）

  function pageConflicted(pageId) {
    return conflicts.has(pageId);
  }

  function status(text, action) {
    if (typeof onStatus === "function") onStatus(text, action);
  }

  function schedule(pageId, blocks, baseRevision) {
    if (pageConflicted(pageId)) {
      status("Conflict: 他の場所で更新されています（保存は停止中）", {
        label: "競合を解決",
        onClick: () => onConflict?.(pageId, {serverRevision: conflicts.get(pageId)}),
      });
      return;
    }
    if (timers.has(pageId)) clearTimeout(timers.get(pageId));
    timers.set(pageId, setTimeout(() => {
      timers.delete(pageId);
      run(pageId, blocks, baseRevision);
    }, debounceMs));
  }

  function run(pageId, blocks, baseRevision, merging = false) {
    if (!merging && pageConflicted(pageId)) return Promise.resolve();
    const task = chain.then(async () => {
      if (!merging && pageConflicted(pageId)) return;
      // 先行の自分の保存が完了した後の版を使う。競合統合は照合済みの版に固定。
      if (!merging && revisionFor) baseRevision = revisionFor(pageId, baseRevision);
      if (typeof baseRevision !== "number") {
        status("保存できません（版番号が不明）。再読み込みしてください。");
        return;
      }
      // 再試行は同じタスク内で行う（チェーンに再投入すると自分待ちで止まる）。
      for (let attempt = 0; ; attempt += 1) {
        if (!merging && pageConflicted(pageId)) return;
        try {
          const payload = await send(pageId, blocks, baseRevision);
          failures.delete(pageId);
          if (!merging && typeof onSaved === "function") onSaved(pageId, payload, blocks);
          return payload;
        } catch (error) {
          if (error && error.status === 409) {
            cancel(pageId);
            conflicts.set(pageId, error.payload?.server_revision ?? null);
            failures.delete(pageId);
            status("Conflict: 他の場所で更新されています（保存は停止中）", {
              label: "競合を解決",
              onClick: () => onConflict?.(pageId, {serverRevision: conflicts.get(pageId)}),
            });
            if (!merging && typeof onConflict === "function") onConflict(pageId, { serverRevision: conflicts.get(pageId) });
            return;
          }
          failures.set(pageId, String(error?.message || "save failed"));
          if (attempt < retryDelays.length) {
            status(`保存に失敗しました。再試行します（${attempt + 1}/${retryDelays.length}）…`);
            await sleep(retryDelays[attempt]);
            continue;
          }
          status("Not saved（保存に失敗しました。編集は保持しています）");
          return;
        }
      }
    });
    chain = task.catch(() => {});
    return task;
  }

  // 統合保存成功後にのみ停止を解除する。
  function resolveConflict(pageId) {
    conflicts.delete(pageId);
    failures.delete(pageId);

  }

  function flush(pageId, blocks, baseRevision) {
    if (timers.has(pageId)) {
      clearTimeout(timers.get(pageId));
      timers.delete(pageId);
    }
    if (typeof onUnsaved === "function") onUnsaved(pageId);
    return schedule(pageId, blocks, baseRevision);
  }

  // 予約済み（デバウンス待ち）の保存を取り消す。競合解決で利用者の選択を
  // 古い遅延保存が上書きしないために使う（現行 ㉤ の作法）。
  function cancel(pageId) {
    if (timers.has(pageId)) {
      clearTimeout(timers.get(pageId));
      timers.delete(pageId);
    }
  }

  function pendingCount() {
    return timers.size;
  }

  function hasPending(pageId) {
    return timers.has(pageId) || failures.has(pageId);
  }

  return { schedule, flush, run, resolveConflict, cancel, pageConflicted, pendingCount, hasPending };
}