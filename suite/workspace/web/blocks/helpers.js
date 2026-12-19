// ブロック共通の道具（1 種 1 ファイルから共有して使う）。
// ブロックの形の契約:
//   { type, text, data }  … サーバの blocks 行（id / sort_order は付与済み）
//   モジュール: { type, label, icon, create(), serialize(block), convert(block, targetType), render(block, ctx) }

import { normalizeLinkUrl } from "../shortcuts.js";

// 共通の window.LT.escapeHtml を使う（共有ファイル未読込時は従来表示に
// フォールバック＝この関数は残す）。
export function escapeHtml(value) {
  const shared = typeof window !== "undefined" && window.LT && window.LT.escapeHtml;
  if (shared) return shared(value);
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

export function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

export function button(label, className) {
  const node = el("button", className, label);
  node.type = "button";
  return node;
}

// テキスト系ブロックの自動高さ（現行 autoresize と同じ考え方）。
export function autoresize(textarea) {
  textarea.style.height = "auto";
  const height = textarea.scrollHeight;
  textarea.style.height = `${Math.max(28, height)}px`;
}

// --- インライン書式の表示用変換 ---
// 保存される本文は Markdown 風の記号のまま（データ形式は変えない）。表示時だけ整形する。
// 単語境界規則（日本語中の "*" 誤判定回避）: 強調のマーカーの直前・直後の文字が
// 英数字・かな・CJK 表意文字・ハングル・"*"・"." のとき は境界でない（強調にしない）。
// 空白・記号・文字列の端は境界。`**太字**、続き` の「、」は境界（CJK 句読点 U+3000-303F）。
function isBoundaryChar(ch) {
  if (ch === undefined) return true; // 文字列の端
  const code = ch.codePointAt(0);
  if (/\s/.test(ch)) return true;
  if ((code >= 0x41 && code <= 0x5A) || (code >= 0x61 && code <= 0x7A)) return false; // A-Z a-z
  if (code >= 0x30 && code <= 0x39) return false; // 0-9
  if (ch === "*" || ch === "_") return false;
  if (code >= 0x3040 && code <= 0x30FF) return false; // かな
  if (code >= 0x4E00 && code <= 0x9FFF) return false; // CJK 表意文字
  if (code >= 0xAC00 && code <= 0xD7AF) return false; // ハングル
  return true; // その他の記号・句読点（U+3000-303F 含む）は境界
}

// Markdown 風記号（**太字**・*斜体*・`コード`・[文字](URL)）を表示用 HTML へ変換。
// 必ず HTML エスケープを通す。リンクは http(s)/mailto のみ・rel="noopener" target="_blank"。
// 規則に合わない "*" はそのままの文字として残す。
export function renderInlineMarkdown(text) {
  const src = String(text ?? "");
  let out = "";
  let i = 0;
  while (i < src.length) {
    const ch = src[i];
    if (ch === "\n") { out += "<br>"; i += 1; continue; }
    if (ch === "`") {
      const end = src.indexOf("`", i + 1);
      if (end > i + 1 && !src.slice(i + 1, end).includes("\n")) {
        out += `<code>${escapeHtml(src.slice(i + 1, end))}</code>`;
        i = end + 1;
        continue;
      }
      out += escapeHtml(ch);
      i += 1;
      continue;
    }
    if (ch === "[") {
      const match = /^\[([^\]\n]*)\]\(([^)\s]*)\)/.exec(src.slice(i));
      if (match) {
        const url = normalizeLinkUrl(match[2]);
        if (url) {
          const label = match[1] || url;
          out += `<a href="${escapeHtml(url)}" rel="noopener" target="_blank">${escapeHtml(label)}</a>`;
          i += match[0].length;
          continue;
        }
      }
      out += escapeHtml(ch);
      i += 1;
      continue;
    }
    if (ch === "*") {
      const candidates = src[i + 1] === "*" ? ["**", "*"] : ["*"];
      let done = false;
      for (const marker of candidates) {
        const innerStart = i + marker.length;
        const found = src.indexOf(marker, innerStart);
        if (found < 0) continue;
        const inner = src.slice(innerStart, found);
        if (!inner || inner.includes("*") || /^\s|\s$/.test(inner)) continue;
        // 日本語では **太字**です のように隣接文字が普通にある。太字（**）は隣接を許し、
        // 斜体（*）だけを単語境界ルールで誤判定から守る（実機検証で決定）。
        if (marker === "*" && (!isBoundaryChar(src[i - 1]) || !isBoundaryChar(src[found + marker.length]))) continue;
        const tag = marker === "**" ? "strong" : "em";
        out += `<${tag}>${escapeHtml(inner)}</${tag}>`;
        i = found + marker.length;
        done = true;
        break;
      }
      if (done) continue;
      out += escapeHtml(ch);
      i += 1;
      continue;
    }
    out += escapeHtml(ch);
    i += 1;
  }
  return out;
}

