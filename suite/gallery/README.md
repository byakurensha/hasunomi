# gallery — 汎用 写真ギャラリー（MIT・単一サーバ版）

写真ギャラリーの管理画面・取り込み・トークン URL によるギャラリー単位共有を
1 プロセスで提供する汎用版です。Python 標準ライブラリのみで動作し、
外部連携（クラウド・通知・メール等）は**既定で無効**です。
データはローカルの SQLite と画像フォルダにのみ保存されます。

## 構成

```text
gallery_server.py   サーバ本体（API・静的配信・共有ページ。CONFIG 節で設定）
seed_demo.py        デモデータ投入（架空ギャラリー＋プレースホルダ画像のみ）
static/             管理画面と共有ページの HTML/JS/CSS
samples/            プレースホルダ画像（単色 PNG。seed_demo.py が生成も可）
tests/              unittest（一時ディレクトリ・一時サーバのみ使用）
```

## 動作要件

- Python 3.10 以上（標準ライブラリのみ）
- 任意: `Pillow`（pip install pillow）があると HEIC/HEIF の JPEG 変換と
  サムネイル縮小が使えます。無くても動作し、変換は行わずコピーに
  フォールバックします。
- 任意: `GALLERY_HEIC_CONVERTER` に外部変換コマンド（`{src}`/`{dst}` プレースホルダ付き）
  を指定すると、そちらを優先して使います。

## クイックスタート（localhost・空/架空データ）

```sh
cd gallery
python3 seed_demo.py                       # data/ にデモギャラリー（架空）を作成
python3 gallery_server.py --host 127.0.0.1 --port 8793
# ブラウザで http://127.0.0.1:8793/ を開く
```

管理画面ではギャラリーの切り替え・検索・名前変更・取り込み・共有設定が行えます。
共有は**既定 OFF**。ON にするとトークン URL（`/share/<token>/`）が発行されます。
トークンは「持っている人が見られるリンク」でありパスワードではありません。
不要になったら OFF またはトークン再生成ってください。

## 実データとの違い（汎用化ポイント）

- 実写真・実パス・固有名・秘密情報は全て除去済み。同梱画像は単色のプレースホルダのみ。
- 取り込みは `data/inbox/` 内の個別フォルダのみ（任意パス取り込みは拒否）。
  取り込み後、元フォルダは `data/imported/` へ移動します。
- 変更操作（取り込み・共有更新・名前変更）の直前に SQLite を自動バックアップ
  （`data/backups/`）。
- 共有アクセスログはトークン先頭 10 文字のみ記録（`data/run/share_access.jsonl`）。
- 旧版の systemd socket 活化・アイドル自己終了・専用ユーザー・リバースプロキシ
  経路などの運用固有条件は除去し、素の `python3` 起動に統一しています。

## 設定（環境変数・ gallery_server.py 冒頭の CONFIG 節）

| 環境変数 | 既定 | 説明 |
|---|---|---|
| `GALLERY_DATA_DIR` | スクリプト横の `data/` | データ置場（SQLite・画像・inbox・backups・run） |
| `GALLERY_HOST` / `GALLERY_PORT` | `127.0.0.1` / `8793` | 待ち受け（既定はローカルのみ） |
| `GALLERY_PUBLIC_BASE_URL` | 空（`http://host:port` を自動生成） | 共有 URL の基準 |
| `GALLERY_THUMB_MAX_PX` | `720` | サムネイル最大ピクセル |
| `GALLERY_SHARE_EXPIRY_DAYS` | `30` | 共有の既定有効期限（日） |
| `GALLERY_MAX_UPLOAD_BYTES` | 250 MiB | リクエスト上限 |
| `GALLERY_HEIC_CONVERTER` | 空 | HEIC 変換コマンド（`{src}`/`{dst}`） |

CLI: `--host` / `--port` / `--import-folder <inbox内フォルダ>` / `--title`。

## テスト（隔離実行・実データ不使用）

```sh
python3 -m pytest tests -q        # または python3 -m unittest discover tests
```

テストは一時ディレクトリの DB と一時サーバ（ポート 0）のみを使い、
本番データや固定ポートに触れません。

## 権利・ライセンス

- ライセンス: MIT（suite 直下の `LICENSE` を共有。このディレクトリにも同名の
  権利表示として扱う）。
- 依存: Python 標準ライブラリのみ。Pillow は任意（同上ライセンスではないので
  導入する場合のみ利用規約に従う）。
- 同梱のプレースホルダ画像・デモデータは架空であり、第三者の権利を持ちません。

## 既知の制限

- 管理 API に認証はありません。`127.0.0.1` 既定＋リバースプロキシでの認証
  付与を前提にしています（公開する場合は必ず認証レイヤを噛ませてください）。
- HEIC 変換とサムネイル縮小は Pillow/外部コンバーダがある場合のみ。
  無い場合は原ファイルのまま保存・コピーします。