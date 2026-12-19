import { el } from "./helpers.js";
import { pageById } from "../state.js";

// 子ページリンク。data.page_id を指す。クリックでそのページを開く。
export default {
  type: "page_link",
  label: "ページリンク",
  icon: "📄",
  create(pageId) { return { type: "page_link", text: "", data: { page_id: pageId } }; },
  serialize(block) {
    return { type: "page_link", text: block.text || "", data: { page_id: block.data?.page_id || "" } };
  },
  convert(block, targetType) {
    if (targetType !== "text") return null;
    const page = pageById(block.data?.page_id);
    return { type: targetType, text: page?.title || block.text || "", data: {} };
  },
  render(block, ctx) {
    const wrap = el("div", "block-content block-type-page_link");
    const page = pageById(block.data?.page_id);
    const link = el("button", "page-link-button");
    link.type = "button";
    const icon = el("span", "page-link-icon", page?.icon || "📄");
    const title = el("span", "page-link-title", block.text || page?.title || "（リンク切れ）");
    link.append(icon, title);
    link.addEventListener("click", () => {
      if (page && typeof ctx.onOpenPage === "function") ctx.onOpenPage(page.id);
    });
    wrap.appendChild(link);
    return wrap;
  },
};