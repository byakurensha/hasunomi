// 元号・年忌・命日の日付計算（自動分割・ロジック変更なし）

import { recordValue } from "./fields.js?v=20261218-1";
import { ERA_STARTS } from "./state.js?v=20261218-1";

  export function formatDeathDate(row) {
    return ["命日年", "命日月", "命日日"].map((field) => recordValue("過去帳明細", row, field)).filter(Boolean).join("/");
  }

  export function deathDateFromPast(row) {
    const year = Number(recordValue("過去帳明細", row, "命日年"));
    const month = Number(recordValue("過去帳明細", row, "命日月"));
    const day = Number(recordValue("過去帳明細", row, "命日日"));
    if (!Number.isInteger(year) || !Number.isInteger(month) || !Number.isInteger(day)) return null;
    if (year < 1 || month < 1 || month > 12 || day < 1 || day > 31) return null;
    const date = new Date(year, month - 1, day);
    if (date.getFullYear() !== year || date.getMonth() !== month - 1 || date.getDate() !== day) return null;
    return date;
  }

  export function memorialTimingMatch(row, filter) {
    if (!filter) return { matched: true, label: "", date: null };
    const deathDate = deathDateFromPast(row);
    if (!deathDate) return { matched: false, label: "", date: null };
    const now = new Date();
    const matches = memorialSchedule(deathDate).filter((event) => {
      if (filter === "thisMonth") return monthOffset(event.date, now) === 0;
      if (filter === "nextMonth") return monthOffset(event.date, now) === 1;
      if (filter === "thisYear") return event.date.getFullYear() === now.getFullYear();
      if (filter === "nextYear") return event.date.getFullYear() === now.getFullYear() + 1;
      return false;
    }).sort((a, b) => Number(a.date) - Number(b.date));
    if (!matches.length) return { matched: false, label: "", date: null };
    return {
      matched: true,
      label: matches.map((event) => `${event.label} ${formatMonthDay(event.date)}${event.note ? `（${event.note}）` : ""}`).join(" / "),
      date: matches[0].date,
    };
  }

  export function memorialSchedule(deathDate) {
    const yearMarks = [
      ["一周忌", 1], ["三回忌", 2], ["七回忌", 6], ["十三回忌", 12], ["十七回忌", 16],
      ["二十三回忌", 22], ["二十七回忌", 26], ["三十三回忌", 32],
    ];
    return [
      { label: "四十九日", date: addDays(deathDate, 48), note: "" },
      // 2026-09-14 修正: JavaScript の new Date(年, 1, 29) は**存在しない 2/29 を黙って 3/1 に
      // 繰り上げる**（暦ではなく言語処理系の都合）。暦どおりに扱うため、閏日は
      // 「閏年は 2/29・閏年でない年は 2 月の末日（2/28）」として明示的に求める。
      ...yearMarks.map(([label, years]) => anniversaryDate(deathDate, years, label)),
    ];
  }

  export function isLeapYear(year) {
    return (year % 4 === 0 && year % 100 !== 0) || year % 400 === 0;
  }

  // 命日から N 年後の法要日。閏日（2/29）の命日は、
  //   ・その年が閏年 → 2/29（暦どおり）
  //   ・閏年でない年 → 2 月の末日（2/28）に寄せる（民法 143 条 2 項と同じ考え方）
  // とし、寄せた場合は note に理由を残して画面に出す（黙って別の日付にしない）。
  export function anniversaryDate(baseDate, years, label = "") {
    const year = baseDate.getFullYear() + years;
    const month = baseDate.getMonth();
    const day = baseDate.getDate();
    if (month === 1 && day === 29 && !isLeapYear(year)) {
      return { label, date: new Date(year, 1, 28), note: "2月29日が無い年（2月の末日で表示）" };
    }
    return { label, date: new Date(year, month, day), note: "" };
  }

  // 2026-12-14 法事連絡リスト: 暦の「日」（時分秒なし）。超過判定は日の単位で行う。
  export function startOfDay(date) {
    return new Date(date.getFullYear(), date.getMonth(), date.getDate());
  }

  // 2026-12-14 法事連絡リスト: 「同月日の 1 年前」。閏日のときは anniversaryDate と
  // 同じ規則で 2 月の末日（2/28）に寄せる（new Date の 3/1 繰り上げを避ける）。
  export function oneYearBefore(date) {
    const year = date.getFullYear() - 1;
    const month = date.getMonth();
    const day = date.getDate();
    if (month === 1 && day === 29 && !isLeapYear(year)) return new Date(year, 1, 28);
    return new Date(year, month, day);
  }

  // 2026-12-14 法事連絡リスト（純関数・表示のみ）:
  // 故人行の命日から、期間 [from, to] に迎える回忌日（四十九日＋8 回忌・既存の
  // memorialSchedule/anniversaryDate をそのまま再利用）を日付昇順で返す。
  // 返す各行: { date, kaiki, overdue, overdueDays, note }
  //   overdue = date < startOfDay(today)（過ぎた分）
  //   overdueDays = 今日との日数差（超過のときだけ正。今日ちょうどは 0）
  // 命日不明・暦不正の行は []（一覧から除外される）。期間内に複数回忌があれば複数行。
  // 実施済みの除外は呼出側の判定（util.js memorialStatusForRecord）に任せる（純関数を保つ）。
  export function dueDates(pastRow, from, to, today) {
    const deathDate = deathDateFromPast(pastRow);
    if (!deathDate || !from || !to || !today) return [];
    const start = startOfDay(from);
    const end = startOfDay(to);
    const base = startOfDay(today);
    const result = [];
    memorialSchedule(deathDate).forEach((entry) => {
      const date = startOfDay(entry.date);
      if (date < start || date > end) return;
      const diffDays = Math.round((base.getTime() - date.getTime()) / 86400000);
      result.push({
        date,
        kaiki: entry.label,
        overdue: date < base,
        overdueDays: diffDays > 0 ? diffDays : 0,
        note: entry.note || "",
      });
    });
    result.sort((a, b) => Number(a.date) - Number(b.date));
    return result;
  }

  // 月見出しの書式（「2026年12月」。formatMonthDay とは別・一覧の見出し用）
  export function formatMonthHeading(date) {
    return `${date.getFullYear()}年${date.getMonth() + 1}月`;
  }

  export function addDays(date, days) {
    const result = new Date(date);
    result.setDate(result.getDate() + days);
    return result;
  }

  export function addYears(date, years) {
    return new Date(date.getFullYear() + years, date.getMonth(), date.getDate());
  }

  export function monthOffset(target, base) {
    return (target.getFullYear() - base.getFullYear()) * 12 + target.getMonth() - base.getMonth();
  }

  export function formatMonthDay(date) {
    return `${date.getFullYear()}/${date.getMonth() + 1}/${date.getDate()}`;
  }

  // 元号の開始日（改元日）。年だけでは「2019 年 = 令和元年」と誤解しやすいため、
  // 改元を含む年は両方の元号を出す（例: 2019 → 平成31年/令和元年）。2026-09-14 改修。
  // 2026-10-07: ERA_STARTS の定義はファイル冒頭の起動処理より前に移動した（TDZ 修正）。
  export function japaneseEraYear(year) {
    if (!Number.isInteger(year)) return "";
    const labels = [];
    for (let index = 0; index < ERA_STARTS.length; index += 1) {
      const era = ERA_STARTS[index];
      const next = ERA_STARTS[index + 1];
      const startYear = era.at[0];
      const endYear = next ? next.at[0] : 9999;
      if (year < startYear || year > endYear) continue;
      const n = year - startYear + 1;
      labels.push(`${era.name}${n === 1 ? "元" : n}年`);
    }
    return labels.join("/");
  }
