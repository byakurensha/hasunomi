/* accounting (generic) — minimal vanilla JS UI */
"use strict";

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

let state = null;

function showMsg(text, isError) {
  const el = $("#msg");
  el.textContent = text;
  el.className = "msg" + (isError ? " error" : "");
  el.hidden = false;
  clearTimeout(el._t);
  el._t = setTimeout(() => { el.hidden = true; }, 4000);
}

async function api(path, opts) {
  const res = await fetch(path, opts);
  const ctype = res.headers.get("Content-Type") || "";
  const body = ctype.includes("json") ? await res.json() : await res.text();
  if (!res.ok) throw new Error((body && body.error) || res.statusText);
  return body;
}

async function refresh() {
  state = await api("/api/state");
  renderAll();
  const health = await api("/api/health");
  $("#health").textContent =
    `version ${health.version} · db ${health.databases.main.exists ? "ok" : "missing"}` +
    ` · integrations: ${health.integrations_enabled ? "on" : "off (default)"}`;
}

function fillSelect(sel, items, labelKey) {
  sel.innerHTML = "";
  for (const it of items) {
    const opt = document.createElement("option");
    opt.value = it.id;
    opt.textContent = it[labelKey];
    sel.appendChild(opt);
  }
}

function renderAll() {
  fillSelect($("#tx-account"), state.accounts, "name");
  fillSelect($("#opening-account"), state.accounts, "name");
  const catSel = $("#tx-category");
  catSel.innerHTML = '<option value="">（未分類）</option>';
  for (const c of state.categories) {
    const opt = document.createElement("option");
    opt.value = c.id;
    opt.textContent = c.name;
    catSel.appendChild(opt);
  }

  const txBody = $("#tx-table tbody");
  txBody.innerHTML = "";
  for (const t of state.transactions) {
    const tr = document.createElement("tr");
    tr.innerHTML =
      `<td>${t.transacted_on}</td>` +
      `<td>${t.direction === "income" ? "収入" : "支出"}</td>` +
      `<td>${t.amount.toLocaleString()}</td>` +
      `<td>${escapeHtml(t.account_name)}</td>` +
      `<td>${escapeHtml(t.category_name || "")}</td>` +
      `<td>${escapeHtml(t.description)}</td>` +
      `<td><button data-del="${t.id}">取消</button></td>`;
    txBody.appendChild(tr);
  }
  txBody.querySelectorAll("[data-del]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      try {
        await api(`/api/transaction/${btn.dataset.del}/delete`, { method: "POST" });
        showMsg("取引を取り消しました（soft delete・監査に残ります）");
        await refresh();
      } catch (e) { showMsg(String(e.message || e), true); }
    });
  });

  const rBody = $("#receipt-table tbody");
  rBody.innerHTML = "";
  for (const r of state.receipts) {
    const tr = document.createElement("tr");
    tr.innerHTML =
      `<td>${r.id}</td><td>${escapeHtml(r.original_filename)}</td>` +
      `<td>${r.payment_method}</td><td>${r.document_date || "-"}</td>` +
      `<td>${r.registered_transaction_id || "-"}</td>`;
    rBody.appendChild(tr);
  }

  const cBody = $("#cash-table tbody");
  cBody.innerHTML = "";
  for (const c of state.cash_counts) {
    const tr = document.createElement("tr");
    tr.innerHTML = `<td>${c.fiscal_year}</td><td>${c.counted_on}</td>` +
      `<td>${c.count_amount.toLocaleString()}</td><td>${escapeHtml(c.memo)}</td>`;
    cBody.appendChild(tr);
  }

  const oBody = $("#opening-table tbody");
  oBody.innerHTML = "";
  for (const o of state.opening_balances) {
    const acct = state.accounts.find((a) => a.id === o.account_id);
    const tr = document.createElement("tr");
    tr.innerHTML = `<td>${escapeHtml(acct ? acct.name : o.account_id)}</td>` +
      `<td>${o.fiscal_year}</td><td>${o.amount.toLocaleString()}</td>`;
    oBody.appendChild(tr);
  }

  const clBody = $("#closing-table tbody");
  clBody.innerHTML = "";
  for (const c of state.closings) {
    const tr = document.createElement("tr");
    tr.innerHTML = `<td>${c.fiscal_year}</td><td>${c.status}</td>` +
      `<td>${c.generated_at}</td><td>${escapeHtml(c.reopen_reason || "")}</td>`;
    clBody.appendChild(tr);
  }

  const aBody = $("#audit-table tbody");
  aBody.innerHTML = "";
  for (const e of state.audit) {
    const tr = document.createElement("tr");
    tr.innerHTML = `<td>${e.created_at}</td><td>${escapeHtml(e.event_type)}</td>` +
      `<td>${e.transaction_id ?? "-"}</td><td>${escapeHtml(e.body_json)}</td>`;
    aBody.appendChild(tr);
  }
}

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function formData(form) {
  return Object.fromEntries(new FormData(form).entries());
}

