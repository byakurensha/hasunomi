---
name: simple-slide
description: Create an editable Japanese 16:9 presentation from the bundled eleven-layout simple slide template.
---

# シンプルスライド

制作前にcore rulesのtemplate choice gateに従って確認します。利用者が
同封テンプレートを選んだ場合だけ、11レイアウトを持つODPを使います。
表紙、メッセージ、本文、目次、2列、写真、数値、比較表、進捗、まとめから、
案件に必要なページ番号だけを内容順に選びます。自由制作が選ばれた場合は
この生成コマンドを使いません。

```text
python3 system/template-packs/general-standard/template-pack create-simple-slides OUTPUT.odp \
  --pages 1,3,6,8,11
python3 system/office-tool/office-tool verify OUTPUT.odp \
  --expect-font "Noto Sans CJK JP" --require-bold
```

- 見本文は日本語で、Noto Sans CJK JPを使います。
- 英語で使う場合も、内部名やレイアウトは変えず、見本文だけ置き換えます。
- 団体名、タイトル、本文、写真枠を案件内容に差し替えます。
- `--pages`は必要ページを指定順に抽出し、左上のページ番号を01から自動で
  振り直します。全11ページをそのまま複製してから手作業で整理しません。
- 編集可能なODPを標準成果物とし、PDFは明示された場合だけ作成します。
- 完成後は全ページをPDF化して目視し、文字切れ、重なり、中央揃え、線と
  文字の位置、画像の比率を確認します。
