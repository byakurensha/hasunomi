/* 資料のアップロード（汎用版）— 画面ロジック
 *
 * 流れ: 保存先を選ぶ → ファイルを選ぶ → 自動で読み取って名前を提案 → 確認して保存。
 * 保存はサーバー側で裏で走らせ、画面は段階と経過秒数を出す。
 * 保存に失敗しても一時ファイルはサーバー側に残るので、名前を直して何度でも試せる。
 */
(() => {
  "use strict";

  const APP_VERSION = "1.0.0";
  const API = "./api";
  const SAVE_POLL_MS = 1500;
  const SAVE_PATIENCE_MS = 30 * 60 * 1000;
  const SAVE_SLOW_HINT_SECONDS = 30;
  const RESUME_KEY = "upload.save.pending";

  const els = {
    destinationSelect: document.querySelector("#destinationSelect"),
    destinationHint: document.querySelector("#destinationHint"),
    cameraButton: document.querySelector("#cameraButton"),
    fileButton: document.querySelector("#fileButton"),
    cameraInput: document.querySelector("#cameraInput"),
    fileInput: document.querySelector("#fileInput"),
    picked: document.querySelector("#picked"),
    preview: document.querySelector("#preview"),
    pickedName: document.querySelector("#pickedName"),
    pickedMeta: document.querySelector("#pickedMeta"),
    clearButton: document.querySelector("#clearButton"),
    step3: document.querySelector("#step3"),
    dateInput: document.querySelector("#dateInput"),
    groupInput: document.querySelector("#groupInput"),
    contentInput: document.querySelector("#contentInput"),
    groupOptions: document.querySelector("#groupOptions"),
    namePreview: document.querySelector("#namePreview"),
    reasons: document.querySelector("#reasons"),
    reasonDate: document.querySelector("#reasonDate"),
    reasonGroup: document.querySelector("#reasonGroup"),
    reasonContent: document.querySelector("#reasonContent"),
    reasonRead: document.querySelector("#reasonRead"),
    excerptBox: document.querySelector("#excerptBox"),
    excerpt: document.querySelector("#excerpt"),
    saveButton: document.querySelector("#saveButton"),
    saveHint: document.querySelector("#saveHint"),
    result: document.querySelector("#result"),
    resultName: document.querySelector("#resultName"),
    resultMeta: document.querySelector("#resultMeta"),
    resultLink: document.querySelector("#resultLink"),
    againButton: document.querySelector("#againButton"),
    status: document.querySelector("#status"),
    healthLine: document.querySelector("#healthLine"),
    appVersion: document.querySelector("#appVersion"),
  };

  els.appVersion.textContent = `版 ${APP_VERSION}`;

  const NAME_FIELDS = [els.dateInput, els.groupInput, els.contentInput];
  const state = { file: null, uploadId: "", busy: false, extension: ".pdf" };
  const progress = { timer: null, startedAt: 0, message: "保存の準備をしています" };

  function todayDigits() {
    const now = new Date();
    const y = now.getFullYear();
    const m = String(now.getMonth() + 1).padStart(2, "0");
    const d = String(now.getDate()).padStart(2, "0");
    return y >= 1969 && y <= 2068 ? String(y).slice(2) + m + d : String(y) + m + d;
  }

  // サーバーの naming.compose_filename と同じ規則で、保存される名前を先に見せる
  function composeName() {
    const entered = (els.dateInput.value || "").replace(/[^0-9]/g, "");
    const date = entered.length === 8 ? entered : (entered.slice(0, 6) || todayDigits());
    const group = (els.groupInput.value || "").replace(/[\s「」『』【】\[\]（）()<>:：/\\|,，、。]/g, "").slice(0, 28);
    const content = (els.contentInput.value || "").replace(/[\s「」『』【】\[\]（）()<>:：/\\|,，、。]/g, "").slice(0, 28) || "資料";
    const stem = group ? `${date}${group}_${content}` : `${date}${content}`;
    return `${stem}${state.extension}`;
  }

  function refreshPreview() {
    els.namePreview.textContent = state.uploadId ? composeName() : "—";
  }

  function setStatus(text, kind = "") {
    els.status.textContent = text || "";
    els.status.className = `status${kind ? ` ${kind}` : ""}`;
  }

  function setBusy(busy) {
    state.busy = busy;
    els.saveButton.disabled = busy || !state.uploadId;
    els.cameraButton.disabled = busy;
    els.fileButton.disabled = busy;
    els.destinationSelect.disabled = busy;
    els.clearButton.disabled = busy;
    for (const field of NAME_FIELDS) field.disabled = busy;
  }

  function humanSize(bytes) {
    if (bytes < 1024) return `${bytes} B`;
    if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
    return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  }

  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

  async function readJson(response) {
    // JSON でない応答（ログイン画面・代理のエラー画面など）は**成功として扱わない**
    const type = response.headers.get("content-type") || "";
    let payload = null;
    if (type.includes("json")) {
      try {
        payload = await response.json();
      } catch (error) {
        payload = null;
      }
    }
    if (payload === null || typeof payload !== "object") {
      throw new Error(
        response.ok
          ? `サーバーの返事を読み取れませんでした（${response.status}）。ページを再読み込みして、もう一度お試しください。`
          : `処理に失敗しました（${response.status}）。時間をおいてもう一度お試しください。`,
      );
    }
    if (!response.ok || payload.ok === false) {
      throw new Error(payload.error || `処理に失敗しました（${response.status}）`);
    }
    return payload;
  }

  // ---- 保存の進み具合（1 秒ごとに経過を出す）------------------------------
  function startProgressClock(startedAt, message) {
    progress.startedAt = startedAt || Date.now();
    progress.message = message || "保存の準備をしています";
    stopProgressClock();
    renderProgress();
    progress.timer = setInterval(renderProgress, 1000);
  }

  function updateProgressMessage(message) {
    if (message) progress.message = message;
    renderProgress();
  }

  function renderProgress() {
    const seconds = Math.max(0, Math.round((Date.now() - progress.startedAt) / 1000));
    const note = seconds >= SAVE_SLOW_HINT_SECONDS
      ? "／保存先が混雑しています。そのままお待ちください。画面を閉じても保存は続きます"
      : "";
    setStatus(`${progress.message}…（${seconds} 秒${note}）`, "busy");
  }

  function stopProgressClock() {
    if (progress.timer) clearInterval(progress.timer);
    progress.timer = null;
  }

  // 進行中保存の記録は uploadId をキーにしたマップ（開き直して続きを追える）
  function rememberSave(jobId, uploadId, filename) {
    try {
      const map = pendingSave();
      const existing = map[uploadId];
      map[uploadId] = jobId
        ? { jobId, uploadId, filename: filename || existing?.filename || "", startedAt: existing?.startedAt || Date.now() }
        : { jobId: "", uploadId, filename: filename || existing?.filename || "", startedAt: Date.now() };
      sessionStorage.setItem(RESUME_KEY, JSON.stringify(map));
    } catch (error) {
      /* 進行はサーバー側にあるので、記憶できなくても支障はない */
    }
  }

  function forgetSave(uploadId) {
    try {
      if (!uploadId) {
        sessionStorage.removeItem(RESUME_KEY);
        return;
      }
      const map = pendingSave();
      delete map[uploadId];
      if (Object.keys(map).length) {
        sessionStorage.setItem(RESUME_KEY, JSON.stringify(map));
      } else {
        sessionStorage.removeItem(RESUME_KEY);
      }
    } catch (error) {
      /* 同上 */
    }
  }

  function pendingSave() {
    try {
      const parsed = JSON.parse(sessionStorage.getItem(RESUME_KEY) || "null");
      if (!parsed || typeof parsed !== "object") return {};
      if (parsed.uploadId) return { [parsed.uploadId]: parsed };
      return parsed;
    } catch (error) {
      return {};
    }
  }

  function latestPending() {
    const entries = Object.values(pendingSave());
    if (!entries.length) return null;
    return entries.reduce((a, b) => ((b.startedAt || 0) > (a.startedAt || 0) ? b : a));
  }

  // ---- 画面の状態 --------------------------------------------------------
  async function loadHealth() {
    try {
      const health = await fetch(`${API}/health`, { cache: "no-store" }).then(readJson);
      const deps = health.dependencies || {};
      const missing = Object.entries(deps).filter(([, ok]) => !ok).map(([name]) => name);
      els.healthLine.textContent = missing.length
        ? `サーバーの準備が不完全です（${missing.join(", ")}）。管理者に連絡してください。`
        : `保存できる状態です（保存先 ${health.destination_count} か所・版 ${health.revision}）`;
    } catch (error) {
      els.healthLine.textContent = "サーバーの状態を確認できませんでした。";
    }
  }

  async function loadDestinations() {
    try {
      const payload = await fetch(`${API}/destinations`, { cache: "no-store" }).then(readJson);
      const destinations = payload.destinations || [];
      els.destinationSelect.innerHTML = "";
      if (!destinations.length) {
        els.destinationSelect.innerHTML = '<option value="">保存先がありません</option>';
        els.destinationHint.textContent = "保存先が設定されていません。管理者に連絡してください。";
        return;
      }
      const first = document.createElement("option");
      first.value = "";
      first.textContent = "選んでください";
      els.destinationSelect.appendChild(first);
      for (const destination of destinations) {
        const option = document.createElement("option");
        option.value = destination.key;
        option.textContent = `${destination.name}（${destination.key}）`;
        els.destinationSelect.appendChild(option);
      }
      if (destinations.length === 1) {
        els.destinationSelect.value = destinations[0].key;
      }
      els.destinationHint.textContent = "保存先を選んでください。";
    } catch (error) {
      els.destinationSelect.innerHTML = '<option value="">読み込めませんでした</option>';
      els.destinationHint.textContent = error.message;
    }
  }

  function resetPicked() {
    state.file = null;
    state.uploadId = "";
    els.picked.hidden = true;
    els.preview.hidden = true;
    els.preview.removeAttribute("src");
    els.fileInput.value = "";
    els.cameraInput.value = "";
    els.step3.classList.add("locked");
    els.dateInput.value = "";
    els.groupInput.value = "";
    els.contentInput.value = "";
    refreshPreview();
    els.reasons.hidden = true;
    els.excerptBox.hidden = true;
    els.excerpt.textContent = "";
    els.result.hidden = true;
    els.saveButton.disabled = true;
    els.saveHint.textContent = "まずファイルを選んでください。";
  }

  function showResult(payload) {
    els.result.hidden = false;
    els.result.querySelector("h2").textContent = payload.unverified ? "保存未確認" : "保存しました";
    els.resultName.textContent = payload.filename || "";
    const pieces = [];
    if (payload.destination_name) pieces.push(`保存先: ${payload.destination_name}`);
    if (payload.verification_warning) pieces.push(payload.verification_warning);
    if (payload.size) pieces.push(`大きさ: ${humanSize(payload.size)}`);
    const searchable = payload.searchable_pdf || {};
    if (searchable.status === "created") pieces.push("検索できるPDFにしました");
    else if (searchable.status === "created_rebuilt") pieces.push("PDFを作り直して検索できる形にしました");
    else if (searchable.status === "kept_original") pieces.push("元ファイルを使用（検索用の文字は入っていません）");
    if (payload.elapsed) pieces.push(`所要 ${Math.round(payload.elapsed)} 秒`);
    if (payload.unverified) pieces.push("保存結果を検証できなかったため、一時ファイルを残しています");
    els.resultMeta.textContent = pieces.join(" / ");
    if (payload.web_view_link) {
      els.resultLink.href = payload.web_view_link;
      els.resultLink.hidden = false;
    } else {
      els.resultLink.hidden = true;
    }
    els.result.scrollIntoView({ behavior: "smooth", block: "center" });
  }

  async function analyze(file) {
    if (state.busy) return;
    if (!els.destinationSelect.value) {
      setStatus("先に保存先を選んでください。", "error");
      els.destinationSelect.focus();
      return;
    }
    resetPicked();
    state.file = file;
    els.picked.hidden = false;
    els.pickedName.textContent = file.name;
    els.pickedMeta.textContent = `${humanSize(file.size)} ・ 読み取り中…`;
    if (file.type.startsWith("image/")) {
      els.preview.src = URL.createObjectURL(file);
      els.preview.hidden = false;
    }
    setBusy(true);
    setStatus("中身を読み取って、名前を考えています…", "busy");
    try {
      const form = new FormData();
      form.append("file", file);
      form.append("destination_key", els.destinationSelect.value);
      const payload = await fetch(`${API}/analyze`, { method: "POST", body: form }).then(readJson);
      state.uploadId = payload.upload_id;
      state.extension = payload.extension || ".pdf";
      const parts = payload.parts || {};
      els.dateInput.value = parts.date?.value || "";
      els.groupInput.value = parts.group?.value || "";
      els.contentInput.value = parts.content?.value || "";
      if (payload.group_options?.length) {
        els.groupOptions.innerHTML = "";
        for (const name of payload.group_options) {
          const option = document.createElement("option");
          option.value = name;
          els.groupOptions.appendChild(option);
        }
      }
      refreshPreview();
      els.step3.classList.remove("locked");
      els.reasons.hidden = false;
      els.reasonDate.textContent = `${parts.date?.value || ""}（${parts.date?.reason || ""}）`;
      els.reasonGroup.textContent = parts.group?.value
        ? `${parts.group.value}（${parts.group?.reason || ""}）`
        : "自動では分かりませんでした（空のままで保存できます。分かれば入力してください）";
      els.reasonContent.textContent = `${parts.content?.value || ""}（${parts.content?.reason || ""}）`;
      els.reasonRead.textContent = payload.extraction_status || "";
      if (payload.text_excerpt) {
        els.excerptBox.hidden = false;
        els.excerpt.textContent = payload.text_excerpt;
      }
      els.pickedMeta.textContent = `${humanSize(file.size)} ・ ${payload.extraction_status || ""}`;
      els.saveHint.textContent = "名前を確認してください。違っていたら直せます。";
      els.saveButton.disabled = false;
      setStatus("名前を確認して「この名前で保存する」を押してください。");
      if (!els.groupInput.value) els.groupInput.focus();
    } catch (error) {
      resetPicked();
      els.pickedName.textContent = file.name;
      els.picked.hidden = false;
      setStatus(error.message, "error");
    } finally {
      setBusy(false);
    }
  }

  // 保存ジョブの状態を見る（進行中でも ok:true のため共通の readJson は通さない）
  async function fetchSaveStatus(jobId, uploadId) {
    const params = new URLSearchParams();
    if (jobId) params.set("job_id", jobId);
    if (uploadId) params.set("upload_id", uploadId);
    const response = await fetch(`${API}/save/status?${params}`, { cache: "no-store" });
    let payload = null;
    try {
      payload = await response.json();
    } catch (error) {
      payload = null;
    }
    if (payload === null || typeof payload !== "object") {
      throw new Error(
        response.ok
          ? `サーバーの返事を読み取れませんでした（${response.status}）。ページを再読み込みしてください。`
          : `処理に失敗しました（${response.status}）。時間をおいてもう一度お試しください。`,
      );
    }
    if (!response.ok) {
      const error = new Error(payload.error || `処理に失敗しました（${response.status}）`);
      if (response.status === 404) error.jobMissing = true;
      throw error;
    }
    return payload;
  }

  async function waitForSave(jobId, sessionStartedAt) {
    while (true) {
      await sleep(SAVE_POLL_MS);
      const payload = await fetchSaveStatus(jobId);
      updateProgressMessage(payload.message);
      if (payload.state === "done") return payload.result || {};
      if (payload.state === "error") {
        const error = new Error(payload.error || "保存できませんでした。");
        error.jobTerminal = true;
        throw error;
      }
      if (Date.now() - sessionStartedAt > SAVE_PATIENCE_MS) {
        throw new Error(
          "保存に時間がかかりすぎています。保存先が混雑している可能性があります。このページを開き直すと、保存の続きを追えます。",
        );
      }
    }
  }

  async function save() {
    if (state.busy || !state.uploadId) return;
    const startedAt = Date.now();
    setBusy(true);
    startProgressClock(startedAt, "保存の準備をしています");
    try {
      rememberSave(null, state.uploadId, composeName());
      const payload = await fetch(`${API}/save`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          upload_id: state.uploadId,
          destination_key: els.destinationSelect.value,
          parts: {
            date: els.dateInput.value,
            group: els.groupInput.value,
            content: els.contentInput.value,
          },
          filename: composeName(),
          async: true,
        }),
      }).then(readJson);

      const jobId = payload.job_id;
      if (!jobId) {
        // 同期で結果が返るサーバーでもそのまま動く
        stopProgressClock();
        if (payload.unverified) {
          showResult(payload);
          stayForReSave(state.uploadId);
          return;
        }
        setStatus("保存しました。続けて保存するときは、またファイルを選んでください。");
        showResult(payload);
        forgetSave(state.uploadId);
        finishSaved();
        return;
      }
      rememberSave(jobId, state.uploadId, payload.filename || composeName());
      const result = await waitForSave(jobId, startedAt);
      stopProgressClock();
      if (result.unverified) {
        showResult(result);
        stayForReSave(state.uploadId);
        return;
      }
      setStatus("保存しました。続けて保存するときは、またファイルを選んでください。");
      showResult(result);
      forgetSave(state.uploadId);
      finishSaved();
    } catch (error) {
      stopProgressClock();
      if (error.jobMissing || error.jobTerminal) {
        forgetSave(state.uploadId);
        els.saveHint.textContent = "もう一度「この名前で保存する」を押せます（読み取った内容は残っています）。";
      } else {
        els.saveHint.textContent = "保存がサーバーで進行中かもしれません。このページを開き直すと、保存の続きを追えます。";
      }
      setStatus(error.message, "error");
      els.saveButton.disabled = false;
      if (/同じ名前/.test(error.message)) {
        els.contentInput.focus();
        els.contentInput.select();
      }
    } finally {
      setBusy(false);
    }
  }

  function finishSaved() {
    els.step3.classList.add("locked");
    state.uploadId = "";
    els.saveButton.disabled = true;
    els.saveHint.textContent = "続けて保存するときは、またファイルを選んでください。";
  }

  // 保存結果を検証できなかった場合: ステージングを消さずに再保存できるようにする
  function stayForReSave(uploadId) {
    forgetSave(uploadId);
    setStatus(
      "保存を確認できませんでした。元ファイルを保管し、" +
      "保存先を確認して問題があれば、名前を変えてもう一度保存してください。",
    );
    els.saveHint.textContent = "一時ファイルが残っています。名前を変えて「この名前で保存する」をもう一度押せます。";
  }

  // 画面を再読み込みしても、走っている保存の結果に戻れるようにする
  async function resumePendingSave() {
    const saved = latestPending();
    if (!saved || !saved.uploadId) return;
    const sessionStartedAt = Date.now();
    setBusy(true);
    startProgressClock(sessionStartedAt, "保存の続きを確認しています");
    let jobId = saved.jobId || "";
    try {
      if (!jobId) {
        try {
          const probe = await fetchSaveStatus("", saved.uploadId);
          jobId = probe.job_id;
        } catch (probeError) {
          if (probeError.jobMissing) {
            await sleep(5000);
            const retry = await fetchSaveStatus("", saved.uploadId);
            jobId = retry.job_id;
          } else {
            throw probeError;
          }
        }
        if (!jobId) {
          throw Object.assign(new Error("保存ジョブが見つかりません。最初にもう一度保存してください。"), { jobMissing: true });
        }
        rememberSave(jobId, saved.uploadId, saved.filename);
      }
      const result = await waitForSave(jobId, sessionStartedAt);
      stopProgressClock();
      if (result.unverified) {
        showResult(result);
        state.uploadId = saved.uploadId;
        const ext = String(result.filename || "");
        const dot = ext.lastIndexOf(".");
        if (dot >= 0 && ext.slice(dot + 1)) {
          state.extension = ext.slice(dot);
          refreshPreview();
        }
        stayForReSave(saved.uploadId);
        return;
      }
      setStatus("保存しました。");
      showResult(result);
      forgetSave(saved.uploadId);
      finishSaved();
    } catch (error) {
      if (error.jobMissing || error.jobTerminal) forgetSave(saved.uploadId);
      setStatus(error.message, "error");
    } finally {
      setBusy(false);
    }
  }

  els.cameraButton.addEventListener("click", () => els.cameraInput.click());
  els.fileButton.addEventListener("click", () => els.fileInput.click());
  els.cameraInput.addEventListener("change", () => {
    const file = els.cameraInput.files?.[0];
    if (file) analyze(file);
  });
  els.fileInput.addEventListener("change", () => {
    const file = els.fileInput.files?.[0];
    if (file) analyze(file);
  });
  els.clearButton.addEventListener("click", () => {
    if (state.uploadId) {
      fetch(`${API}/discard`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ upload_id: state.uploadId }),
      }).catch(() => {});
    }
    resetPicked();
    setStatus("");
  });
  els.saveButton.addEventListener("click", save);
  for (const field of NAME_FIELDS) {
    field.addEventListener("input", refreshPreview);
    field.addEventListener("change", refreshPreview);
    field.addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        event.preventDefault();
        save();
      }
    });
  }
  els.destinationSelect.addEventListener("change", () => {
    if (els.destinationSelect.value) setStatus("");
  });
  els.againButton.addEventListener("click", () => {
    els.result.hidden = true;
    resetPicked();
    setStatus("");
    els.fileButton.focus();
  });

  loadHealth();
  loadDestinations();
  resumePendingSave();
})();
