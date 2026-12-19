// 法事連絡リスト（法事予定検索画面・2026-12-14 作り直し）。
// 「法事を忘れている家への連絡用リスト」: 日付順・月見出し・超過/まもなくラベル。
// 実施済みの回忌は既定で非表示（チェックで表示・実施済み印を付ける）。
// **表示のみ。台帳へは何も書き込まない。** 回忌の計算は date.js の既存ロジック
// （四十九日＋一周忌〜三十三回忌・満年・閏日の扱い）をそのまま再利用する。
// 実施済み判定は detail.js の fixedCheckValue を経由する util.js の
// memorialStatusForRecord（localStorage ノート優先・法要履歴照合）を共有利用し、
// 重複コードを作らない。

import { dueDates, formatMonthDay, formatMonthHeading, oneYearBefore, startOfDay, deathDateFromPast } from "./date.js?v=20261218-1";
import { bindSearchResultButtons, deceasedSearchRecords, representativeAddressDisplay } from "./search.js?v=20261218-1";
import { recordValue } from "./fields.js?v=20261218-1";
import { state } from "./state.js?v=20261218-1";
import { $, deceasedName, escapeAttr, escapeHtml, memorialFreeMatch, memorialStatusForRecord, normalize } from "./util.js?v=20261218-1";

// 期間の定義（キー → 期間の作り方）。基準日は実行時の日付（new Date()・テストでは注入可能）。
//   default: 今日から 1 年前（境界は同月日の 1 年前）の過ぎた分＋今年末まで（既定）
//   thisMonth: 今月（月初は過ぎた分を含む）
//   next3Months: 今日から 3 か月後まで（日跨ぎは末日へ丸める）
//   nextYearEnd: 今日から来年末まで
export const memorialPeriods = {
  default: {
    label: "過去 1 年＋今年末まで",
    range(today) {
      return { from: oneYearBefore(today), to: new Date(today.getFullYear(), 11, 31) };
    },
  },
  thisMonth: {
    label: "今月",
    range(today) {
      return { from: new Date(today.getFullYear(), today.getMonth(), 1), to: new Date(today.getFullYear(), today.getMonth() + 1, 0) };
    },
  },
  next3Months: {
    label: "3 か月先まで",
    range(today) {
      return { from: startOfDay(today), to: addMonthsClamped(today, 3) };
    },
  },
  nextYearEnd: {
    label: "来年末まで",
    range(today) {
      return { from: startOfDay(today), to: new Date(today.getFullYear() + 1, 11, 31) };
    },
  },
};

// 「3 か月先」の末日丸め（1/31 → 4/30 など。new Date の繰り上げで 5/1 にならないように）
export function addMonthsClamped(date, months) {
  const year = date.getFullYear();
  const month = date.getMonth() + months;
  const lastDay = new Date(year, month + 1, 0).getDate();
  return new Date(year, month, Math.min(date.getDate(), lastDay));
}

