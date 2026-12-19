import { renderTextBlock, textConvert, defaultSerialize } from "./helpers.js";

const STYLES = ["note", "tip", "warning", "danger"];
const ICONS = { note: "💡", tip: "✅", warning: "⚠️", danger: "⛔" };

export default {
  type: "callout",
  label: "コールアウト",
  icon: "💡",
  create(style = "note") { return { type: "callout", text: "", data: { style } }; },
  serialize(block) {
    const serialized = defaultSerialize(block);
    const style = STYLES.includes(block.data?.style) ? block.data.style : "note";
    serialized.data = { style };
    return serialized;
  },
  convert(block, targetType) { return textConvert(block, targetType); },
  render(block, ctx) {
    const style = STYLES.includes(block.data?.style) ? block.data.style : "note";
    const wrap = renderTextBlock(block, ctx, { placeholder: "注意書き" });
    wrap.classList.add(`callout-${style}`);
    const icon = document.createElement("span");
    icon.className = "block-marker callout-icon";
    icon.textContent = ICONS[style];
    wrap.insertBefore(icon, wrap.firstChild);
    return wrap;
  },
};