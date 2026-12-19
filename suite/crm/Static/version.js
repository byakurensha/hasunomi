// 版表示と版不一致検査。
// 版の単一正本はここ（APP_VERSION）。index.html の ?v= リテラルと各モジュールの
// import の ?v= は配备時にこの値へ揃える（Tests/js/pure-functions.test.js の
// 「版の一致性」テストが drift を検査する）。
// 顧客データには触れない（表示と検査のみの純モジュール）。
export const APP_VERSION = "20261218-1";

/** URL の ?v= 値を取り出す（モジュールの import.meta.url・script src 用）。无ければ null。 */
export function moduleVersionFromUrl(url) {
  try {
    const v = new URL(String(url), "http://local").searchParams.get("v");
    return v && v.trim() ? v.trim() : null;
  } catch {
    return null;
  }
}

/** 読み込んだモジュールの版が APP_VERSION と違えば true（混在の疑い）。?v= 无ければ true。 */
export function versionMismatch(ownUrl) {
  const own = moduleVersionFromUrl(ownUrl);
  return own === null || own !== APP_VERSION;
}