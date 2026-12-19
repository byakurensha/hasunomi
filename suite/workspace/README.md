# Workspace（汎用版）

ページ編集・ブロック編集・添付・履歴（版管理）・検索・ひな形・日次ノート・Office 編集（WOPI/Collabora・
任意）・AI 提案（OpenAI 互換 Gateway・任意）・子アプリ入口（任意）を備えた、Notion 風の軽量ワークスペース。
バックエンドは **Python 標準ライブラリのみ**（ThreadingHTTPServer + SQLite）、フロントは素の ES modules。
依存パッケージなし。

**公開版の注意**:
- 実データ（DB・添付）・秘密・内部固有設定は含みません。初回起動時に空の DB が作られます。
- AI 提案・system 機能・Drive 連携・Office 連携（Collabora/WOPI）は **すべて既定無効**です（env で有効化）。
- ライセンス: suite 直下の LICENSE（MIT・BYAKURENSHA）に従います。

## 起動（単独ローカル）

```sh
cd workspace/
python3 -m server.app --host 127.0.0.1 --port 8789 \
  --db ./Data/workspace.sqlite3 --data ./Data/attachments
# → http://127.0.0.1:8789/
```

- `--web`（既定: リポジトリの `web/`）で静的配信先を変えられます。
- `--port` を省略したときの既定は 8794 です。上の例は `WORKSPACE_PUBLIC_ORIGIN` の既定
  （`http://127.0.0.1:8789`）に合わせて 8789 を明示しています。
- health: `curl http://127.0.0.1:8789/api/health`
- データは `--db` / `--data` の場所にだけ作られます。リポジトリ自体には実データ入りません。

## 設定（env・既定無効の連携）

| env | 既定 | 効果 |
|---|---|---|
| `WORKSPACE_AI_GATEWAY` | （無し＝AI 無効・503） | OpenAI 互換 Gateway URL。有効時のみ AI 提案を呼ぶ |
| `WORKSPACE_AI_MODEL` | `default` | Gateway のモデル名 |
| `WORKSPACE_AI_GATEWAY_KEY` / `$CREDENTIALS_DIRECTORY/gateway.key` | （無し） | Gateway 認証キー（値はログに出さない） |
| `WORKSPACE_SYSTEMMAP_ENABLED` | （無し＝system 機能 404） | `/api/v2/system/*`（全体図・質問メモ）の有効化 |
| `WORKSPACE_DRIVE_POLICY` | （無し＝Drive 連携無効） | 共有ドライブ ID のポリシー JSON へのパス |
| `COOL_DISCOVERY_URL` | （無し＝Office 無効） | Collabora CODE（WOPI）の discovery。設定した場合のみ接続します。未設定時は編集 API が 503・プレビューはローカルの soffice 予備（soffice も無ければ 422） |
| `COOL_CONVERT_URL` | （無し＝無効） | Collabora（coolwsd）の変換 endpoint。設定した場合のみ接続します |
| `WORKSPACE_PUBLIC_ORIGIN` | `http://127.0.0.1:8789` | Office の公開 origin（Collabora と組むとき） |
| `WORKSPACE_WOPI_SRC_BASE` | `http://127.0.0.1:8789/wopi/files` | WOPI src base |

秘密の値はコード・DB・ログ・git に書きません。キーは env か `$CREDENTIALS_DIRECTORY` 経由で渡してください。

## 子アプリの入口（crm / upload / gallery / accounting）

サイドバーの「アプリ」欄は `web/app-view.js` 冒頭の `APPS` 定義（相対パス `/crm/`・`/upload/`・
`/gallery/`・`/accounting/`）を iframe で開きます。**既定は相対パス**です。入口を有効にする
方法は 2 つあります:

1. **同一 origin 配置（既定）**: 4 つの子アプリを Workspace と同一 origin に配置します
   （例: リバースプロキシで `/crm/` → 顧客管理、`/upload/` → アップロード、`/gallery/` →
   ギャラリー、`/accounting/` → 会計）。コードの変更は不要です。
2. **`APPS` の `src` を変更する**: 子アプリが別ポートで立つ場合は、`web/app-view.js` の
   `APPS` の `src` を実在する URL に変更します（例: 顧客管理を `http://127.0.0.1:8787/`）。

子アプリが無い環境では入口のタブを開いても 404 になるだけで、Workspace 本体の機能には
影響しません。

## テスト（隔離・外部通信なし）

```sh
python3 -m pytest tests/server/ -q     # サーバテスト（一時ディレクトリの DB・localhost のみ）
for f in tests/web/*.test.js; do node "$f"; done   # フロントロジックの node テスト
```

- `tests/server/test_public_guards.py` が「既定無効」ガード（system 404・AI 503・Drive 無効・
  Office 無接続）を検査します。

## セキュリティ注意

- サーバは既定で loopback のみ。公開する場合は reverse proxy と認証（例: Cloudflare Access 等）を
  別途構成してください。公開経路からは system 書き込み・削除が拒否される多層防御があります。
- 添付・DB のパス封じ込め（`page_dir_for` / `contained_in`）、楽観的同行制御（409）、原子的
  アップロードは本体の機能として保持しています。
- 実データ・利用者データをこのリポジトリに置かないでください。

## 構成

```
server/      … Python バックエンド（app.py 入口・db・pages・blocks・history・files・search・
               ai・daily・office・wopi・systemmap・purge・templates/）
web/         … フロントエンド（index.html・state・editor・sidebar・nav・merge・save-queue・
               conflict・api・app-view・office-view・daily・history・search・shortcuts・slash・
               page-actions・drive-store・systemmap・ai・blocks/）
tests/       … server（pytest）・web（node）・隔離検査
```