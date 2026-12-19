# dc-gmail-bridge — Delta Chat ⇄ Gmail ブリッジ（汎用・単一ファイル版）

Delta Chat の 1 対 1 チャットと Gmail を結ぶ単一ファイルのブリッジです。
指定 Gmail ラベルに付いた受信メールを**読み取りのみ**で Delta Chat へ転送し、
Delta Chat での返信・コマンドを Gmail の送信として処理します。

- **受信は指定ラベルのみ**: `DC_BRIDGE_LABEL`（既定 `DC-Bridge`）ラベルのメールだけを対象とします。
  元メールは Gmail の Inbox に残ります（Gmail に完全な記録を保つ設計）。
- **転送は読み取りのみ**: メール本文・添付の取得は読み取り API のみ。ラベルの作成・削除はしません。
- **送信はユーザー承認モデル**: 送信は Delta Chat で送られてきたユーザーのメッセージが承認です
  （後述）。

## 動作要件

- Python 3.10 以上
- `deltachat_rpc_client`（pip）と `deltachat-rpc-server`（Delta Chat RPC サーバー実行ファイル）
- Gmail API 用 OAuth トークン（環境変数 `GOOGLE_GMAIL_TOKEN_JSON` にトークン JSON を入れます）
- Delta Chat のアカウントセットアップ済み（RPC の accounts ディレクトリに 1 アカウント）

## セットアップ手順

1. **配置**: スクリプト 1 ファイル（`dc-gmail-bridge.py`）を任意のディレクトリに置きます。
   スクリプトの配置ディレクトリを以下 `%BASE` と呼びます。
2. **venv 作成とライブラリ導入**:
   ```sh
   cd %BASE
   python3 -m venv .venv
   .venv/bin/pip install deltachat_rpc_client
   ```
3. **RPC サーバーの配置**: `deltachat-rpc-server` 実行ファイルを
   `%BASE/.venv/bin/deltachat-rpc-server` に置いてください（スクリプトはここを既定値として探します）。
   Delta Chat 本体の配布物から取得するか、配布元の手順に従って配置します。
4. **Delta Chat アカウントのセットアップ**: `%BASE/accounts` に 1 アカウントが設定されている状態にします
   （deltachat-rpc-server の accounts ディレクトリを `%BASE/accounts` として使う前提）。
5. **環境変数（秘密の値はコードに書かず env 経由で渡します）**:
   - `GOOGLE_GMAIL_TOKEN_JSON`（必須）: Gmail API のトークン JSON
     （`{"access_token": "...", "refresh_token": "...", ...}` の形式）。
   - `DC_BRIDGE_OAUTH_CLIENT_JSON`（任意）: OAuth クライアント情報 JSON
     （`client_id` / `client_secret` / `token_uri` 入り。Google の「OAuth クライアントの
     秘密鍵」ファイルと同じ形式、または `{"installed": {...}}` 形式も可）。
     **設定しているときだけ** access_token 期限切れ時のリフレッシュを行います。
     未設定の場合はリフレッシュせずトークンをそのまま使い、リフレッシュはユーザー側で処理してください。
   - `DC_BRIDGE_LABEL`（任意・既定 `DC-Bridge`）: 対象とする Gmail ラベル名。
   - `DC_BRIDGE_POLL_SEC`（任意・既定 `180`）: ラベル poll 間隔（秒）。
   - `DC_BRIDGE_STATE_DIR`（任意・既定 `%BASE/state`）: 状態 JSON・添付の保存先ディレクトリ。
6. **Gmail ラベルの作成**: Gmail 側でラベル `DC-Bridge`（または `DC_BRIDGE_LABEL` で指定した名前）を
   作成し、転送したいメールに付けるようにします（例: フィルタで自動付与）。ラベルが存在しない間、
   ブリッジは 60 秒ごとに再試行します。
7. **初回起動**:
   ```sh
   cd %BASE
   .venv/bin/python dc-gmail-bridge.py
   ```
   起動時に送信先 chat_id を自動判定します（後述）。状態は `%BASE/state/bridge-state.json`
   （ロック付きアトミック更新）、ログは `%BASE/output/bridge.log` に残ります。

### chat_id の自動判定

