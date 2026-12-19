import { el, button } from "./helpers.js";

// 表ブロック。data.rows = [[cell,...],...]。IME 対応（変換確定 Enter でセル移動しない）。
export default {
  type: "table",
  label: "表",
  icon: "▦",
  create() { return { type: "table", text: "", data: { rows: [["", "", ""], ["", "", ""]] } }; },
  serialize(block) {
    const rows = Array.isArray(block.data?.rows) ? block.data.rows : [];
    return { type: "table", text: block.text || "", data: { rows } };
  },
  convert(block, targetType) {
    if (targetType !== "text") return null;
    return { type: targetType, text: block.text || "", data: {} };
  },
  render(block, ctx) {
    const wrap = el("div", "block-content block-type-table");
    const rows = normalizeRows(block.data?.rows);
    block.data = { ...(block.data || {}), rows };

    const table = el("table", "data-table");
    rows.forEach((row, rowIndex) => {
      const tr = el("tr");
      row.forEach((cell, cellIndex) => {
        const td = el("td");
        const input = el("div", "table-cell");
        input.contentEditable = "true";
        // contentEditable セルの ネイティブドラッグ（テキスト選択の
        // dragstart）がブロックの並べ替えを奪わないよう無効化する。
        input.draggable = false;
        input.textContent = cell;
        input.addEventListener("input", () => {
          block.data.rows[rowIndex][cellIndex] = input.textContent;
          ctx.onEdit();
        });
        input.addEventListener("keydown", (event) => {
          // IME 変換確定の Enter ではセル確定しない（現行と同じガード）。
          if (event.key === "Enter" && !event.shiftKey && !event.isComposing && event.keyCode !== 229) {
            event.preventDefault();
            focusNextCell(table, rowIndex, cellIndex);
          }
        });
        td.appendChild(input);
        tr.appendChild(td);
      });
      table.appendChild(tr);
    });
    const scroll = el("div", "table-scroll"); // E2E: 狭い幅で表が画面外へ押出されないようブロック内スクロール
    scroll.appendChild(table);
    wrap.appendChild(scroll);

    const controls = el("div", "table-controls");
    const addRow = button("+ 行", "soft-button compact");
    addRow.addEventListener("click", () => {
      block.data.rows.push(Array.from({ length: block.data.rows[0]?.length || 3 }, () => ""));
      ctx.onEdit();
      ctx.onRerender?.(); // E2E: データだけ変えて DOM が古かった
    });
    const addCol = button("+ 列", "soft-button compact");
    addCol.addEventListener("click", () => {
      block.data.rows.forEach((row) => row.push(""));
      ctx.onEdit();
      ctx.onRerender?.();
    });
    controls.append(addRow, addCol);
    wrap.appendChild(controls);
    return wrap;
  },
};

function normalizeRows(rows) {
  if (!Array.isArray(rows) || !rows.length) return [["", "", ""], ["", "", ""]];
  const width = Math.max(1, ...rows.map((row) => (Array.isArray(row) ? row.length : 1)));
  return rows.map((row) => {
    const cells = Array.isArray(row) ? row.map((cell) => String(cell ?? "")) : [String(row ?? "")];
    while (cells.length < width) cells.push("");
    return cells;
  });
}

function focusNextCell(table, rowIndex, cellIndex) {
  const cells = [...table.querySelectorAll(".table-cell")];
  const firstRow = [...table.querySelectorAll("tr")].find((row) => !row.classList.contains("table-handles"));
  const width = firstRow?.querySelectorAll(".table-cell").length || 1;
  const next = cells[(rowIndex * width) + cellIndex + 1] || cells[0];
  next?.focus();
}