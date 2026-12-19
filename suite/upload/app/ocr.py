"""本文の読み取り（テキスト抽出・任意の OCR）と検索可能 PDF（汎用版）。

既定は**外部連携なし**:
  * プレーンテキスト / Office（XML 直読）/ born-digital PDF（pdftotext があれば）
    から文字を取る。
  * OCR は `UPLOAD_OCR_URL`（HTTP）または `UPLOAD_OCR_CMD`（ローカルコマンド）を
    設定したときだけ使う。既定は無効（空文字を返す）。
  * 検索可能 PDF は `UPLOAD_SEARCHABLE_PDF_CMD` を設定したときだけ作る。
    既定は無効（画像・PDF は原本を保存）。

読み取りに失敗しても例外にしない（命名は元ファイル名から続行できる）。
"""

from __future__ import annotations

import json
import os
import re
import resource
import shutil
import signal
import subprocess
import sys
import tempfile
import zipfile
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

import config

OFFICE_TEXT_MEMBER = {
    ".docx": "word/document.xml",
    ".xlsx": "xl/sharedStrings.xml",
    ".pptx": "ppt/presentation.xml",
}
PLAIN_TEXT_EXTENSIONS = {".txt", ".md", ".csv", ".tsv", ".json", ".html", ".htm"}

# 実在する Office 文書の実 XML は MB 程度まで。巨大 XML の展開を防ぐ上限
MAX_OFFICE_XML_BYTES = 32 * 1024 * 1024

# OCR 描画のページ寸法上限（pt）。異常に大きなページを宣言した PDF の描画暴走を防ぐ
MAX_OCR_PAGE_POINTS = 2880
# 描画対象のページ数上限
MAX_OCR_PAGES = 300

# OCR 子プロセスのアドレス空間上限（バイト）。巨大な描画がシステムを圧迫する前に
# そのプロセスだけ失败する（呼び出し側は原本保存へフォールバック）
OCR_CHILD_ADDRESS_SPACE_LIMIT = 8 * 1024 ** 3

# pdftotext の出力スキャン上限と総量上限
PDFTOTEXT_SCAN_BYTES = 256 * 1024
PDFTOTEXT_MAX_OUTPUT_BYTES = 512 * 1024 * 1024


class SearchableRefused(RuntimeError):
    """決定的に「変換しない」分類（再試行しても同じ結果）。"""


def is_pdf_content(path: Path) -> bool:
    """拡張子ではなく**中身**で PDF か判定する（先頭 1024 バイトの %PDF 署名）。"""
    try:
        with open(path, "rb") as handle:
            head = handle.read(1024)
    except OSError:
        return False
    return re.search(rb"%PDF-\d\.\d", head) is not None


def extract_text(path: Path, original_name: str) -> tuple[str, str]:
    """本文と「どう読んだか」の説明を返す（読み取り失敗でも例外にしない）。"""
    name = original_name or path.name
    ext = Path(name).suffix.lower()

    if ext in config.NO_CONTENT_EXTRACT_EXTENSIONS:
        return "", "この形式からは本文を読めないため、元のファイル名から候補を作りました"

    try:
        if ext == ".pdf" or (ext in config.IMAGE_EXTENSIONS and is_pdf_content(path)):
            return _text_from_pdf(path)
        if ext in config.IMAGE_EXTENSIONS:
            return _text_from_image(path)
        if ext in OFFICE_TEXT_MEMBER:
            return _text_from_office(path, ext)
        if ext in PLAIN_TEXT_EXTENSIONS:
            text = path.read_text(encoding="utf-8", errors="replace")
            return text[: config.MAX_TEXT_CHARS], "ファイルの文字を読み取りました"
    except subprocess.TimeoutExpired:
        return "", "本文の読み取りが時間内に終わりませんでした（時間切れ）"
    except Exception as exc:  # 読み取り失敗で保存自体を止めない
        return "", f"本文を読み取れませんでした（{str(exc)[:120]}）"
    return "", "本文を読めない形式のため、元のファイル名から候補を作りました"


def _text_from_pdf(path: Path) -> tuple[str, str]:
    text = _run_pdftotext(path)
    if len(text.strip()) >= 20:
        return text[: config.MAX_TEXT_CHARS], "PDFの中の文字を読み取りました"
    if not _pages_within_ocr_limit(path, 3):
        if text.strip():
            return text[: config.MAX_TEXT_CHARS], "PDFの中の文字を読み取りました（少ない）"
        return "", "PDFから文字を読み取れませんでした（ページが大きすぎるため OCR をしません）"
    ocr_text = _run_ocr(path)
    if ocr_text.strip():
        return ocr_text[: config.MAX_TEXT_CHARS], "PDFをOCRで読み取りました"
    if text.strip():
        return text[: config.MAX_TEXT_CHARS], "PDFの中の文字を読み取りました（少ない）"
    return "", "PDFから文字を読み取れませんでした"


