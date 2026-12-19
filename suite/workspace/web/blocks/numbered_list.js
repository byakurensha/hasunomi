import { renderTextBlock, textConvert, defaultSerialize } from "./helpers.js";

export default {
  type: "numbered_list",
  label: "番号付きリスト",
  icon: "1.",
  create() { return { type: "numbered_list", text: "", data: {} }; },
  serialize: defaultSerialize,
  convert(block, targetType) { return textConvert(block, targetType); },
  render(block, ctx) {
    // 連番は同じ連続 range 内で editor が数える（ctx.number で渡される）。
    return renderTextBlock(block, ctx, { placeholder: "番号付き項目", marker: (b, c) => `${c.number || 1}.` });
  },
};