// 表示用のプレーンHTML（記号整形をしない場合の比較基準）。
export function renderPlainHtml(text) {
  return escapeHtml(text).replace(/\n/g, "<br>");
}

// 記号整形の有無（プレビューの出し分けに使う）。
export function containsInlineMarkdown(text) {
  const src = String(text ?? "");
  return renderInlineMarkdown(src) !== renderPlainHtml(src);
}

// テキスト系ブロックの共通 render。marker（接頭辞）付き・textarea・IME ガードは editor 側。
// フォーカスが外れている（blur）ときは、記号があれば整形して表示する（プレビュー）。
// プレビューをクリックすると入力欄へ戻る。保存される本文は記号のまま。
export function renderTextBlock(block, ctx, options = {}) {
  const wrap = el("div", `block-content block-type-${block.type}`);
  if (options.marker) {
    const marker = el("span", "block-marker", options.marker(block, ctx));
    wrap.appendChild(marker);
  }
  const textarea = el("textarea", "block-input");
  textarea.rows = 1;
  textarea.value = block.text || "";
  textarea.dataset.blockIndex = String(ctx.index);
  textarea.setAttribute("data-block-type", block.type);
  // 空ブロック全部にではなく、フォーカス中の空ブロックだけに表示（旧版どおり）。
  if (options.placeholder) {
    textarea.addEventListener("focus", () => { if (!textarea.value) textarea.placeholder = options.placeholder; });
    textarea.addEventListener("blur", () => { textarea.placeholder = ""; });
  }
  textarea.addEventListener("input", () => {
    block.text = textarea.value;
    autoresize(textarea);
    ctx.onEdit();
    // フォーカス中の空↔非空変化でプレースホルダーを追従（入力中は再描画されず
    // focus イベントが再発しないため input でも判定する）。
    if (options.placeholder) {
      textarea.placeholder = (!textarea.value && document.activeElement === textarea) ? options.placeholder : "";
    }
    // 編集中にプレビューを隠す（再入力したら即入力欄へ戻す）。
    if (preview && !preview.classList.contains("hidden")) {
      preview.classList.add("hidden");
      textarea.classList.remove("hidden");
    }
  });
  wrap.appendChild(textarea);

  // 表示用プレビュー（blur 時・記号があるときだけ）
  const preview = el("div", "block-preview hidden");
  preview.setAttribute("aria-hidden", "true");
  textarea.addEventListener("blur", () => {
    const value = textarea.value;
    if (!value.trim() || !containsInlineMarkdown(value)) {
      preview.classList.add("hidden");
      textarea.classList.remove("hidden");
      return;
    }
    preview.innerHTML = renderInlineMarkdown(value);
    preview.classList.remove("hidden");
    textarea.classList.add("hidden");
  });
  preview.addEventListener("click", () => {
    preview.classList.add("hidden");
    textarea.classList.remove("hidden");
    autoresize(textarea);
    textarea.focus();
  });
  wrap.appendChild(preview);

  requestAnimationFrame(() => autoresize(textarea));
  return wrap;
}

// テキスト系どうしの既定変換（text を引き継ぐ）。非対応なら null。
export function textConvert(block, targetType) {
  const textLike = new Set(["text", "heading", "bold_text", "bulleted_list", "numbered_list", "checklist", "quote", "callout"]);
  if (!textLike.has(targetType)) return null;
  const data = targetType === "heading" ? { level: block.data?.level || 1 }
    : targetType === "checklist" ? { checked: Boolean(block.data?.checked) }
    : {};
  return { type: targetType, text: block.text || "", data };
}

// serialize の既定形（type/text/data のみ）。
export function defaultSerialize(block) {
  return { type: block.type, text: block.text || "", data: block.data || {} };
}