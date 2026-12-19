// 3-way マージ（純関数・DOM なし）。現行 Static/app.js の mergeBlocks 等を移植。
// blockKey は [type, text, data] を比較しトップレベル id を無視する（サーバ採番の id 差分で
// 競合にならない・現行 ㉟ の作法）。
export function blockKey(block) {
  const data = block && typeof block.data === "object" && block.data ? block.data : {};
  const sorted = {};
  Object.keys(data).sort().forEach((key) => { sorted[key] = data[key]; });
  return JSON.stringify([block?.type || "text", block?.text || "", sorted]);
}

export function lcsPairs(left, right) {
  const n = left.length;
  const m = right.length;
  const dp = Array.from({ length: n + 1 }, () => new Int32Array(m + 1));
  for (let i = n - 1; i >= 0; i -= 1) {
    for (let j = m - 1; j >= 0; j -= 1) {
      dp[i][j] = left[i] === right[j] ? dp[i + 1][j + 1] + 1 : Math.max(dp[i + 1][j], dp[i][j + 1]);
    }
  }
  const pairs = [];
  let i = 0;
  let j = 0;
  while (i < n && j < m) {
    if (left[i] === right[j]) { pairs.push([i, j]); i += 1; j += 1; }
    else if (dp[i + 1][j] >= dp[i][j + 1]) i += 1;
    else j += 1;
  }
  return pairs;
}

// base → side の変更領域 [{start, end, replacement}]（start===end は挿入）。
export function diffHunks(base, side) {
  const pairs = lcsPairs(base.map(blockKey), side.map(blockKey));
  const hunks = [];
  let basePos = 0;
  let sidePos = 0;
  const close = (baseEnd, sideEnd) => {
    if (baseEnd > basePos || sideEnd > sidePos) {
      hunks.push({ start: basePos, end: baseEnd, replacement: side.slice(sidePos, sideEnd) });
    }
    basePos = baseEnd;
    sidePos = sideEnd;
  };
  pairs.forEach(([baseIndex, sideIndex]) => {
    close(baseIndex, sideIndex);
    basePos = baseIndex + 1;
    sidePos = sideIndex + 1;
  });
  close(base.length, side.length);
  return hunks;
}

// 3-way マージ。choices: { conflictedIndex: "mine"|"theirs"|"both" }（既定 mine）。
// 返り値 { blocks, conflicts, summary }。conflicts が 1 件でもあれば自動統合せず、
// 呼び出し側が panel で選ばせる（現行 resolveConflictWithMerge と同じ）。
export function mergeBlocks(base, mine, theirs, choices = {}) {
  const mineHunks = diffHunks(base, mine);
  const theirsHunks = diffHunks(base, theirs);
  const blocks = [];
  const conflicts = [];
  const summary = { serverAdded: 0, serverUpdated: 0, serverRemoved: 0 };
  let pos = 0;
  let mi = 0;
  let ti = 0;
  const same = (a, b) => JSON.stringify(a.replacement.map(blockKey)) === JSON.stringify(b.replacement.map(blockKey));
  while (pos < base.length || mi < mineHunks.length || ti < theirsHunks.length) {
    const ah = mineHunks[mi];
    const bh = theirsHunks[ti];
    const next = Math.min(ah ? ah.start : Infinity, bh ? bh.start : Infinity);
    if (next > pos) {
      const upto = Math.min(next, base.length);
      for (let k = pos; k < upto; k += 1) blocks.push(base[k]);
      pos = upto;
      if (next > base.length) break;
      continue;
    }
    const aHere = ah && ah.start === pos;
    const bHere = bh && bh.start === pos;
    const overlaps = (x, y) => x.start < y.end && y.start < x.end;
    if (aHere && bHere && ah.end === bh.end && same(ah, bh)) {
      // 両方が全く同じ変更 → 1 回だけ適用する
      ah.replacement.forEach((item) => blocks.push(item));
      addServerChange(summary, bh);
      pos = ah.end; mi += 1; ti += 1;
      continue;
    } else if ((aHere && bHere) || (aHere && bh && overlaps(ah, bh)) || (bHere && ah && overlaps(bh, ah))) {
      // 変更領域が交差 → 競合。領域は 2 hunk の和集合（連鎖で拡大）。
      const start = Math.min(ah.start, bh.start);
      let end = Math.max(ah.end, bh.end);
      const a0 = mi;
      const b0 = ti;
      mi += 1; ti += 1;
      let grew = true;
      while (grew) {
        grew = false;
        const nA = mineHunks[mi];
        const nB = theirsHunks[ti];
        if (nA && nA.start < end) { end = Math.max(end, nA.end); mi += 1; grew = true; }
        if (nB && nB.start < end) { end = Math.max(end, nB.end); ti += 1; grew = true; }
      }
      const buildParts = (hunks, i0, i1, regionStart, regionEnd) => {
        const parts = [];
        let cursor = regionStart;
        for (let k = i0; k < i1; k += 1) {
          const h = hunks[k];
          parts.push(...base.slice(cursor, Math.max(cursor, h.start)), ...h.replacement);
          cursor = Math.max(cursor, h.end);
        }
        parts.push(...base.slice(cursor, regionEnd));
        return parts;
      };
      const mineParts = buildParts(mineHunks, a0, mi, start, end);
      const theirsParts = buildParts(theirsHunks, b0, ti, start, end);
      const index = conflicts.length;
      conflicts.push({ index, baseStart: start, baseEnd: end, mine: mineParts, theirs: theirsParts });
      const choice = choices[index] || "mine";
      const chosen = choice === "theirs" ? theirsParts : choice === "both" ? [...mineParts, ...theirsParts] : mineParts;
      chosen.forEach((item) => blocks.push(item));
      pos = end;
      continue;
    } else if (aHere) {
      ah.replacement.forEach((item) => blocks.push(item));
      pos = ah.end; mi += 1;
      continue;
    } else if (bHere) {
      // サーバ側だけの変更（自動取り込み）を数える
      addServerChange(summary, bh);
      bh.replacement.forEach((item) => blocks.push(item));
      pos = bh.end; ti += 1;
      continue;
    } else {
      break;
    }
  }
  return { blocks, conflicts, summary };
}

export function addServerChange(summary, hunk) {
  const before = Math.max(0, hunk.end - hunk.start);
  const after = hunk.replacement.length;
  const overlap = Math.min(before, after);
  summary.serverUpdated += overlap;
  summary.serverAdded += Math.max(0, after - before);
  summary.serverRemoved += Math.max(0, before - after);
}

export function describeServerChanges(summary) {
  const parts = [];
  if (summary?.serverAdded) parts.push(`追加 ${summary.serverAdded}`);
  if (summary?.serverUpdated) parts.push(`更新 ${summary.serverUpdated}`);
  if (summary?.serverRemoved) parts.push(`削除 ${summary.serverRemoved}`);
  return parts.length ? parts.join(" / ") : "変更なし";
}