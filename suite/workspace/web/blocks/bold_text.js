import { renderTextBlock, textConvert, defaultSerialize } from "./helpers.js";

export default {
  type: "bold_text",
  label: "太字テキスト",
  icon: "B",
  create() { return { type: "bold_text", text: "", data: {} }; },
  serialize: defaultSerialize,
  convert(block, targetType) { return textConvert(block, targetType); },
  render(block, ctx) { return renderTextBlock(block, ctx, { placeholder: "太字テキスト" }); },
};