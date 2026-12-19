# BYAKURENSHA Workspace Suite（汎用・共有版）

白蓮社（BYAKURENSHA）が日常業務で使うワークスペース系アプリの、
**汎用化・実データ除外済み**の共有セットです。オープンソースの共有財産に
支えられている側として、ちょびっとでも貢献する意図で公開します。

## 収容アプリ

| ディレクトリ | 内容 |
|---|---|
| `workspace/` | ページ編集＋アプリ入口の軽量ワークスペース本体（Python サーバー＋Web フロント） |
| `crm/` | 寺院顧客管理（サンプルデータのみ） |
| `accounting/` | 会計・帳簿（ダミー帳簿のみ） |
| `upload/` | ファイルアップロード（保存先は各自の環境で設定） |
| `gallery/` | 写真管理（プレースホルダ画像のみ） |

各アプリの詳細は各ディレクトリの `README.md` を参照してください。
**実データ（顧客・帳簿・写真・添付）はすべて除外済み**です。

## ライセンス

[MIT License](LICENSE)（Copyright (c) 2026 BYAKURENSHA・自作部分）。

## 公開先（限定）

- GitHub: https://github.com/byakurensha/hasunomi
- 自社サイト: https://byakurensha.lotusvillage.online/share/ （和英）

この 2 か所以外への公開は行いません。

## ローカルでの起動手順（概要）

共通方針:

- Python 3.10 以上（`upload/` アプリは **3.11 以上**。各 README の参照）
- **全アプリとも Python 標準ライブラリのみで動作するため、依存のインストール（pip install）は不要**
  （任意: `gallery/` の HEIC 変換に Pillow・`crm/` の PDF 出力に LibreOffice・
  `upload/` の文字取自に pdftotext / 任意 OCR）
- 設定は**環境変数**で渡します（秘密の値はコードに書きません）
- 既定では **127.0.0.1（ローカルのみ）にバインド**します。サンプルデータ／プレースホルダだけで
  動作確認できます

### workspace/（ワークスペース本体）

```sh
cd workspace
python3 -m server.app --host 127.0.0.1 --port 8789 \
  --db ./Data/workspace.sqlite3 --data ./Data/attachments
# → http://127.0.0.1:8789/
```

- AI 提案・system 機能・Drive 連携・Office 連携（Collabora/WOPI）は**すべて既定で無効**です。
  使う場合のみ env で設定します:
  `WORKSPACE_AI_GATEWAY`（OpenAI 互換 Gateway URL）・
  `WORKSPACE_DRIVE_POLICY`（共有ドライブ ID のポリシー JSON へのパス）・
  `WORKSPACE_SYSTEMMAP_ENABLED`（system 機能の有効化）・
  `COOL_DISCOVERY_URL` / `COOL_CONVERT_URL`（Collabora ワークスペースの discovery / 変換 endpoint。
  設定した場合のみ接続します）
- Office 未設定時は編集 API が 503・プレビューはローカルの soffice 予備へ直接フォールバックします
  （soffice も無い場合は 422）。Collabora を設定済みでエンジンが停止している場合も
  編集 API は 503 を返します（他の機能には影響しません）。
- 詳細と env の一覧は `workspace/README.md` を参照してください。

### 他の 4 アプリ

```sh
cd crm        && ./run-local.sh        # → http://127.0.0.1:8787/（初回は架空サンプルを生成）
cd accounting && python3 app/server.py --host 127.0.0.1 --port 8790    # → http://127.0.0.1:8790/
cd upload     && python3 app/upload_server.py                          # → http://127.0.0.1:8080/
cd gallery    && python3 seed_demo.py \
             && python3 gallery_server.py --host 127.0.0.1 --port 8793 # → http://127.0.0.1:8793/
```

各コマンドは各アプリのディレクトリ内で実行します。ポートと設定の詳細は各 README を参照してください。

## 子アプリの入口の設定（workspace サイドバー）

ワークスペースのサイドバーの「アプリ」欄は、`workspace/web/app-view.js` 冒頭の `APPS` 定義
（相対パス `/crm/`・`/upload/`・`/gallery/`・`/accounting/`）を iframe で開きます。
入口を有効にする方法は 2 つです:

1. **同一 origin 配置（既定）**: 4 つの子アプリを workspace と同一 origin に配置します
   （例: リバースプロキシで `/crm/` → 顧客管理、`/upload/` → アップロード、
   `/gallery/` → ギャラリー、`/accounting/` → 会計）。コードの変更は不要です。
2. **`APPS` の `src` を変更する**: 子アプリが別ポートで立つ場合は、`web/app-view.js` の
   `APPS` の `src` を実在する URL に変更します（例: 顧客管理を `http://127.0.0.1:8787/`）。

子アプリが無い環境では、入口のタブを開いても 404 になるだけで、
ワークスペース本体の機能には影響しません。

## 配布物と整合（SHA256）

- リポジトリ直下の `SHA256SUMS.txt` が**全配布ファイル**（各アプリのファイルと README を含む）
  のハッシュを記録しています。
- 各アプリのディレクトリにも、そのアプリ独自の `SHA256SUMS.txt` があります
  （パスは各アプリのディレクトリからの相対）。
- 検査:

```sh
# リポジトリ直下
sha256sum -c SHA256SUMS.txt
# 各アプリのディレクトリ内（例: crm）
cd suite/crm && sha256sum -c SHA256SUMS.txt
```

## 安全上の注意

- 全アプリは既定で **127.0.0.1（ローカルのみ）にバインドし、認証がありません**。
  公開する場合は、認証・TLS・アクセス制御（リバースプロキシ等）を別途ご自身で
  構成してください。
- **実データ**（顧客・帳簿・写真・添付）や**秘密の値**（トークン・キー）を、
  本ディレクトリ／リポジトリに置かないでください。秘密は環境変数で渡してください。
- 外部連携（AI Gateway・Drive・クラウドストレージ・OCR・Collabora 等）は
  全アプリとも**既定で無効**です。明示的な env 設定があったときだけ有効になります。
- ギャラリーの共有はトークン URL（「持っている人が見られるリンク」でありパスワードでは
 ありません）。不要になったら OFF にするか、トークンを再生成してください。
- このセットは**社内運用そのもの**ではありません。内部運用（認証・ゲートウェイ・
  ドメイン・バックアップ）は含まれません。各環境の要件に合わせてください。
- 第三者への再公開は各自の責任です（MIT の範囲内）。