// ES モジュールのエントリ。
// 本体は役割ごとのモジュール（Static/*.js・app-main.js ほか）に分割済みで、
// ロジックは従来と同一。index.html はこのファイルを type="module" で読む。
import { APP_VERSION, moduleVersionFromUrl, versionMismatch } from "./version.js?v=20261218-1";
import "./app-main.js?v=20261218-1";

// 版表示と版不一致警告。
// このモジュールの import.meta.url の ?v= と APP_VERSION（index の版・単一正本）が
// 違えば、画面が読み込んだモジュールの版が混在している疑い → コンソール警告＋
// 版表示を赤くする（自動検査可能にするため）。共有 LT.showVersion があれば使い、
// 無ければインラインのフォールバック（共有依存なしでも動く）。
(function renderVersionBadge() {
  if (typeof document === "undefined") return;
  const el = document.getElementById("appVersion");
  if (!el) return;
  const own = moduleVersionFromUrl(import.meta.url);
  const mismatch = versionMismatch(import.meta.url);
  if (typeof window !== "undefined" && window.LT && typeof window.LT.showVersion === "function") {
    window.LT.showVersion(el, APP_VERSION, { mismatch });
  } else {
    el.textContent = `版 ${APP_VERSION}`;
    el.style.cssText =
      "font-size:11px;line-height:1.4;margin-top:8px;padding:0 4px;user-select:text;" +
      (mismatch ? "color:#c5221f;font-weight:600;" : "color:#9aa0a6;");
  }
  if (mismatch) {
    console.warn(
      `[crm] 版不一致: モジュール ?v=${own ?? "(無)"} ≠ index の版 ${APP_VERSION}（モジュールの混在の疑い）`,
    );
  }
})();