export function renderMemorialSearch() {
  const today = startOfDay(new Date());
  const period = memorialPeriods[state.memorialPeriod] || memorialPeriods.default;
  const { from, to } = period.range(today);
  const freeSearch = normalize(state.memorialFreeSearch);
  const showCompleted = Boolean(state.memorialShowCompleted);

  // 現行どおりのデータ源（rows.past・byRep・法要履歴の結合。先祖代々行は deceasedSearchRecords が除外）
  const records = deceasedSearchRecords().filter((record) => !freeSearch || memorialFreeMatch(record, freeSearch));

  // 命日不明の故人は計算できないので一覧から除外し、件数を控えめに示す
  let unknownDeathCount = 0;
  const entries = [];
  records.forEach((record) => {
    if (!deathDateFromPast(record.past)) {
      unknownDeathCount += 1;
      return;
    }
    dueDates(record.past, from, to, today).forEach((due) => entries.push({ record, due }));
  });

  // 実施済み（法要履歴・localStorage ノート込み）の回忌は既定で非表示
  const visible = entries.filter(({ record, due }) =>
    showCompleted || memorialStatusForRecord(record, due.kaiki) !== "maru");

  // 並び: 日付昇順 → 同日は故人名順（代表者一覧と同じ「ふりがな→氏名を normalize した
  // 文字列順」。表記ゆれを吸収し、ふりがなが無ければ氏名）→ 安定のため過去帳ID
  const nameKey = (record) => normalize(
    recordValue("過去帳明細", record.past, "俗名ふりがな", record.pastId) || deceasedName(record.past));
  visible.sort((a, b) =>
    Number(a.due.date) - Number(b.due.date)
    || nameKey(a.record).localeCompare(nameKey(b.record))
    || String(a.record.pastId).localeCompare(String(b.record.pastId)));

  const pendingCount = visible.filter(({ record, due }) => memorialStatusForRecord(record, due.kaiki) !== "maru").length;
  $("#memorialSearchCount").textContent = `${visible.length}件・未実施 ${pendingCount}件`;
  $("#memorialSummary").textContent = `期間 ${formatMonthDay(from)}〜${formatMonthDay(to)}（${period.label}）・法事を忘れている家への連絡用リスト（表示のみ）`;
  const unknownEl = $("#memorialUnknownDeath");
  unknownEl.textContent = unknownDeathCount ? `命日不明で除外: ${unknownDeathCount} 件` : "";
  unknownEl.hidden = !unknownDeathCount;

  // 月ごとの見出し（「2026年12月」）を挿入しながら行を描画
  let html = "";
  let lastMonthKey = "";
  visible.forEach(({ record, due }) => {
    const monthKey = `${due.date.getFullYear()}-${due.date.getMonth()}`;
    if (monthKey !== lastMonthKey) {
      lastMonthKey = monthKey;
      html += `<tr class="month-row"><td colspan="7">${escapeHtml(formatMonthHeading(due.date))}</td></tr>`;
    }
    html += renderDueRow(record, due, today);
  });
  $("#memorialSearchRows").innerHTML = html || '<tr><td colspan="7">期間内に対象はありません。</td></tr>';
  bindSearchResultButtons();
}

// 1 行 = 故人×回忌（crm-layout と同じ 2 段カード構造: cell-p 主情報 / cell-s 副情報（data-label）/ cell-a 操作）
function renderDueRow(record, due, today) {
  const past = record.past;
  const rep = record.rep;
  const repId = record.repId;
  const completed = memorialStatusForRecord(record, due.kaiki) === "maru";
  const daysUntil = Math.round((due.date.getTime() - today.getTime()) / 86400000);
  const soon = !due.overdue && daysUntil <= 30;
  const badges = [];
  if (due.overdue) badges.push(`<span class="due-badge overdue">${due.overdueDays}日超過</span>`);
  if (soon) badges.push('<span class="due-badge soon">まもなく</span>');
  if (completed) badges.push('<span class="due-badge done">実施済み</span>');
  return `
    <tr class="due-row${due.overdue ? " due-row-overdue" : ""}">
      <td class="cell-p p-name due-date-cell">
        <div class="due-date">${escapeHtml(formatMonthDay(due.date))}</div>
        <div>${escapeHtml(deceasedName(past))}</div>
      </td>
      <td class="cell-p due-kaiki-cell">
        <span class="due-kaiki">${escapeHtml(due.kaiki)}</span>
        ${badges.join(" ")}
        ${due.note ? `<div class="table-sub">${escapeHtml(due.note)}</div>` : ""}
      </td>
      <td class="cell-s" data-label="代表者">${escapeHtml(recordValue("代表マスター", rep, "代表者名", repId) || "未登録")}</td>
      <td class="cell-s" data-label="郵便番号">${escapeHtml(recordValue("代表マスター", rep, "郵便番号", repId))}</td>
      <td class="cell-s addr-cell" data-label="住所">${escapeHtml(representativeAddressDisplay(rep, repId))}</td>
      <td class="cell-s" data-label="電話">${escapeHtml(recordValue("代表マスター", rep, "代表電話番号", repId))}</td>
      <td class="cell-a action-cell">
        <div class="row-actions">
          <button class="mini-button primary" data-download-memorial-pdf="${escapeAttr(record.pastId)}">PDF作成</button>
          <button class="mini-button" data-open-detail-tab="memorial" data-open-rep="${escapeAttr(repId)}" data-open-subject="${escapeAttr(record.pastId)}">詳細</button>
        </div>
      </td>
    </tr>
  `;
}
