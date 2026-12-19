// ブロック種の登録表。1 種 1 ファイルをここで集める（種類追加はファイル 1 本だけ）。
import text from "./text.js";
import heading from "./heading.js";
import boldText from "./bold_text.js";
import bulletedList from "./bulleted_list.js";
import numberedList from "./numbered_list.js";
import checklist from "./checklist.js";
import quote from "./quote.js";
import callout from "./callout.js";
import linkCard from "./link_card.js";
import image from "./image.js";
import pdf from "./pdf.js";
import gallery from "./gallery.js";
import upload from "./upload.js";
import table from "./table.js";
import divider from "./divider.js";
import pageLink from "./page_link.js";
import code from "./code.js";
import officeFile from "./office_file.js"; // ファイル（Office）
import file from "./file.js"; // ファイル（その他・DL のみ）

export const BLOCK_TYPES = [
  text, heading, boldText,
  bulletedList, numberedList, checklist, quote, callout,
  linkCard, image, pdf, gallery, upload, table, divider, pageLink, code,
  officeFile, file,
];

export const blockTypeMap = new Map(BLOCK_TYPES.map((definition) => [definition.type, definition]));

export function getBlockType(type) {
  return blockTypeMap.get(type) || blockTypeMap.get("text");
}

export function createBlock(type) {
  const definition = getBlockType(type);
  return definition.create();
}

// serialize はサーバ送信用（type/text/data のみ・id/sort_order は付与しない）。
// 未知の type は text として正規化する（不正 type の保存拒否はサーバ側の責務・R 欄）。
export function serializeBlock(block) {
  const definition = getBlockType(block?.type);
  const serialized = definition.serialize(block || {});
  serialized.type = definition.type;
  return serialized;
}

// 種類変換。definition.convert に渡す（不可なら null）。
export function convertBlockType(block, targetType) {
  const definition = getBlockType(block?.type);
  const target = getBlockType(targetType);
  if (!target || target.type === block?.type) return null;
  return definition.convert(block, target.type);
}

// / メニューと種類セレクトの項目（表示順）。
export const blockMenuItems = BLOCK_TYPES.map((definition) => ({
  type: definition.type,
  icon: definition.icon,
  title: definition.label,
}));