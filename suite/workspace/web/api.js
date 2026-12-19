// サーバ通信（fetch ラッパ）。
// 互換 API: /workspace/api/*（bootstrap・pages・daily-notes・attachments）
// 新規 v2:  /workspace/api/v2/*（search・history・favorite・sort・system）
// API が変わったら pathsHere の表だけ差し替える（他は触らない）。

// 配備経路のプレフィックス（リバースプロキシ背後ならプロキシがプレフィックスを外す。
// loopback 直（/）では空。node テストでは未定義なので空にフォールバック）。
const APP_PREFIX =
  typeof location !== "undefined"
    ? location.pathname.replace(/\/(?:index\.html)?\/?$/, "")
    : "";
export const API_BASE = `${APP_PREFIX}/api`;
export const UPLOAD_API = `${APP_PREFIX}/upload/api`;

export function apiUrl(path) {
  if (path.startsWith("/")) return `${API_BASE}${path}`;
  return `${API_BASE}/${path}`;
}

export function v2Url(path) {
  return `${API_BASE}/v2${path}`;
}

export async function api(path, options = {}) {
  const init = { ...options };
  if (init.body && typeof init.body === "string") {
    init.headers = { "Content-Type": "application/json", ...(init.headers || {}) };
  }
  const response = await fetch(apiUrl(path), init);
  return handleResponse(response);
}

export async function apiV2(path, options = {}) {
  const init = { ...options };
  if (init.body && typeof init.body === "string") {
    init.headers = { "Content-Type": "application/json", ...(init.headers || {}) };
  }
  const response = await fetch(v2Url(path), init);
  return handleResponse(response);
}

async function handleResponse(response) {
  let payload = null;
  try {
    payload = await response.json();
  } catch {
    payload = null;
  }
  if (!response.ok) {
    const error = new Error(payload?.error || `HTTP ${response.status}`);
    error.status = response.status;
    error.payload = payload;
    throw error;
  }
  return payload;
}

// --- R 欄の互換 API（パスは旧まま） ---
export const endpoints = {
  bootstrap: () => api("/bootstrap"),
  // 配备先の web 版: サーバが配备先 web/app.js の APP_VERSION を読む
  version: () => api("/version"),
  pageBlocks: (pageId) => api(`/pages/${encodeURIComponent(pageId)}/blocks`),
  saveBlocks: (pageId, blocks, baseRevision) =>
    api(`/pages/${encodeURIComponent(pageId)}/blocks`, {
      method: "POST",
      body: JSON.stringify({ blocks, base_revision: baseRevision }),
    }),
  createPage: (payload) => api("/pages", { method: "POST", body: JSON.stringify(payload) }),
  setTitle: (pageId, title, expected) =>
    api(`/pages/${encodeURIComponent(pageId)}/title`, { method: "POST", body: JSON.stringify({ title, expected }) }),
  setIcon: (pageId, icon, expected) =>
    api(`/pages/${encodeURIComponent(pageId)}/icon`, { method: "POST", body: JSON.stringify({ icon, expected }) }),
  movePage: (pageId, parentId) =>
    api(`/pages/${encodeURIComponent(pageId)}/move`, { method: "POST", body: JSON.stringify({ parent_id: parentId }) }),
  archivePage: (pageId) =>
    api(`/pages/${encodeURIComponent(pageId)}/archive`, { method: "POST", body: "{}" }),
  restorePage: (pageId) =>
    api(`/pages/${encodeURIComponent(pageId)}/restore`, { method: "POST", body: "{}" }),
  dailyNote: (date) => api(`/daily-notes/${encodeURIComponent(date)}`),
  uploadImage: (pageId, file) => {
    const form = new FormData();
    form.append("file", file);
    return api(`/pages/${encodeURIComponent(pageId)}/image`, { method: "POST", body: form });
  },
  uploadPdf: (pageId, file) => {
    const form = new FormData();
    form.append("file", file);
    return api(`/pages/${encodeURIComponent(pageId)}/pdf`, { method: "POST", body: form });
  },
  attachmentUrl: (attachmentId) => `${API_BASE}/attachments/${encodeURIComponent(attachmentId)}`,
  // 2026-12-16: 添付の記録取得と Drive 保管の記録
  attachmentMeta: (attachmentId) =>
    apiV2(`/attachments/${encodeURIComponent(attachmentId)}`),
  attachmentDriveSave: (attachmentId, record) =>
    apiV2(`/attachments/${encodeURIComponent(attachmentId)}/drive-save`, {
      method: "POST",
      body: JSON.stringify(record),
    }),
};

