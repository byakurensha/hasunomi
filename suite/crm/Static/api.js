// ODS API 通信（postOdsApi・再読込）（自動分割・ロジック変更なし）

import { apiBasePath, data } from "./state.js?v=20261218-1";

  // 2026-10-07: 保存内容のスナップショット（JSON 文字列そのもの）。
  // pendingBatchId の使い直し判定に使う。ハッシュではなく文字列そのものを持ち、
  // 衝突の可能性をゼロにする（32 ビット指紋だと、内容の異なる保存を「同一」と
  // 誤認し、サーバーの重複スキップで新規変更が未適用のまま消える事故があった）。
  export function payloadDigest(content) {
    try {
      return JSON.stringify(content);
    } catch {
      return String(content);
    }
  }

  export async function postOdsApi(endpoint, payload) {
    const response = await fetch(`${apiBasePath}${endpoint}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    let data = null;
    let parsed = true;
    try {
      data = await response.json();
    } catch {
      parsed = false;
      data = {};
    }
    // 2026-09-14 修正: 応答を JSON として読めないときは成功扱いにしない
    // （旧コードは {} にして 200 なら成功とみなし、未保存の内容を消していた）。
    if (!response.ok || !parsed || data.ok === false) {
      const error = new Error(
        data.error || (parsed ? `HTTP ${response.status}` : "サーバーの応答を読み取れませんでした（保存できていない可能性があります）")
      );
      error.status = response.status;
      error.conflict = Boolean(data.conflict);
      error.currentValue = typeof data.currentValue === "string" ? data.currentValue : "";
      error.target = data.target && typeof data.target === "object" ? data.target : null;
      throw error;
    }
    return data;
  }

  export function reloadFromOds() {
    const url = new URL(window.location.href);
    url.searchParams.set("ods", Date.now().toString());
    window.location.replace(url.toString());
  }
