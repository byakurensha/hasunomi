import { renderTextBlock, textConvert, defaultSerialize, el } from "./helpers.js";
import { clampIndent } from "../shortcuts.js";

export default {
  type: "checklist",
  label: "チェックリスト",
  icon: "☑",
  create() { return { type: "checklist", text: "", data: { checked: false } }; },
  serialize(block) {
    const serialized = defaultSerialize(block);
    // 字下げ（data.indent 0〜3）を保存に反映。
    const data = { checked: Boolean(block.data?.checked) };
    const indent = clampIndent(block.data?.indent);
    if (indent > 0) data.indent = indent;
    serialized.data = data;
    return serialized;
  },
  convert(block, targetType) { return textConvert(block, targetType); },
  render(block, ctx) {
    const wrap = el("div", "block-content block-type-checklist");
    const checkbox = el("input", "block-checkbox");
    checkbox.type = "checkbox";
    checkbox.checked = Boolean(block.data?.checked);
    checkbox.addEventListener("change", () => {
      block.data = { ...(block.data || {}), checked: checkbox.checked };
      ctx.onEdit();
    });
    wrap.appendChild(checkbox);
    const inner = renderTextBlock({ ...block, text: block.text || "" }, ctx, { placeholder: "やること" });
    wrap.appendChild(inner);
    return wrap;
  },
};