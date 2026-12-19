import { renderTextBlock, textConvert, defaultSerialize } from "./helpers.js";
import { clampIndent } from "../shortcuts.js";

// 箇条書き（マーカー表示・字下げ段で ◦ ▪ に変える）。
const MARKERS = ["•", "◦", "▪", "▪"];

export default {
  type: "bulleted_list",
  label: "箇条書き",
  icon: "•",
  create() { return { type: "bulleted_list", text: "", data: {} }; },
  serialize: defaultSerialize,
  convert(block, targetType) { return textConvert(block, targetType); },
  render(block, ctx) {
    const indent = clampIndent(block.data?.indent);
    return renderTextBlock(block, ctx, {
      placeholder: "リスト項目",
      marker: (b) => MARKERS[clampIndent(b.data?.indent)] || "•",
    });
  },
};