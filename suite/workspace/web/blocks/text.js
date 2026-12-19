import { renderTextBlock, textConvert, defaultSerialize } from "./helpers.js";

export default {
  type: "text",
  label: "テキスト",
  icon: "¶",
  create() { return { type: "text", text: "", data: {} }; },
  serialize: defaultSerialize,
  convert(block, targetType) { return textConvert(block, targetType); },
  render(block, ctx) { return renderTextBlock(block, ctx, { placeholder: "を入力…（/ でブロック種類）" }); },
};