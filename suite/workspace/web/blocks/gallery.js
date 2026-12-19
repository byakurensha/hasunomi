import { el } from "./helpers.js";

// 画像ギャラリー。data.images = [{attachment_id, caption}]
export default {
  type: "gallery",
  label: "ギャラリー",
  icon: "🖼",
  create() { return { type: "gallery", text: "", data: { images: [] } }; },
  serialize(block) {
    const images = Array.isArray(block.data?.images) ? block.data.images : [];
    return { type: "gallery", text: block.text || "", data: { images } };
  },
  convert(block, targetType) {
    if (targetType !== "text") return null;
    return { type: targetType, text: block.text || "", data: {} };
  },
  render(block, ctx) {
    const wrap = el("div", "block-content block-type-gallery gallery");
    const images = Array.isArray(block.data?.images) ? block.data.images : [];
    if (!images.length) wrap.appendChild(el("div", "image-placeholder", "画像を追加"));
    images.forEach((image) => {
      const figure = el("figure", "gallery-figure");
      const img = document.createElement("img");
      img.draggable = false; // img のネイティブ drag を奪わない
      img.src = image.attachment_id ? ctx.attachmentUrl(image.attachment_id) : (image.src || "");
      img.alt = image.caption || "";
      figure.appendChild(img);
      if (image.caption) figure.appendChild(el("figcaption", "small-muted", image.caption));
      wrap.appendChild(figure);
    });
    const input = document.createElement("input");
    input.type = "file";
    input.accept = "image/*";
    input.multiple = true;
    input.addEventListener("change", () => {
      if (!input.files?.length) return;
      ctx.onUploadFiles(block, Array.from(input.files));
    });
    const picker = el("label", "file-picker");
    picker.appendChild(input);
    picker.appendChild(el("span", "file-picker-label", "画像を追加"));
    wrap.appendChild(picker);
    return wrap;
  },
};