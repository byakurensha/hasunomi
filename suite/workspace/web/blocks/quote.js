import { renderTextBlock, textConvert, defaultSerialize } from "./helpers.js";

export default {
  type: "quote",
  label: "引用",
  icon: "❝",
  create() { return { type: "quote", text: "", data: {} }; },
  serialize: defaultSerialize,
  convert(block, targetType) { return textConvert(block, targetType); },
  render(block, ctx) { return renderTextBlock(block, ctx, { placeholder: "引用" }); },
};