$$("nav#tabs button").forEach((btn) => {
  btn.addEventListener("click", () => {
    $$("nav#tabs button").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    $$(".tab").forEach((t) => { t.hidden = true; });
    const target = $("#tab-" + btn.dataset.tab);
    if (target) target.hidden = false;
    if (btn.dataset.tab === "audit" || btn.dataset.tab === "integrity") refresh().catch(() => {});
  });
});

$("#tx-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const data = formData(ev.target);
  data.amount = Number(data.amount);
  data.account_id = Number(data.account_id);
  if (data.category_id) data.category_id = Number(data.category_id); else delete data.category_id;
  try {
    await api("/api/transaction", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(data),
    });
    ev.target.reset();
    showMsg("取引を追加しました");
    await refresh();
  } catch (e) { showMsg(String(e.message || e), true); }
});

$("#receipt-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const fd = new FormData(ev.target);
  try {
    await api("/api/receipts/upload", { method: "POST", body: fd });
    ev.target.reset();
    showMsg("証憑をアップロードしました");
    await refresh();
  } catch (e) { showMsg(String(e.message || e), true); }
});

$("#cash-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const data = formData(ev.target);
  data.fiscal_year = Number(data.fiscal_year);
  data.count_amount = Number(data.count_amount);
  try {
    await api("/api/cash-count", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(data),
    });
    showMsg("現金実査を記録しました");
    await refresh();
  } catch (e) { showMsg(String(e.message || e), true); }
});

$("#opening-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const data = formData(ev.target);
  data.account_id = Number(data.account_id);
  data.fiscal_year = Number(data.fiscal_year);
  data.amount = Number(data.amount);
  try {
    await api("/api/opening-balances", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(data),
    });
    showMsg("期首残高を保存しました");
    await refresh();
  } catch (e) { showMsg(String(e.message || e), true); }
});

$("#closing-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  try {
    await api("/api/annual-closing/generate", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ fiscal_year: Number(formData(ev.target).fiscal_year) }),
    });
    showMsg("年度締めしました");
    await refresh();
  } catch (e) { showMsg(String(e.message || e), true); }
});

$("#reopen-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const data = formData(ev.target);
  data.fiscal_year = Number(data.fiscal_year);
  try {
    await api("/api/annual-closing/reopen", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(data),
    });
    showMsg("締めを再開しました");
    await refresh();
  } catch (e) { showMsg(String(e.message || e), true); }
});

$("#integrity-run").addEventListener("click", async () => {
  try {
    const result = await api("/api/integrity");
    $("#integrity-result").innerHTML =
      `<p><strong>${result.ok ? "OK" : "NG"}</strong></p><pre>${escapeHtml(JSON.stringify(result.checks, null, 2))}</pre>`;
  } catch (e) { showMsg(String(e.message || e), true); }
});

refresh().catch((e) => showMsg(String(e.message || e), true));
