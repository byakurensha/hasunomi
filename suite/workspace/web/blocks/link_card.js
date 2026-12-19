import { el, button, escapeHtml, defaultSerialize } from "./helpers.js";

// Drive / Docs のカード。drive_folder はサーバが URL 解決する。
export default {
  type: "link_card",
  label: "リンクカード",
  icon: "↗",
  create(url = "https://") { return { type: "link_card", text: "Link", data: { url, kind: "link" } }; },
  serialize(block) {
    const serialized = defaultSerialize(block);
    serialized.data = { ...(block.data || {}), url: block.data?.url || "https://" };
    return serialized;
  },
  convert(block, targetType) {
    // テキスト系への変換は text を引き継ぐ。他は不可。
    const textLike = new Set(["text", "heading", "bold_text", "bulleted_list", "numbered_list", "checklist", "quote", "callout"]);
    if (!textLike.has(targetType)) return null;
    return { type: targetType, text: block.text || block.data?.url || "", data: {} };
  },
  render(block, ctx) {
    const wrap = el("div", "block-content block-type-link_card");
    const url = block.data?.url || "";
    const host = domainOf(url);
    const card = el("a", "link-card");
    card.draggable = false; // a 要素のネイティブ drag を奪わない
    card.href = url || "#";
    card.target = "_blank";
    card.rel = "noopener noreferrer";
    const badge = el("span", "link-card-badge", host ? host.slice(0, 1).toUpperCase() : "🔗");
    const main = el("span", "link-card-main");
    const title = el("span", "link-card-title", block.text || url || "（無題）"); // 英語→日本語
    const sub = el("span", "link-card-sub", host || url); // フル URL は出さずドメインだけ
    main.append(title, sub);
    const editBtn = button("編集", "link-card-edit");
    editBtn.type = "button";
    const arrow = el("span", "link-card-arrow", "↗");
    card.append(badge, main, editBtn, arrow);
    wrap.appendChild(card);

    // 編集は hover の「編集」ボタン → ポップオーバー。保存で閉じ、Esc でも閉じる。
    const pop = el("div", "link-card-pop hidden");
    const tInput = el("input", "text-input"); tInput.type = "text"; tInput.placeholder = "タイトル";
    const uInput = el("input", "text-input"); uInput.type = "url"; uInput.placeholder = "URL";
    const saveBtn = button("保存", "primary-button"); saveBtn.type = "button";
    const closePop = () => {
      pop.classList.add("hidden");
      document.removeEventListener("keydown", onEsc, true);
    };
    const onEsc = (event) => { if (event.key === "Escape") { event.stopPropagation(); closePop(); } };
    saveBtn.addEventListener("click", () => {
      block.text = tInput.value.trim();
      const nextUrl = uInput.value.trim();
      block.data = { ...(block.data || {}), url: nextUrl };
      const nextHost = domainOf(nextUrl);
      title.textContent = block.text || nextUrl || "（無題）";
      sub.textContent = nextHost || nextUrl;
      badge.textContent = nextHost ? nextHost.slice(0, 1).toUpperCase() : "🔗";
      card.href = nextUrl || "#";
      ctx.onEdit();
      closePop();
    });
    editBtn.addEventListener("click", (event) => {
      event.preventDefault(); // カード（<a>）の遷移を止める
      event.stopPropagation();
      tInput.value = block.text || "";
      uInput.value = url;
      pop.classList.remove("hidden");
      document.addEventListener("keydown", onEsc, true);
    });
    pop.append(tInput, uInput, saveBtn);
    wrap.appendChild(pop);
    return wrap;
  },
};

function domainOf(url) {
  try { return new URL(url).hostname.replace(/^www\./, ""); } catch { return ""; }
}