def _text_from_image(path: Path) -> tuple[str, str]:
    ocr_text = _run_ocr(path)
    if ocr_text.strip():
        return ocr_text[: config.MAX_TEXT_CHARS], "画像をOCRで読み取りました"
    return "", "画像から文字を読み取れませんでした（写真が不鮮明かもしれません）"


def _text_from_office(path: Path, ext: str) -> tuple[str, str]:
    member = OFFICE_TEXT_MEMBER[ext]
    with zipfile.ZipFile(path) as archive:
        if member not in archive.namelist():
            return "", "ファイルの中身から文字を取り出せませんでした"
        with archive.open(member) as reader:
            data = reader.read(MAX_OFFICE_XML_BYTES + 1)
    if len(data) > MAX_OFFICE_XML_BYTES:
        return "", "ファイルの中身が大きすぎるため、文字の読み取りを中止しました"
    root = ET.fromstring(data)
    text = "\n".join(chunk.strip() for chunk in root.itertext() if chunk.strip())
    if text.strip():
        return text[: config.MAX_TEXT_CHARS], "ファイルの中の文字を読み取りました"
    return "", "ファイルの中に文字が見つかりませんでした"


def _run_pdftotext(path: Path) -> str:
    if not config.PDFTOTEXT:
        return ""
    with tempfile.TemporaryFile("w+b") as handle:
        result = _run_process_group(
            [config.PDFTOTEXT, "-layout", str(path), "-"],
            stdout=handle, timeout=60,
            fsize_limit=PDFTOTEXT_MAX_OUTPUT_BYTES,
        )
        if result.returncode != 0:
            return ""
        handle.seek(0, 2)
        if handle.tell() > PDFTOTEXT_MAX_OUTPUT_BYTES:
            return ""
        handle.seek(0)
        data = handle.read(PDFTOTEXT_SCAN_BYTES)
    return _clean(data.decode("utf-8", errors="replace"))


def _limit_child_address_space() -> None:
    """子プロセス（孫プロセスへも継承）の VA 上限を設定する。"""
    try:
        resource.setrlimit(
            resource.RLIMIT_AS,
            (OCR_CHILD_ADDRESS_SPACE_LIMIT, OCR_CHILD_ADDRESS_SPACE_LIMIT),
        )
    except (ValueError, OSError):
        pass


def _run_process_group(command: list[str], *, timeout: float,
                       fsize_limit: int | None = None, **kwargs: Any) -> subprocess.CompletedProcess:
    """独立したプロセスグループとして実行し、タイムアウト時はグループごと kill する。"""
    def preexec_fn() -> None:
        _limit_child_address_space()
        if fsize_limit is not None:
            limit = int(fsize_limit)
            try:
                resource.setrlimit(resource.RLIMIT_FSIZE, (limit, limit))
            except (ValueError, OSError):
                pass

    process = subprocess.Popen(
        command, start_new_session=True, preexec_fn=preexec_fn, **kwargs,
    )
    try:
        stdout, stderr = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except OSError:
            pass
        try:
            process.wait(timeout=10)
        except Exception:  # noqa: BLE001 - 回収は最善努力
            pass
        raise
    return subprocess.CompletedProcess(process.args, process.returncode, stdout, stderr)


def _run_ocr(path: Path) -> str:
    """任意の OCR を呼ぶ（既定は無効）。

    * `UPLOAD_OCR_URL`: ファイルを multipart POST し、JSON {"text": "..."} または
      プレーンテキストの応答を受け取る。
    * `UPLOAD_OCR_CMD`: コマンドはファイルパスを引数 1 として呼び、stdout を本文と
      する（`{file}` を含む場合は置換）。
    """
    if config.OCR_URL:
        return _ocr_via_url(path)
    if config.OCR_CMD:
        return _ocr_via_cmd(path)
    return ""


