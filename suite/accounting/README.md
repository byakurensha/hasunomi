# accounting — 汎用会計アプリ（MIT ライセンス）

小規模な複式簿記ヘルパー。Python 標準ライブラリのみで動作し、
外部サービス・OCR・銀行・カード・会計 SaaS への連携は**すべて既定で無効**
（実装された外部連携先は無く、設定枠のみ）。

> 本ソフトは特定の組織の帳簿とは無関係な汎用版であり、
> 含めるデータは架空のデモデータのみ。実データ・実帳簿は含まれない。

## 機能

- 口座・分類の管理
- 取引の手入力・更新・**soft delete**（行と監査ログは残る）
- 証憑（領収書画像/PDF）のアップロード。sha256 重複拒否。
  **現金決済の証憑のみ取引登録できる**（カード証憑は参考資料）
- 現金実査（年度ごとの実査額記録）
- 期首残高
- 年度締め（スナップショット生成・締め年度は変更拒否・理由付き再開）
- 監査ログ（全書き込み操作）
- 整合性検査 `/api/integrity`
- CSV 出力
- simple な Web UI（localhost）

## 必要環境

- Python 3.10 以上（**標準ライブラリのみ。サードパーティ依存なし**）
- ネットワーク接続不要（デフォルトで 127.0.0.1 にバインド）

## 起動方法

```bash
# 空の DB で起動（データディレクトリは ./data に自動作成）
python3 app/server.py --host 127.0.0.1 --port 8790

# 架空のデモデータ（実データではない）を投入して起動
ACCOUNTING_DEMO_SEED=1 python3 app/server.py --demo-seed

# ブラウザで http://127.0.0.1:8790/ を開く
```

設定は `app/server.py` 冒頭の CONFIG 節と環境変数 `ACCOUNTING_*`
（HOST / PORT / DATA_DIR / FISCAL_START_MONTH / ENABLE_INTEGRATIONS / DEMO_SEED）。

## 隔離動作テスト

```bash
python3 tests/smoke_test.py
```

一時ディレクトリに空 DB を作り、架空データで CRUD・soft delete・監査・
証憑登録ガード・年度締め・整合性・CSV・HTTP（127.0.0.1 のみ）を検証する。
本番データ・ネットワークには一切触れない。全チェックが ok なら exit 0。

## 月次再現手順（帳簿を月次で回す）

1. 月内の取引を `POST /api/transaction`（または UI「取引」タブ）で登録する。
2. 現金決済の領収書を `POST /api/receipts/upload`（payment_method=cash）で上げ、
   `POST /api/receipts/<id>/register-transaction` で取引化する。
3. 月末に `/api/export.csv` で当月取引を出力し、外部の帳簿ツールと照合する。
4. 年度末に現金実査（`/api/cash-count`）と期首残高（`/api/opening-balances`）を確認し、
   `/api/integrity` が ok であることを確認してから `/api/annual-closing/generate` で締める。

## ライセンス・権利

- LICENSE: MIT（`../LICENSE` を参照）。
- 本ソフトウェアは汎用版であり、特定の個人・組織の固有情報（名称・口座・
  取引・証憑・内部パス・資格情報）を含まない。

## データと削除

- データは `ACCOUNTING_DATA_DIR` 配下（既定: 本ディレクトリ内の `data/`）に保存されます。
- 本ディレクトリを削除しても、他の場所のデータには影響しません。