送信先の Delta Chat 1 対 1 チャットは、起動時に次の規則で決まります。

1. 状態ファイルに保存済みの `chat_id` があればそれを使う。
2. 無ければ RPC のチャット一覧から 1 対 1 チャット（特殊チャット除く）を数え、
   **ちょうど 1 件のときだけ**それを使い、状態ファイルへ保存する。
3. 0 件または複数件の場合はエラーログを出して停止する（自動では選ばない）。

## 送信承認モデル

- **ユーザー起草案は即時送信**: Delta Chat で転送メールを引用して返信する、
  `reply #番号 <本文>`、または `send to <addr> subject <件名> body <本文>` を送ると、
  その返信メッセージ自体が承認とみなされ、受信同時に Gmail へ送信します
  （受付通知を後送します。二重承認はしません）。
- **エージェント起草の下書きは OK ゲート**: ブリッジ側（または運用者が組む自動化側）が
  下書きを作成して提示した場合のみ、「OK」（TTL 15 分）で送信、`discard` で取り下げます。
- 共有版として**承認モデルは実装済み**です。自動化側の下書き生成・運用は各自の環境で
  行ってください。日上限（既定 20 通）のガードも実装済みです。

## 既知の注意

- **accounts.lock**: Delta Chat RPC は 1 accounts ディレクトリにつき 1 プロセスしか使えません。
  2 本目の RPC プロセス（他のブリッジやテスト用）は同名 accounts で不可です。
- **添付は全件配送**: 添付付きメールは添付をすべて取得して Delta Chat へ配送します
  （容量・通信量に注意。保存先は `DC_BRIDGE_STATE_DIR/attachments/<msgId>/`）。
- **state JSON はロック付き更新**: 状態ファイルは 2 スレッドからロック付きでアトミック置換更新されます。
  手動で編集する場合はブリッジ停止中にお願いします。
- **固有名は置換済み**: 元は内部システムから汎用化した版で、コード内の個人名・固有名
  （固有パス・サービス名・固定チャット ID 等）は置換・除去済みです。秘密の値（トークン・キー）は
  コードにも README にも含めていません。

## ライセンス

`dc-gmail-bridge.py` と Workspace Suite のうち、白蓮社（BYAKURENSHA）の自作部分には [MIT License](suite/LICENSE) が適用されます。第三者のソフトウェアにはそれぞれのライセンスが適用されます。

Original work by BYAKURENSHA in `dc-gmail-bridge.py` and Workspace Suite is licensed under the [MIT License](suite/LICENSE). Third-party software retains its own licenses.

Copyright (c) 2026 BYAKURENSHA

## Workspace Suite

白蓮社が日常業務で使うワークスペース系アプリの汎用・共有セットです。
実データはすべて除外済みで、設定は環境変数で渡します。

- `suite/workspace/` … ワークスペース本体（ページ編集＋アプリ入口）
- `suite/crm/` … 顧客管理（サンプルデータのみ）
- `suite/accounting/` … 会計・帳簿（ダミー帳簿のみ）
- `suite/upload/` … ファイルアップロード（保存先は各自の環境で設定）
- `suite/gallery/` … 写真管理（プレースホルダ画像のみ）

顧客管理・会計・アップロード・ギャラリーは、Workspace の子アプリです。Workspace を入口にまとめて使うことも、必要なアプリだけを単独で使うこともできます。メール連携は独立したツールです。

### 導入前の調整

寺院での業務をもとに作ったアプリです。顧客管理には過去帳や法要履歴など、寺院向けの項目があります。会計の配布版は汎用の複式簿記アプリです。導入前にサンプルで試し、顧客管理の項目名や分類、会計の口座・取引分類・年度開始月を、ご自身の業務に合わせて調整してください。

CRM, Accounting, Upload and Gallery can be opened from Workspace or run independently without it. The email bridge is a separate tool.

These apps grew out of our work at a Buddhist temple. CRM includes a register of the deceased and records of memorial services. The published Accounting app is a general-purpose double-entry ledger. Try the sample data first, then adapt CRM fields and categories, accounts, transaction categories and the fiscal year start month to your organization.

詳細は `suite/README.md`。Suite のライセンスは MIT（`suite/LICENSE`）。