// --- v2 新 API ---
export const v2Endpoints = {
  // §2.1: q は 2 文字以上（3文字以上はtrigram）。応答 results: [{page_id, title, icon, matches:[{block_id, type, text}]}]
  search: (query) => apiV2(`/search?q=${encodeURIComponent(query)}`),
  // §2.2
  favorites: () => apiV2("/favorites"),
  favorite: (pageId, favorite) =>
    apiV2(`/pages/${encodeURIComponent(pageId)}/favorite`, { method: "POST", body: JSON.stringify({ favorite }) }),
  // §2.3:  {"before_id": ...} か {"after_id": ...} で位置指定（サーバ側で追加中）。
  sortPage: (pageId, position) =>
    apiV2(`/pages/${encodeURIComponent(pageId)}/sort`, { method: "POST", body: JSON.stringify(position) }),
  // §2.4: versions（revision 降順）と復元（base_revision 必須）
  versions: (pageId) => apiV2(`/pages/${encodeURIComponent(pageId)}/versions`),
  version: (pageId, versionId) => apiV2(`/pages/${encodeURIComponent(pageId)}/versions/${encodeURIComponent(versionId)}`),
  restoreVersion: (pageId, versionId, baseRevision) =>
    apiV2(`/pages/${encodeURIComponent(pageId)}/versions/${encodeURIComponent(versionId)}/restore`, {
      method: "POST",
      body: JSON.stringify({ base_revision: baseRevision }),
    }),
  // §2.5: system ページ一覧（書き込みは管理ツール専用・既定は無効。画面からは読まない）
  systemPages: () => apiV2("/system/pages"),
  // §2.6: 質問・メモ（本文キーは body。投稿は外から可）
  systemNotes: (pageId, limit = 50) =>
    apiV2(`/system/notes?page_id=${encodeURIComponent(pageId)}&limit=${limit}`),
  postSystemNote: (pageId, body) =>
    apiV2("/system/notes", { method: "POST", body: JSON.stringify({ page_id: pageId, body }) }),
  // §2.9: AI 提案（DB 書込みなし。429 は error.payload.retry_after を返す）
  aiRun: (payload) => apiV2("/ai/run", { method: "POST", body: JSON.stringify(payload) }),
};

// upload 連携
export const uploadEndpoints = {
  drives: () => fetch(`${UPLOAD_API}/drives`).then((r) => r.json()),
  suggest: (file, driveKey) => {
    const form = new FormData();
    form.append("file", file);
    form.append("drive_key", driveKey);
    form.append("source", "workspace");
    return fetch(`${UPLOAD_API}/suggest`, { method: "POST", body: form }).then((r) => r.json());
  },
  save: (uploadId, driveKey, filename) =>
    fetch(`${UPLOAD_API}/save`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ upload_id: uploadId, drive_key: driveKey, filename, source: "workspace" }),
    }).then((r) => r.json()),
};

// --- Office ファイル API ---
// DL/プレビューは href 組み立てのみ（fetch せず browser が直接取る。loopback でも公開でも同じ経路）。
export const fileEndpoints = {
  list: (pageId) =>
    apiV2(`/files${pageId ? `?page_id=${encodeURIComponent(pageId)}` : ""}`),
  get: (fileId) => apiV2(`/files/${encodeURIComponent(fileId)}`),
  create: (kind, pageId, name) =>
    apiV2("/files/new", {
      method: "POST",
      body: JSON.stringify({ kind, page_id: pageId || null, name: name || "" }),
    }),
  upload: (pageId, file, importSource) => {
    const form = new FormData();
    if (pageId) form.append("page_id", pageId);
    if (importSource) form.append("import_source", importSource);
    form.append("file", file);
    return apiV2("/files", { method: "POST", body: form });
  },
  // 2026-12-16: kind=other の Workspace 保存は廃止
  // （サーバは 400 を返す）。音声・動画・zip 等は Drive 保管＋リンクカード。
  // Drive 保管の記録（upload アプリでの save 成功後に呼ぶ。files テーブルが正本）
  driveSave: (fileId, record) =>
    apiV2(`/files/${encodeURIComponent(fileId)}/drive-save`, {
      method: "POST",
      body: JSON.stringify(record),
    }),
  saveVersion: (fileId, file, baseVersion) => {
    const form = new FormData();
    form.append("base_version", String(baseVersion));
    form.append("file", file);
    return apiV2(`/files/${encodeURIComponent(fileId)}/versions`, { method: "POST", body: form });
  },
  versions: (fileId) => apiV2(`/files/${encodeURIComponent(fileId)}/versions`),
  restore: (fileId, version, baseVersion) =>
    apiV2(`/files/${encodeURIComponent(fileId)}/versions/${encodeURIComponent(version)}/restore`, {
      method: "POST",
      body: JSON.stringify({ base_version: baseVersion }),
    }),
  rename: (fileId, name) =>
    apiV2(`/files/${encodeURIComponent(fileId)}/rename`, {
      method: "POST",
      body: JSON.stringify({ name }),
    }),
  archive: (fileId, archived) =>
    apiV2(`/files/${encodeURIComponent(fileId)}/archive`, {
      method: "POST",
      body: JSON.stringify({ archived: Boolean(archived) }),
    }),
  editStart: (fileId) =>
    apiV2(`/files/${encodeURIComponent(fileId)}/edit`, { method: "POST", body: "{}" }),
  // ゴミ箱: アーカイブ済み一覧と復元（元のページ末尾にブロックを戻す）
  archivedList: () => apiV2("/files?archived=1"),
  trashRestore: (fileId) =>
    apiV2(`/files/${encodeURIComponent(fileId)}/restore`, { method: "POST", body: "{}" }),
  downloadUrl: (fileId, version) =>
    `${API_BASE}/v2/files/${encodeURIComponent(fileId)}/download${version ? `?version=${encodeURIComponent(version)}` : ""}`,
  previewUrl: (fileId, version) =>
    `${API_BASE}/v2/files/${encodeURIComponent(fileId)}/preview${version ? `?version=${encodeURIComponent(version)}` : ""}`,
};