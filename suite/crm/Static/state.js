// 共有状態・スキーマ定数・rows 索引（自動分割・ロジック変更なし）

import { fieldSheetsFromOds } from "./fields.js?v=20261218-1";
import { loadNotes, loadSaveStatus } from "./storage.js?v=20261218-1";
import { noteDigest, rowText } from "./util.js?v=20261218-1";

// 画面用データはサーバーが生成する app-data.js（window.CRM_DATA）から読む。
// データが無い環境（file:// 等）では読み取り専用フォールバックになる。
  export const data = typeof window !== "undefined" ? window.CRM_DATA : undefined;

  export const storageKey = "templeRegistryReviewNotes.v1";

  export const fieldDefinitionStorageKey = "templeRegistryFieldDefinitions.v1";

  export const saveStatusStorageKey = "templeRegistrySaveStatus.v1";

  // サーバー経由（app-data.js 済み）のときだけ API 連携を有効にする。
  export const apiMode = data !== undefined;

  export const apiBasePath = typeof window !== "undefined" ? new URL("./api/", window.location.href).pathname : "/api/";

  // 外部保存連携（添付ファイル）の設定はサーバーの env から app-config.js で受け取る。
  // 既定は空＝**無効**（外部連携なし）。有効にする場合のみ URL/ラベルを設定する。
  const appConfig = (typeof window !== "undefined" && window.CRM_CONFIG) || {};
  export const UPLOAD_API_BASE = String(appConfig.uploadApiBase || "");
  export const obituaryAttachmentDriveKey = String(appConfig.attachmentDriveKey || "");
  export const obituaryAttachmentDriveName = String(appConfig.attachmentDriveName || "外部保存先（未設定）");

  // 2026-10-07 修正（per-key ストレージ）: 候補・墓碑を「1 キー = 1 ノート」の個別キーで
  // 保存する。旧方式は localStorage の全オブジェクトを読み書きし、複数タブが並行に
  // 読み書きすると最後の書き込みが相手のキーまで上書きしていた（候補消失）。
  // 個別キーなら各タブが「自分のキーのみ」を書き、他タブのキーは触らない。
  // 2026-10-07 修正（TDZ）: state リテラルの loadNotes()（下）が
  // migrateLegacyNotesStorage/listStoredNoteKeys を呼ぶため、const storageKeyPrefix は
  // state 初期化より前に行かないと temporal dead zone で ReferenceError を投げる
  // （localStorage が空で無い環境では候補が黙って消失した）。
  export const storageKeyPrefix = storageKey + ":";

  export const state = {
    view: "representatives",
    selectedRepresentativeId: "",
    detailTab: "current",
    representativeSearch: "",
    representativeFilter: "all",
    pastSearch: "",
    // 2026-12-14: 法事連絡リスト。期間キー（memorialPeriods の値）と実施済み表示。
    // 旧 memorialTimingFilter（thisMonth 等の値体系）と memorialHistoryFilters は廃止。
    memorialPeriod: "default",
    memorialShowCompleted: false,
    memorialFreeSearch: "",
    annualSearchFilters: {},
    mailingListRepIds: [],
    mailingListOpen: false,
    sheetName: "代表マスター",
    sheetSearch: "",
    sheetPage: 1,
    sheetPageSize: 50,
    fieldSheetName: "代表マスター",
    memorialSubjectId: "",
    fieldDefinitions: {},
    fieldDefinitionVersion: data?.fieldDefinitionVersion ?? null,
    attachmentUploads: {},
    notes: loadNotes(),
    saveStatus: loadSaveStatus(),
  };

  export const notesTombstones = {};

  export let notesBaseline = {};

  export function syncNotesBaseline() {
    notesBaseline = Object.fromEntries(Object.entries(state.notes).map(([key, note]) => [key, noteDigest(note)]));
  }

  export const sheets = data ? data.sheets : {};

  export const rows = {
    reps: sheetRows("代表マスター"),
    current: sheetRows("現在帳明細"),
    past: sheetRows("過去帳明細"),
    memorial: sheetRows("法要履歴"),
    annual: sheetRows("年次申込"),
    attachments: sheetRows("添付メタデータ"),
    fieldDefinitions: sheetRows("項目定義"),
  };

  export const defaultFieldSheets = [
    "代表マスター",
    "現在帳明細",
    "過去帳明細",
    "法要履歴",
    "年次申込",
  ].filter((name) => sheets[name]);

  export const fieldSheets = fieldSheetsFromOds();

  export const allowedViews = new Set(["representatives", "representative-add", "past-search", "memorial-search", "annual-search", "fields", "detail", "admin", "notes"]);

  export const allowedDetailTabs = new Set(["master", "current", "past", "memorial", "annual"]);

  export const fixedChecks = {
    memorial: {
      title: "法要履歴 固定項目",
      noteTargetType: "法要履歴項目",
      noteLabel: "法要履歴",
      sourceFields: ["法事項目", "元データ内容"],
      items: [
        ["葬儀", ["葬儀"]],
        ["四十九日", ["四十九日", "49日"]],
        ["一周忌", ["一周忌"]],
        ["三回忌", ["三回忌"]],
        ["七回忌", ["七回忌"]],
        ["十三回忌", ["十三回忌"]],
        ["十七回忌", ["十七回忌"]],
        ["二十三回忌", ["二十三回忌"]],
        ["二十七回忌", ["二十七回忌"]],
        ["三十三回忌", ["三十三回忌"]],
      ],
    },
    annual: {
      title: "各種申込 固定項目",
      noteTargetType: "各種申込項目",
      noteLabel: "各種申込",
      sourceFields: ["年次項目", "元データ内容"],
      items: [
        ["寺報送付", ["寺報送付"]],
        ["年間祈願", ["年間祈願", "祈願"]],
        ["年間回向", ["年間回向", "回向"]],
        ["塔婆申込", ["塔婆申込", "お盆塔婆", "盂蘭盆", "お盆", "盆", "春彼岸塔婆", "春彼岸", "秋彼岸塔婆", "秋彼岸"]],
      ],
    },
  };

  // 2026-10-07: TDZ 修正。下の const 宣言を起動処理より前に集約する。
  // 深リンク（?view=detail 等）や保存後の reloadFromOds では、宣言行に到達する
  // より前に setView / renderAll が走り、旧配置では const の参照が ReferenceError
  // になって画面全体が止まっていた。すべて純データで依存が無い。
  export const SHEET_ID_FIELDS = {
    法要履歴: ["法要ID", "法事ID", "過去帳ID"],
    年次申込: ["年次申込ID", "代表ID"],
    添付メタデータ: ["添付ID"],
    現在帳明細: ["現在帳ID", "代表ID"],
    過去帳明細: ["過去帳ID", "代表ID"],
    代表マスター: ["代表ID"],
  };

  export const DEFAULT_ID_FIELDS = ["現在帳ID", "過去帳ID", "法要ID", "法事ID", "年次申込ID", "候補ID", "代表ID"];

  export const MIN_SHORT_YEAR = 1969;   // 2 桁で一意に表せる範囲（アップロード アプリと同じ規則）

  export const MAX_SHORT_YEAR = 2068;

  export const ERA_STARTS = [
    { name: "明治", at: [1868, 10, 23] },
    { name: "大正", at: [1912, 7, 30] },
    { name: "昭和", at: [1926, 12, 25] },
    { name: "平成", at: [1989, 1, 8] },
    { name: "令和", at: [2019, 5, 1] },
  ];

  export const byRep = buildRepresentativeIndex();

  export function sheetRows(name) {
    return sheets[name]?.rows || [];
  }

  export function sheetHeaders(name) {
    return sheets[name]?.headers || [];
  }

  export function buildRepresentativeIndex() {
    const index = new Map();
    rows.reps.forEach((rep) => {
      const id = rep["代表ID"];
      index.set(id, {
        rep,
        current: [],
        past: [],
        memorial: [],
        annual: [],
        searchText: rowText(rep),
      });
    });
    const attach = (items, key) => {
      items.forEach((item) => {
        const id = item["代表ID"];
        if (!index.has(id)) return;
        index.get(id)[key].push(item);
        index.get(id).searchText += " " + rowText(item);
      });
    };
    attach(rows.current, "current");
    attach(rows.past, "past");
    attach(rows.memorial, "memorial");
    attach(rows.annual, "annual");
    return index;
  }

  syncNotesBaseline();
