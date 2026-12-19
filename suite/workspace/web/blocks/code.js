// コードブロック（G3）。等幅・改行と空白を保持・横スクロール。
import { el, defaultSerialize } from "./helpers.js";

export default {
  type: "code",
  label: "コード",
  icon: "⌨",
  create() { return { type: "code", text: "", data: {} }; },
  serialize(block) {
    return { type: "code", text: block.text || "", data: { ...(block.data || {}) } };
  },
  convert(block, targetType) {
    if (targetType !== "text") return null;
    return { type: targetType, text: block.text || "", data: {} };
  },
  render(block, ctx) {
    const wrap = el("div", "block-content block-type-code");
    const textarea = document.createElement("textarea");
    textarea.className = "code-input";
    // キー操作の委譲（editor.js）が code 種にも届くように index を付与。
    textarea.dataset.blockIndex = String(ctx.index);
    textarea.dataset.blockType = "code";
    textarea.value = block.text || "";
    textarea.rows = Math.min(24, Math.max(2, String(block.text || "").split("\n").length + 1));
    textarea.spellcheck = false;
    textarea.placeholder = "コード（改行を保持します）";
    textarea.addEventListener("input", () => { block.text = textarea.value; ctx.onEdit(); });
    wrap.appendChild(textarea);
    return wrap;
  },
};
