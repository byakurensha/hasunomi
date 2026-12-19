# アップロード アプリ（汎用版）

ファイルを選ぶと中身を読み取り、「日付＋団体名＋内容名」のファイル名を自動で作り、
確認して保存先へ保存する ウェブアプリ。MIT ライセンス（suite 直下の LICENSE）で配布する汎用版。
**既定は外部連携なし・ローカル保存・空（架空）データのみ**で動く。

## 主な機能

- ファイル選択 → テキスト抽出/OCR → 保存名の自動提案（日付は本文・元ファイル名から推定。
  元号・全角数字・`YYYY-MM-DD` など多种の形式に対応）
- 名前は利用者が確認・修正できる（サーバー側の `naming.compose_filename` が唯一の組み立て場所）
- 保存は裏で走らせ、画面は段階と経過秒数を表示（ページを閉じても保存は続く）
- 同名のファイルは上書きしない（名前を変えるよう促す）
- 一時ファイルは TTL（既定 24 時間）で掃除。容量上限・同時実行数の制限付き
- 監査ログ（`data/audit.jsonl`・ローカル）
- 保存先バックエンド:
  - `local`（既定）: サーバー側のディレクトリへ保存。**外部送信なし**
  - `rclone`（**既定は無効**）: `UPLOAD_ENABLE_RCLONE=1` と rclone の設置、
    ポリシー側エントリの `enabled:true` が揃ったときのみ有効

## 動作要件

- Python 3.11 以上（**標準ライブラリのみ**。追加pipインストール不要）
- 任意: `pdftotext`（born-digital PDF の文字取自に使う。無くても動作する）
- 任意: OCR（`UPLOAD_OCR_URL` / `UPLOAD_OCR_CMD`）、検索可能 PDF
  （`UPLOAD_SEARCHABLE_PDF_CMD`）、rclone 保存（上記）— **すべて既定で無効**

## クイックスタート（localhost・空データ）

```bash
cd upload
python3 app/upload_server.py
# → http://127.0.0.1:8080/ で画面が開く
```

同梱の `policy.json` は「ローカル保存先 1 か所のみ」のサンプル。
保存されたファイルは `data/saved/` 以下（`data/` は自動作成）。
動作確認には `samples/sample-document.txt`（架空のテキスト）を使う。

## 設定（env と config.py の CONFIG 節）

| 環境変数 | 既定 | 説明 |
|---|---|---|
| `UPLOAD_HOST` | `127.0.0.1` | 待ち受けホスト（既定はローカルのみ） |
| `UPLOAD_PORT` | `8080` | 待ち受けポート |
| `UPLOAD_DATA_DIR` | `<app>/data` | 一時領域・保存先・監査ログの置き場 |
| `UPLOAD_POLICY_PATH` | `<app>/policy.json` | 保存先ポリシー（JSON） |
| `UPLOAD_MAX_BYTES` | 150MB | 1 ファイルの上限 |
| `UPLOAD_TTL_SECONDS` | 86400 | 一時ファイルの寿命 |
| `UPLOAD_ANALYZE_CONCURRENCY` | 2 | 解析の同時実行数 |
| `UPLOAD_SAVE_CONCURRENCY` | 2 | 保存の同時実行数 |
| `UPLOAD_SAVE_QUEUE_LIMIT` | 8 | 保存キューの上限（超過は 429） |
| `UPLOAD_STAGING_TOTAL_LIMIT_BYTES` | 4GiB | 一時領域の総容量上限 |
| `UPLOAD_OCR_URL` | （空＝無効） | OCR の HTTP エンドポイント（multipart POST → JSON `{"text": ...}`） |
| `UPLOAD_OCR_CMD` | （空＝無効） | OCR コマンド（`{file}` 置換、または引数 1 にパス） |
| `UPLOAD_SEARCHABLE_PDF_CMD` | （空＝無効） | 検索可能 PDF 作成コマンド（`{source}` `{destination}` 置換） |
| `UPLOAD_ENABLE_RCLONE` | `0` | rclone 保存の有効化（`1` で有効・既定は無効） |
| `UPLOAD_RCLONE_BIN` | `rclone` を探索 | rclone のパス |
| `UPLOAD_PDFTOTEXT` / `UPLOAD_PDFINFO` | 探索 | poppler ツールのパス |

## 保存先ポリシー（policy.json）

```json
{
  "destinations": {
    "local": {"name": "ローカル保存先（既定）", "backend": "local", "path": "data/saved", "enabled": true},
    "cloud-example": {"name": "例: クラウドストレージ（既定は無効）", "backend": "rclone", "remote": "", "enabled": false}
  },
  "org_names": []
}
```

- `enabled:true` のエントリだけが画面に出る（`enabled:false` は保存不可）
- `path` は絶対パスまたはアプリルートからの相対パス
- `org_names` は団体名の候補（命名の推定と UI の候補リスト。既定は空）
- **実運用では自前のポリシーを `UPLOAD_POLICY_PATH` で指定する。**
  同梱の policy.json は架空のサンプルであり、実在の保存先・Drive ID・トークンは含めない

## API

| メソッド | パス | 用途 |
|---|---|---|
| GET | `/api/health` | 稼働と依存の状態 |
| GET | `/api/destinations` | 保存先の一覧（`/api/drives` も別名） |
| POST | `/api/analyze`（`/api/suggest` 別名） | 読み取り→保存名提案（保存しない） |
| POST | `/api/save` | 保存（`async:true` なら 202・裏で実行） |
| GET | `/api/save/status?job_id=…` | 保存の段階・経過秒・結果 |
| POST | `/api/discard` | 一時ファイルを捨てる |

## テスト（隔離動作テスト）

```bash
python3 tests/test_upload_app.py
```

- 一時ディレクトリと `127.0.0.1` の空きポートだけで動く（**外部接続なし**）
- 命名関数・HTTP フロー（解析→非同期保存→状態確認→破棄）・同名拒否・
  path traversal 拒否・無効な保存先の拒否・rclone/OCR 既定無効を確認
- 実データ・秘密・外部サービスには一切触れない

## ライセンスと権利

- MIT License（suite 直下の `LICENSE` を共有）
- 本ディレクトリは固有名・内部パス・秘密・実データを含まない汎用版。
  原本（運用中の実装）とは別に、このディレクトリのみを配布する
