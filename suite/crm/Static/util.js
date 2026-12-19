// 純関数ヘルパ（DOM 非依存）（自動分割・ロジック変更なし）

import { fixedCheckValue } from "./detail.js?v=20261218-1";
import { recordValue } from "./fields.js?v=20261218-1";
import { representativeAddress1, representativeAddress2, representativeAddressDisplay } from "./search.js?v=20261218-1";
import { fixedChecks, rows } from "./state.js?v=20261218-1";

  // 2026-10-07 修正: 複数タブでは localStorage の候補集合を丸ごと上書きすると、
  // 先に開いたタブの保存で、別のタブが追加・編集してまだ送っていない候補が消える
  // （あるいは送信済み候補が復活して二重送信される）。
  // 楽観ロックに改める: digest（ノートの JSON スナップショット）で「自分が見ていた値」を
  // 管理し、このタブが書けるのは「以降誰も変更していないキー」だけ。
  // 送信済み墓碑（tombstone: __sentAt/__digest）で、古いタブが送信済み候補を復活させない。
  export function noteDigest(note) {
    return JSON.stringify(note || {});
  }

  export function completedMemorialCount(memorialRows) {
    const completedValues = new Set(["◯", "○", "maru", "記載あり", "あり"]);
    return memorialRows.filter((row) => completedValues.has(String(row["実施状態"] || ""))).length;
  }

  export function uniqueAddressCandidates(pairs) {
    const seen = new Set();
    return pairs.filter((pair) => {
      if (seen.has(pair.address)) return false;
      seen.add(pair.address);
      return true;
    }).map((pair) => ({ value: pair.address, label: pair.address }));
  }

  export function uniqueZipCandidates(pairs) {
    const seen = new Set();
    return pairs.filter((pair) => {
      if (seen.has(pair.zip)) return false;
      seen.add(pair.zip);
      return true;
    }).map((pair) => ({ value: formatZip(pair.zip), label: `${formatZip(pair.zip)} / ${pair.address}` }));
  }

  export function isZipField(fieldName) {
    return String(fieldName || "").includes("郵便番号");
  }

  export function isAddressField(fieldName) {
    return String(fieldName || "").includes("住所");
  }

  export function normalizeZip(value) {
    const digits = String(value || "").replace(/[０-９]/g, (char) => String.fromCharCode(char.charCodeAt(0) - 0xFEE0)).replace(/\D/g, "");
    return digits.length === 7 ? digits : "";
  }

  export function formatZip(zip) {
    return zip && zip.length === 7 ? `${zip.slice(0, 3)}-${zip.slice(3)}` : zip;
  }

  export function normalizeAddress(value) {
    return normalize(String(value || "").replace(/[ 　]/g, ""));
  }

  export function memorialPersonSummary(record) {
    const zokumyo = recordValue("過去帳明細", record.past, "俗名", record.pastId);
    const zokumyoKana = recordValue("過去帳明細", record.past, "俗名ふりがな", record.pastId);
    const kaimyo = recordValue("過去帳明細", record.past, "戒名", record.pastId);
    const kaimyoKana = recordValue("過去帳明細", record.past, "戒名ふりがな", record.pastId);
    const age = recordValue("過去帳明細", record.past, "行年", record.pastId);
    const rows = [
      ["俗名", zokumyo, zokumyoKana],
      ["戒名", kaimyo, kaimyoKana],
    ].filter(([, value, kana]) => value || kana);
    const body = rows.length ? rows.map(([label, value, kana]) => `
      <div class="person-line">
        <span class="table-label">${escapeHtml(label)}</span>
        <span class="table-value">${escapeHtml(value || "未登録")}</span>
        ${kana ? `<span class="table-sub">（${escapeHtml(kana)}）</span>` : ""}
      </div>
    `).join("") : `<div class="person-line"><span class="table-value">${escapeHtml(deceasedName(record.past))}</span></div>`;
    return `${body}${age ? `<div class="table-sub">行年 ${escapeHtml(age)}</div>` : ""}`;
  }

  export function representativeContactSummary(record) {
    const zip = recordValue("代表マスター", record.rep, "郵便番号", record.repId);
    const address = representativeAddressDisplay(record.rep, record.repId);
    const phone = recordValue("代表マスター", record.rep, "代表電話番号", record.repId);
    return [zip, address, phone].filter(Boolean).map((value) => `<div>${escapeHtml(value)}</div>`).join("") || '<span class="table-sub">未登録</span>';
  }

  export function memorialStatusForRecord(record, itemName) {
    return fixedCheckValue("memorial", record.repId, itemName, record.memorialRows, record.pastId);
  }

  export function memorialFreeMatch(record, normalizedQuery) {
    const past = record.past;
    const rep = record.rep;
    const repId = record.repId;
    const pastId = record.pastId;
    const fields = [
      recordValue("過去帳明細", past, "俗名", pastId),
      recordValue("過去帳明細", past, "俗名ふりがな", pastId),
      recordValue("過去帳明細", past, "戒名", pastId),
      recordValue("過去帳明細", past, "戒名ふりがな", pastId),
      recordValue("過去帳明細", past, "命日", pastId),
      recordValue("過去帳明細", past, "備考", pastId),
      recordValue("代表マスター", rep, "代表者名", repId),
      recordValue("代表マスター", rep, "ふりがな", repId),
      recordValue("代表マスター", rep, "郵便番号", repId),
      representativeAddress1(rep, repId),
      representativeAddress2(rep, repId),
      recordValue("代表マスター", rep, "代表電話番号", repId),
    ];
    return fields.some((value) => normalize(value).includes(normalizedQuery));
  }

  export function annualStatusForRepresentative(item, itemName) {
    return fixedCheckValue("annual", item.rep["代表ID"], itemName, item.annual || []);
  }

  export function memorialStatusSummary(record, activeHistory) {
    const items = activeHistory.length ? activeHistory.map(([name]) => name) : fixedChecks.memorial.items.map(([name]) => name);
    return items.map((name) => `${name}:${statusMark(memorialStatusForRecord(record, name))}`).join(" / ");
  }

  export function annualStatusSummary(item, activeAnnual) {
    const items = activeAnnual.length ? activeAnnual.map(([name]) => name) : fixedChecks.annual.items.map(([name]) => name);
    return items.map((name) => `${name}:${statusMark(annualStatusForRepresentative(item, name))}`).join(" / ");
  }

  export function statusMark(status) {
    return status === "maru" ? "○" : "×";
  }

  export function deceasedName(row) {
    return recordValue("過去帳明細", row, "俗名") || recordValue("過去帳明細", row, "戒名") || recordValue("過去帳明細", row, "故人名") || "故人名未登録";
  }

  export function deceasedSubline(row) {
    const dateParts = ["命日年", "命日月", "命日日"].map((field) => recordValue("過去帳明細", row, field)).filter(Boolean).join("/");
    const values = [
      dateParts ? `命日 ${dateParts}` : "",
      recordValue("過去帳明細", row, "行年") ? `行年 ${recordValue("過去帳明細", row, "行年")}歳` : "",
      recordValue("過去帳明細", row, "代表者との関係") ? `関係 ${recordValue("過去帳明細", row, "代表者との関係")}` : "",
      recordValue("過去帳明細", row, "戒名") ? `戒名 ${recordValue("過去帳明細", row, "戒名")}` : "",
    ].filter(Boolean);
    return values.join(" / ") || "命日・関係未登録";
  }

  // ODS に保存済みの ◯× を表示形へ変換する（競合検出の基準値用・2026-10-07）。
  export function fixedMarkText(value) {
    return ["◯", "○", "maru", "あり", "記載あり"].includes(String(value ?? "").trim()) ? "◯" : "×";
  }

  // 配備時の検査（Tests/e2e_crm.mjs）がこの規則を実データで確かめられるように参照を公開する。
  // 実害はない（関数参照のみ）。規則が静かに壊れるのを防ぐため。
  export function rawDeceasedName(row) {
    return [
      recordValue("過去帳明細", row, "俗名"),
      recordValue("過去帳明細", row, "戒名"),
    ].map((value) => String(value || "").trim()).find(Boolean) || "";
  }

  export function deathDateFilePart(row) {
    const year = Number(recordValue("過去帳明細", row, "命日年"));
    const month = Number(recordValue("過去帳明細", row, "命日月"));
    const day = Number(recordValue("過去帳明細", row, "命日日"));
    if (!Number.isInteger(year) || !Number.isInteger(month) || !Number.isInteger(day)) return "";
    const date = new Date(year, month - 1, day);
    if (date.getFullYear() !== year || date.getMonth() !== month - 1 || date.getDate() !== day) return "";
    return [year, month, day].map((part, index) => index === 0 ? String(part).padStart(4, "0") : String(part).padStart(2, "0")).join("-");
  }

  export function todayFileDate() {
    const now = new Date();
    return [now.getFullYear(), now.getMonth() + 1, now.getDate()].map((part, index) => index === 0 ? String(part).padStart(4, "0") : String(part).padStart(2, "0")).join("-");
  }

  export function fileExtension(name) {
    const clean = String(name || "");
    const index = clean.lastIndexOf(".");
    if (index <= 0 || index === clean.length - 1) return "";
    return clean.slice(index).replace(/[\\/:*?"<>|]/g, "");
  }

  export function fileStem(name) {
    const clean = String(name || "").split(/[\\/]/).pop() || "";
    const index = clean.lastIndexOf(".");
    return index > 0 ? clean.slice(0, index) : clean;
  }

  export function sanitizeLocalFilename(name) {
    return String(name || "添付資料")
      .replace(/[\\/:*?"<>|]/g, "_")
      .replace(/\s+/g, " ")
      .trim()
      .slice(0, 180) || "添付資料";
  }

  export function formatBytes(value) {
    const size = Number(value || 0);
    if (!Number.isFinite(size) || size <= 0) return "";
    if (size < 1024) return `${size} B`;
    if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`;
    return `${(size / 1024 / 1024).toFixed(1)} MB`;
  }

  export function formatTime(value) {
    if (!value) return "";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return "";
    return date.toLocaleTimeString("ja-JP", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  }

  export function normalizeFieldType(value) {
    return {
      "テキスト": "text",
      "日付": "date",
      "電話": "phone",
      "住所": "address",
      "選択": "select",
      "メモ": "memo",
    }[value] || value || "text";
  }

  export function inferFieldType(fieldName) {
    if (fieldName.includes("日") || fieldName.includes("命日") || fieldName.includes("年月")) return "date";
    if (fieldName.includes("電話")) return "phone";
    if (fieldName.includes("住所")) return "address";
    if (fieldName.includes("備考") || fieldName.includes("メモ") || fieldName.includes("元データ内容")) return "memo";
    if (["同居/別居", "納骨区分", "申込状態", "実施状態", "確認状態", "行年"].includes(fieldName)) return "select";
    return "text";
  }

  export function statusPill(status) {
    return `<span class="pill ${status === "OK" ? "ok" : "bad"}">${escapeHtml(status)}</span>`;
  }

  export function reviewPill(status) {
    return `<span class="pill ${reviewClass(status)}">${escapeHtml(reviewLabel(status))}</span>`;
  }

  export function statusBadge(status) {
    if (status === "maru") return '<span class="pill ok">◯</span>';
    if (status === "batsu") return '<span class="pill bad">×</span>';
    if (status === "fieldEdit") return '<span class="pill warn">項目修正</span>';
    if (status === "fieldDefinition") return '<span class="pill info">項目定義</span>';
    if (status === "representativeAdd") return '<span class="pill ok">代表者追加</span>';
    if (status === "addCandidate") return '<span class="pill ok">明細追加</span>';
    if (status === "deleteCandidate") return '<span class="pill bad">削除予定</span>';
    return reviewPill(status);
  }

  export function reviewClass(status) {
    if (status === "ok") return "ok";
    if (status === "needsCorrection") return "bad";
    if (status === "needsReview") return "warn";
    return "";
  }

  export function reviewLabel(status) {
    return {
      unchecked: "未確認",
      ok: "確認OK",
      needsReview: "要確認",
      needsCorrection: "修正必要",
    }[status] || "未確認";
  }

  export function rowText(row) {
    return Object.entries(row)
      .filter(([key]) => !key.startsWith("__"))
      .map(([, value]) => value)
      .join(" ");
  }

  // 2026-09-14 改修: 氏名検索で表記ゆれを吸収する（NFKC → カタカナをひらがなへ → 空白除去）。
  // 例: 「ｻﾄｳ」「サトウ」「さとう」が同じ扱いになる。漢字とかなは別のまま（別人を混ぜない）。
  export function normalize(value) {
    let text = String(value || "");
    try {
      text = text.normalize("NFKC");
    } catch {
      /* 古いブラウザはそのまま */
    }
    text = text
      .replace(/[ァ-ヶ]/g, (char) => String.fromCharCode(char.charCodeAt(0) - 0x60))
      .replace(/\s+/g, "")
      .toLowerCase();
    return text;
  }

  export function headerLabel(value) {
    if (value === "__rowIndex") return "データ行";
    if (value === "__odsRowNumber") return "ODS行";
    return value;
  }

  export function formatDate(value) {
    if (!value) return "";
    return String(value).replace("T", " ").slice(0, 19);
  }

  export function csvCell(value) {
    if (typeof value === "number" && Number.isFinite(value)) return `"${value}"`;
    let text = String(value ?? "");
    const stripped = text.replace(/^[ \t\r]+/, "");
    if (stripped && "=+-@".includes(stripped[0])) text = "'" + text;
    return `"${text.replaceAll('"', '""')}"`;
  }

  export function timestampForFile() {
    const date = new Date();
    const pad = (value) => String(value).padStart(2, "0");
    return [
      date.getFullYear(),
      pad(date.getMonth() + 1),
      pad(date.getDate()),
      "-",
      pad(date.getHours()),
      pad(date.getMinutes()),
    ].join("");
  }

  // 2026-12-13 段階3: 共通の window.LT.escapeHtml を使う（共有ファイル未読込時は旧実装にフォールバック）
  export function escapeHtml(value) {
    if (window.LT?.escapeHtml) return window.LT.escapeHtml(value);
    return String(value ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;")
      .replaceAll("'", "&#039;");
  }

  export function escapeAttr(value) {
    return escapeHtml(value);
  }

  export function cssEscape(value) {
    if (window.CSS?.escape) return window.CSS.escape(value);
    return String(value).replaceAll("\\", "\\\\").replaceAll('"', '\\"');
  }

  export function $(selector) {
    return document.querySelector(selector);
  }
