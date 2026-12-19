// デイリーノートパネル。←/→・日付入力・「今日」で移動。GET /daily-notes/<date> が
// ページを確保する。
import { el } from "./blocks/helpers.js";

let hooks = {};

export function initDaily(h = {}) {
  hooks = h;
  document.querySelector("#dailyPrevButton")?.addEventListener("click", () => shiftDay(-1));
  document.querySelector("#dailyNextButton")?.addEventListener("click", () => shiftDay(1));
  document.querySelector("#dailyTodayButton")?.addEventListener("click", () => openDay(today()));
  document.querySelector("#dailyDateInput")?.addEventListener("change", (event) => openDay(event.target.value));
  document.querySelector("#dailySidebarIcon")?.addEventListener("click", () => togglePanel());
}

export function today() {
  const now = new Date();
  const y = now.getFullYear();
  const m = String(now.getMonth() + 1).padStart(2, "0");
  const d = String(now.getDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

export function togglePanel() {
  const panel = document.querySelector("#dailyPanel");
  if (!panel) return;
  const opening = panel.classList.contains("hidden");
  panel.classList.toggle("hidden", !opening);
  if (opening) {
    const input = document.querySelector("#dailyDateInput");
    if (input) input.value = today();
    renderRecentList();
  }
}

function shiftDay(delta) {
  const input = document.querySelector("#dailyDateInput");
  const base = input?.value ? new Date(`${input.value}T00:00:00`) : new Date();
  base.setDate(base.getDate() + delta);
  const y = base.getFullYear();
  const m = String(base.getMonth() + 1).padStart(2, "0");
  const d = String(base.getDate()).padStart(2, "0");
  const value = `${y}-${m}-${d}`;
  if (input) input.value = value;
  openDay(value);
}

async function openDay(date) {
  if (!date) return;
  if (typeof hooks.onOpenDaily === "function") await hooks.onOpenDaily(date);
}

function renderRecentList() {
  const list = document.querySelector("#dailyList");
  if (!list) return;
  list.innerHTML = "";
  const base = new Date();
  for (let i = 0; i < 7; i += 1) {
    const date = new Date(base);
    date.setDate(date.getDate() - i);
    const y = date.getFullYear();
    const m = String(date.getMonth() + 1).padStart(2, "0");
    const d = String(date.getDate()).padStart(2, "0");
    const value = `${y}-${m}-${d}`;
    const row = el("button", "daily-list-row");
    row.type = "button";
    row.textContent = i === 0 ? `今日（${value}）` : value;
    row.addEventListener("click", () => openDay(value));
    list.appendChild(row);
  }
}