def _ocr_via_url(path: Path) -> str:
    import mimetypes
    import urllib.request
    import uuid

    boundary = f"upload-{uuid.uuid4().hex}"
    mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    body = b"".join([
        f"--{boundary}\r\n".encode(),
        f'Content-Disposition: form-data; name="file"; filename="{path.name}"\r\n'.encode(),
        f"Content-Type: {mime}\r\n\r\n".encode(),
        path.read_bytes(),
        f"\r\n--{boundary}--\r\n".encode(),
    ])
    request = urllib.request.Request(
        config.OCR_URL,
        data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    with urllib.request.urlopen(request, timeout=config.TEXT_EXTRACT_TIMEOUT_SECONDS) as response:
        raw = response.read().decode("utf-8", errors="replace")
    try:
        payload = json.loads(raw)
        if isinstance(payload, dict):
            return _clean(str(payload.get("text") or ""))
    except json.JSONDecodeError:
        pass
    return _clean(raw)


def _ocr_via_cmd(path: Path) -> str:
    template = config.OCR_CMD
    if "{file}" in template:
        command = [part.replace("{file}", str(path)) for part in template.split()]
    else:
        command = [*template.split(), str(path)]
    result = _run_process_group(
        command, timeout=config.TEXT_EXTRACT_TIMEOUT_SECONDS,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    if result.returncode != 0:
        raise RuntimeError((result.stderr or "").strip().splitlines()[-1][:200] if result.stderr else "OCR に失敗しました")
    return _clean(result.stdout or "")


def _pdf_page_sizes(path: Path, limit: int | None = None) -> list[tuple[float, float]] | None:
    """ページの寸法 (w, h) pt の一覧。読めない場合も None（呼び出し側は描画しない）。"""
    if not config.PDFINFO:
        return None
    try:
        first = _run_process_group(
            [config.PDFINFO, str(path)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=10,
        )
        if first.returncode != 0:
            return None
        page_lines = re.findall(r"^Pages:\s*(\d+)\s*$", first.stdout, re.MULTILINE)
        if len(page_lines) != 1:
            return None
        count = int(page_lines[0])
        upto = count if limit is None else min(limit, count)
        if upto <= 0:
            return None
        result = _run_process_group(
            [config.PDFINFO, "-f", "1", "-l", str(upto), "-box", str(path)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=10,
        )
        found = re.findall(
            r"^Page\s*(\d+)\s*MediaBox:\s*"
            r"(-?[\d.]+(?:[eE][+-]?\d+)?)\s+(-?[\d.]+(?:[eE][+-]?\d+)?)\s+"
            r"(-?[\d.]+(?:[eE][+-]?\d+)?)\s+(-?[\d.]+(?:[eE][+-]?\d+)?)",
            result.stdout,
            re.MULTILINE,
        )
        if len(found) != upto:
            return None
        numbers = sorted(int(n) for n, *_ in found)
        if numbers != list(range(1, upto + 1)):
            return None
        return [
            (abs(float(x1) - float(x0)), abs(float(y1) - float(y0)))
            for _, x0, y0, x1, y1 in found
        ]
    except (subprocess.TimeoutExpired, OSError):
        return None


def _pages_within_ocr_limit(path: Path, limit: int | None = None) -> bool:
    """描画対象ページが全て OCR 描画の上限内か。読めない場合も False（安全側）。"""
    sizes = _pdf_page_sizes(path, limit)
    if sizes is None:
        return False
    return all(w <= MAX_OCR_PAGE_POINTS and h <= MAX_OCR_PAGE_POINTS for w, h in sizes)


def make_searchable_pdf(source: Path, destination: Path, *, force: bool = False) -> None:
    """検索できる PDF を作る（外部コマンドが設定されているときのみ）。

    `UPLOAD_SEARCHABLE_PDF_CMD` は `{source}` と `{destination}` を置換して呼ぶ
    （置換がない場合は source を引数 1、destination を引数 2として渡す）。
    失敗したら例外（呼び出し側は原本保存へ進む）。
    """
    if not config.SEARCHABLE_PDF_CMD:
        raise SearchableRefused("検索可能PDFを作る外部コマンドが設定されていません")
    # 巨大ページゲート
    source_sizes: list[tuple[float, float]] | None = None
    if source.suffix.lower() == ".pdf" or is_pdf_content(source):
        source_sizes = _pdf_page_sizes(source)
        if (
            source_sizes is None
            or len(source_sizes) > MAX_OCR_PAGES
            or not all(
                w <= MAX_OCR_PAGE_POINTS and h <= MAX_OCR_PAGE_POINTS for w, h in source_sizes
            )
        ):
            raise SearchableRefused("検索可能PDFを作れませんでした（ページが大きすぎるか多すぎるため変換しません）")
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        destination.unlink()
    template = config.SEARCHABLE_PDF_CMD
    if "{source}" in template or "{destination}" in template:
        command = [
            part.replace("{source}", str(source)).replace("{destination}", str(destination))
            for part in template.split()
        ]
    else:
        command = [*template.split(), str(source), str(destination)]
    result = _run_process_group(
        command, timeout=config.SEARCHABLE_PDF_TIMEOUT_SECONDS * 4,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    if result.returncode != 0 or not destination.is_file() or destination.stat().st_size == 0:
        detail = (result.stderr or result.stdout or "").strip().splitlines()
        message = detail[-1][:200] if detail else "理由不明"
        raise RuntimeError(f"検索可能PDFを作れませんでした（{message}）")


def _clean(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"^[ \t]*---\s*page\s*\d+\s*---[ \t]*$", "", text, flags=re.MULTILINE | re.IGNORECASE)
    text = re.sub(r"^[ \t]*---\s*\d+\s*ページ\s*---[ \t]*$", "", text, flags=re.MULTILINE)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


@contextmanager
def _temp_dir():
    directory = Path(tempfile.mkdtemp(prefix="upload-ocr-"))
    try:
        yield directory
    finally:
        shutil.rmtree(directory, ignore_errors=True)
