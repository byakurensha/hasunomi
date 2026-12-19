"""空のひな形（docx/xlsx/pptx）を生成する。

- docx/xlsx: 最小 OOXML を zipfile で手作る（python-docx/openpyxl は未導入のため）。
  会計アプリが自作 zipfile XML で XLSX を出すのと同じ方式。
- pptx: python-pptx（導入済み）の既定の空資料を使う。
生成物は server/templates/blank-<kind>.<ext> としてコミットし、サーバは読むだけ。
再生成: python3 server/templates/generate_templates.py（冪等・上書き）。

既定フォントを日本語フォントに固定。
ひな形にフォント指定が無いと Collabora/LibreOffice の既定や fontconfig の
並びで中国語体（Noto Serif SC 等）になる実害があった。
実在する日本語フォント（fc-list :lang=ja: Noto Sans/Serif CJK JP 等）を指定し、
docx は言語を ja-JP にする。Windows/Mac に同名フォントが無い場合は
Word/LibreOffice のフォント置換側で和文フォントに寄る（游明朝/游ゴシック等）ため崩れにくい。
- docx: word/styles.xml の docDefaults（rFonts ascii/hAnsi/eastAsia=Noto Serif CJK JP・lang ja-JP）
- xlsx: styles.xml の既定フォント Noto Sans CJK JP
- pptx: テーマの latin/ea と script=Jpan を Noto Sans CJK JP
"""
from __future__ import annotations

import zipfile
from pathlib import Path

OUT_DIR = Path(__file__).resolve().parent

CONTENT_TYPES_DOCX = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/><Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/></Types>"""

RELS_ROOT_DOC = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>"""

DOCUMENT_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p/><w:sectPr/></w:body></w:document>"""

DOC_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>"""

# 既定フォント・言語の固定。
# docDefaults の rFonts が全 run の既定になる（明示指定の run は各自の書式が残る）。
# eastAsia=Noto Serif CJK JP・lang ja-JP で Chinese 既定（Noto Serif SC 等）になるのを止める。
STYLES_XML_DOC = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Noto Serif CJK JP" w:eastAsia="Noto Serif CJK JP" w:hAnsi="Noto Serif CJK JP" w:cs="Noto Serif CJK JP"/><w:sz w:val="24"/><w:szCs w:val="24"/><w:lang w:val="ja-JP" w:eastAsia="ja-JP" w:bcs="ja-JP"/></w:rPr></w:rPrDefault><w:pPrDefault><w:pPr><w:widowControl w:val="0"/></w:pPr></w:pPrDefault></w:docDefaults><w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/><w:qFormat/></w:style></w:styles>"""

CONTENT_TYPES_XLSX = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/><Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/></Types>"""

RELS_ROOT_XLSX = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>"""

WORKBOOK_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="Sheet1" sheetId="1" r:id="rId1"/></sheets></workbook>"""

WORKBOOK_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/><Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>"""

SHEET_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData/></worksheet>"""

# 既定セル書式は fontId 等を明示する（裸の <xf/> は LibreOffice Calc が
# アプリ既定フォント（Carlito 等）に落とす実測あり）。
STYLES_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><fonts count="1"><font><sz val="11"/><name val="Noto Sans CJK JP"/></font></fonts><fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills><borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders><cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs><cellXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/></cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>"""


def build_docx(path: Path) -> None:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", CONTENT_TYPES_DOCX)
        zf.writestr("_rels/.rels", RELS_ROOT_DOC)
        zf.writestr("word/document.xml", DOCUMENT_XML)
        zf.writestr("word/_rels/document.xml.rels", DOC_RELS)
        zf.writestr("word/styles.xml", STYLES_XML_DOC)


def build_xlsx(path: Path) -> None:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", CONTENT_TYPES_XLSX)
        zf.writestr("_rels/.rels", RELS_ROOT_XLSX)
        zf.writestr("xl/workbook.xml", WORKBOOK_XML)
        zf.writestr("xl/_rels/workbook.xml.rels", WORKBOOK_RELS)
        zf.writestr("xl/worksheets/sheet1.xml", SHEET_XML)
        zf.writestr("xl/styles.xml", STYLES_XML)


def build_pptx(path: Path) -> None:
    from pptx import Presentation  # 導入済み
    Presentation().save(str(path))
    # テーマの既定フォントを日本語フォントに。
    # python-pptx 既定は latin=Calibri・ea=""・script=Jpan=ＭＳ Ｐゴシック で、
    # 無いと fontconfig の並びで中国語体になる。Noto Sans CJK JP に固定。
    import io
    import re as _re
    buf = io.BytesIO()
    with zipfile.ZipFile(path) as zf:
        names = zf.namelist()
        data = {n: zf.read(n) for n in names}
    theme = data["ppt/theme/theme1.xml"].decode("utf-8")
    theme = _re.sub(r'(<a:latin typeface=")[^"]*(")', r'\g<1>Noto Sans CJK JP\g<2>', theme)
    theme = _re.sub(r'(<a:ea typeface=")[^"]*(")', r'\g<1>Noto Sans CJK JP\g<2>', theme)
    theme = theme.replace('<a:font script="Jpan" typeface="ＭＳ Ｐゴシック"/>',
                          '<a:font script="Jpan" typeface="Noto Sans CJK JP"/>')
    data["ppt/theme/theme1.xml"] = theme.encode("utf-8")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for n in names:
            zf.writestr(n, data[n])


def main() -> None:
    build_docx(OUT_DIR / "blank-docx.docx")
    build_xlsx(OUT_DIR / "blank-xlsx.xlsx")
    build_pptx(OUT_DIR / "blank-pptx.pptx")
    for name in ("blank-docx.docx", "blank-xlsx.xlsx", "blank-pptx.pptx"):
        size = (OUT_DIR / name).stat().st_size
        print(f"{name}: {size} bytes")


if __name__ == "__main__":
    main()