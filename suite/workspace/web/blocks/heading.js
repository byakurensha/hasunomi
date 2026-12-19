import { renderTextBlock, textConvert, defaultSerialize } from "./helpers.js";

// 見出し（level 3 を新設。「### 」近道と表示を揃える）。
// 従来の level 1・2 はそのまま。不明な level は 1 に正規化（従来動作）。
const LEVELS = [1, 2, 3];

export default {
  type: "heading",
  label: "見出し",
  icon: "H1",
  create(level = 1) { return { type: "heading", text: "", data: { level: LEVELS.includes(level) ? level : 1 } }; },
  serialize(block) {
    const serialized = defaultSerialize(block);
    serialized.data = { level: LEVELS.includes(block.data?.level) ? block.data.level : 1 };
    return serialized;
  },
  convert(block, targetType) { return textConvert(block, targetType); },
  render(block, ctx) {
    const level = LEVELS.includes(block.data?.level) ? block.data.level : 1;
    const wrap = renderTextBlock(block, ctx, { placeholder: `見出し ${level}` });
    if (level !== 1) wrap.classList.add(`heading-level-${level}`);
    return wrap;
  },
};