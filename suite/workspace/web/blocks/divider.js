import { el } from "./helpers.js";

// 区切り線。
export default {
  type: "divider",
  label: "区切り線",
  icon: "—",
  create() { return { type: "divider", text: "", data: {} }; },
  serialize(block) { return { type: "divider", text: "", data: {} }; },
  convert(block, targetType) {
    if (targetType !== "text") return null;
    return { type: targetType, text: "", data: {} };
  },
  render(block, ctx) {
    const wrap = el("div", "block-content block-type-divider");
    const hr = document.createElement("hr");
    hr.className = "divider-line";
    wrap.appendChild(hr);
    return wrap;
  },
};