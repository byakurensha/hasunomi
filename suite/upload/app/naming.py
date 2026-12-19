"""ファイル名の自動提案と検証（汎用版）。

命名規則:
    YYMMDD団体名_内容名.拡張子      例: 260702支部_総会_議事録.pdf

やること:
  * 本文（読み取った文字）と元ファイル名から **日付 / 団体名 / 内容名** を推定する
  * 利用者が入力した名前を規則の形へ**寄せる**（2026-09-13_… → 260913…）
  * 規則に合わない名前は**理由の分かる日本語**で拒否する

団体名の候補は保存先ポリシーの `org_names`（既定は空）から読む。
内容 keyword の表は一般的な文書種別のみ（固有情報なし）。
"""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime
from pathlib import Path

import config

MAX_FILENAME_LENGTH = 140
MAX_TOKEN_LENGTH = 28

# 団体名ではなく**種別**を表す語。他に手掛かりが無いときだけ団体名として使う
GENERIC_GROUP_WORDS = ["役員会", "委員会", "研究会"]

# 団体名らしい語を本文から拾うときの形（〜会 / 〜部 など一般的な語尾）
ORG_TOKEN_RE = re.compile(r"([\w一-龥ぁ-んァ-ヶー]{2,10}(?:会|院|社|講|部|委員会|プロジェクト))")
# 日付混じりの語は団体名にしない（日付の断片が 〜会 に吸われる事故へのガード）
DATE_FRAGMENT_RE = re.compile(r"\d+\s*年|\d+\s*月|\d+\s*日")

# 元ファイル名から団体名を拾うときの除外語（内容や一般名詞は団体名にしない）
NOT_ORG_TOKENS = {
    "会議", "資料", "案内", "写真", "名簿", "議事録", "請求", "領収", "見積", "報告",
    "チラシ", "会計", "予算", "決算", "申込", "お知らせ", "スキャン", "スキャン資料",
    "scan", "img", "image", "photo", "document", "doc", "file", "new", "新しい",
    "コピー", "原本", "写し", "pdf", "jpeg", "jpg", "png", "一時", "作業",
}

# 内容名の推定（本文・ファイル名に含まれる語 → 付ける名前）。一般的な文書種別のみ。
CONTENT_RULES = [
    ("議事録", "議事録"), ("会議資料", "会議資料"), ("会議", "会議資料"),
    ("打合せ", "打合せ資料"), ("打ち合わせ", "打合せ資料"),
    ("総会", "総会資料"), ("次第", "次第"), ("日程", "日程"),
    ("案内", "案内"), ("お知らせ", "案内"), ("ご案内", "案内"),
    ("申込", "申込書"), ("申し込", "申込書"), ("名簿", "名簿"),
    ("請求", "請求書"), ("領収", "領収書"), ("見積", "見積書"), ("報告", "報告書"),
    ("チラシ", "チラシ"), ("会計", "会計資料"), ("収支", "会計資料"),
    ("予算", "予算資料"), ("決算", "決算資料"), ("写真", "写真"),
]

# 内容名に使わない行（連絡先・住所・但し書きなど）
CONTACT_RE = re.compile(r"(〒|TEL|tel|電話|FAX|fax|メール|@|http|www\.|丁目|番地|号室)")
LIST_ITEM_RE = re.compile(r"^[\s・\-–—*●○◆□■\d]+[.)、]?\s*")

FILENAME_RE = re.compile(r"^[0-9A-Za-z一-龥ぁ-んァ-ヶー々〆〤._]+$")
DATE_PREFIX_RE = re.compile(r"^(\d{6,8})")
ERA_BASE = {"令和": 2018, "平成": 1988, "昭和": 1925, "大正": 1911, "明治": 1867}

# 2 桁年（YYMMDD）で**一意に表せる**範囲。69-99 は 19xx、00-68 は 20xx と解釈される
# （Python の strptime("%y") と同じ規則）。この範囲外は 8 桁（YYYYMMDD）で表す。
MIN_YYMMDD_YEAR = 1969
MAX_YYMMDD_YEAR = 2068
# 名前の日付として受け付ける暦の範囲
MIN_FILENAME_YEAR = 1868
MAX_FILENAME_YEAR = 2099


def safe_text(value: str) -> str:
    """制御文字を落とし、全角空白などを整える。"""
    value = unicodedata.normalize("NFC", str(value))
    value = re.sub(r"[\x00-\x1f\x7f]", "", value)
    return value.replace("\u3000", " ").strip()


def z2h(value: str) -> str:
    """全角数字を半角へ（読み取りは全角で返すことがある）。"""
    return value.translate(str.maketrans("０１２３４５６７８９", "0123456789"))


def normalize_token(value: str, fallback: str = "") -> str:
    """名前に使える語へ寄せる（記号・空白を除去し、長さを抑える）。"""
    value = safe_text(value)
    value = re.sub(r"[「」『』【】\[\]（）()<>＜＞:：/\\|,，、。.\s]+", "", value)
    return value[:MAX_TOKEN_LENGTH] or fallback


def _is_real_calendar_date(year: int, month: int, day: int) -> bool:
    """暦の上で実在する日付か（表現可能かは見ない）。"""
    if not (1 <= month <= 12 and 1 <= day <= 31):
        return False
    try:
        datetime(year, month, day)
    except ValueError:
        return False
    return True


def _valid_date(year: int, month: int, day: int) -> bool:
    """暦として実在し、名前に使える範囲（1868-2099）の日付か。"""
    if not (MIN_FILENAME_YEAR <= year <= MAX_FILENAME_YEAR):
        return False
    return _is_real_calendar_date(year, month, day)


def date_prefix(year: int, month: int, day: int) -> str:
    """日付の接頭辞を作る。2 桁で一意に表せる年は 6 桁、それ以外は 8 桁（YYYYMMDD）。"""
    if MIN_YYMMDD_YEAR <= year <= MAX_YYMMDD_YEAR:
        return f"{year % 100:02d}{month:02d}{day:02d}"
    return f"{year:04d}{month:02d}{day:02d}"


def resolve_name_parts(date_part: str, group: str, content: str) -> dict[str, str]:
    """保存時の入力部品を、`compose_filename` が実際に使う正規形へ解決する。

    「この値で compose し直すと保存名と一致」を保証する。
    """
    parsed = parse_date_input(date_part)
    if parsed is None:
        today = datetime.now()
        parsed = (today.year, today.month, today.day)
    return {
        "date": date_prefix(*parsed),
        "group": normalize_token(group, ""),
        "content": normalize_token(content, "") or "資料",
    }


def extract_date_candidates(text: str, limit: int = 5) -> list[str]:
    """本文から YYYY/MM/DD 形式の日付候補を拾う（出現順）。"""
    normalized = z2h(safe_text(text))
    candidates: list[str] = []
    seen: set[str] = set()

    def add(year: int, month: int, day: int) -> None:
        if not _valid_date(year, month, day):
            return
        value = f"{year:04d}/{month:02d}/{day:02d}"
        if value not in seen:
            seen.add(value)
            candidates.append(value)

    # 令和8年9月13日 / 平成31年4月1日 のような元号表記
    for era, year_text, month_text, day_text in re.findall(
        r"(令和|平成|昭和|大正|明治)\s*(元|\d{1,2})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日", normalized
    ):
        year = ERA_BASE[era] + (1 if year_text == "元" else int(year_text))
        add(year, int(month_text), int(day_text))

    # 2026年9月13日 / 2026-09-13 / 26.9.13 など
    for year_text, month_text, day_text in re.findall(
        r"(\d{4}|\d{2})\s*[/\-.年]\s*(\d{1,2})\s*[/\-.月]\s*(\d{1,2})\s*日?", normalized
    ):
        year = int(year_text)
        if year < 100:
            year = 1900 + year if year >= 69 else 2000 + year
        add(year, int(month_text), int(day_text))

    # 260913（6 桁）や 2026 09 13（空白区切り）
    for match in re.findall(r"(?:^|[^\d])(\d{6})(?=[^\d]|$)", normalized):
        yy = int(match[:2])
        add(1900 + yy if yy >= 69 else 2000 + yy, int(match[2:4]), int(match[4:6]))
    for year_text, month_text, day_text in re.findall(r"((?:20)\d{2})\s+(\d{1,2})\s+(\d{1,2})", normalized):
        add(int(year_text), int(month_text), int(day_text))

    return candidates[:limit]


def infer_date(text: str) -> tuple[str, str]:
    """日付部（YYMMDD）と、その根拠を返す。見つからなければアップロード日。"""
    for candidate in extract_date_candidates(text):
        year, month, day = (int(part) for part in candidate.split("/"))
        return date_prefix(year, month, day), "本文の日付"
    return datetime.now().strftime("%y%m%d"), "アップロード日"


def infer_group(text: str, original_stem: str) -> tuple[str, str]:
    """団体名を推定する。**自信が無ければ空を返す**（間違った団体名を入れない）。"""
    source = f"{text}\n{original_stem}"
    known = sorted(config.org_names(), key=len, reverse=True)
    for word in known:
        if word in source:
            return normalize_token(word, ""), "既知の団体名"

    for line in [safe_text(line) for line in text.splitlines() if safe_text(line)][:12]:
        if _is_date_like(line) or CONTACT_RE.search(line):
            continue
        for match in ORG_TOKEN_RE.finditer(line):
            token = normalize_token(match.group(1), "")
            if token and token not in NOT_ORG_TOKENS and not DATE_FRAGMENT_RE.search(token):
                return token, "本文の団体らしい語"

    for word in sorted(GENERIC_GROUP_WORDS, key=len, reverse=True):
        if word in source:
            return normalize_token(word, ""), "会の種別（団体名ではない可能性）"

    stem = re.sub(r"^\d{6,8}[-_ ]*", "", original_stem)
    token = normalize_token(re.split(r"[-_＿\s.]", stem)[0], "")
    if 2 <= len(token) <= 12 and token.lower() not in NOT_ORG_TOKENS and not token.isdigit():
        return token, "元ファイル名"
    return "", "分からなかった（団体名は任意）"


def _is_date_like(line: str) -> bool:
    """日付だけの行か（内容名に日付を持ってこないため）。"""
    value = z2h(safe_text(line))
    stripped = re.sub(r"[年月日\s/.\-—–()（）令和平成昭和大正明治元\d]+", "", value)
    return not stripped


def _japanese_ratio(value: str) -> float:
    if not value:
        return 0.0
    japanese = len(re.findall(r"[一-龥ぁ-んァ-ヶー]", value))
    return japanese / len(value)


def _title_score(line: str, index: int) -> float:
    """本文の行が「表題らしいか」を点数にする（高いほど表題らしい）。"""
    score = 0.0
    length = len(line)
    if 3 <= length <= 20:
        score += 2.0
    elif length <= 30:
        score += 1.0
    else:
        score -= 1.0
    score += _japanese_ratio(line) * 2.0
    score += max(0.0, 1.5 - index * 0.2)
    if re.search(r"[。、,]$", line):
        score -= 0.5
    if re.match(r"^\d+[.)、]", line):
        score -= 1.0
    return score


def infer_content(text: str, original_stem: str, avoid: str = "") -> tuple[str, str]:
    """内容名（表題）を推定する。"""
    source = f"{text}\n{original_stem}"
    for keyword, label in CONTENT_RULES:
        if keyword in source:
            return normalize_token(label, "資料"), "内容キーワード"

    best: tuple[float, str] | None = None
    for index, raw in enumerate(line for line in text.splitlines() if safe_text(line)):
        if index >= 15:
            break
        line = normalize_token(raw, "")
        if len(line) < 3 or _is_date_like(raw):
            continue
        if CONTACT_RE.search(raw) or LIST_ITEM_RE.match(raw):
            continue
        if avoid and avoid in line:
            continue
        if line.lower() in NOT_ORG_TOKENS:
            continue
        score = _title_score(line, index)
        if best is None or score > best[0]:
            best = (score, line)
    if best is not None and best[0] > 0:
        return best[1], "本文の表題らしい行"

    parts = re.split(r"[-_＿\s]", original_stem)
    if len(parts) >= 2:
        tail = normalize_token(parts[-1], "")
        if len(tail) >= 3 and tail != avoid:
            return tail, "元ファイル名"
    return "資料", "既定値"


def compose_filename(date_part: str, group: str, content: str, ext: str) -> str:
    """3 つの部品から保存名を組み立てる（UI とサーバーで同じ規則を使う 1 か所）。

    ・日付は YYMMDD の 6 桁（空なら今日で補う）。
    ・日付が空でないが読めない場合は ValueError（今日に黙って置換しない）。
    ・団体名は**任意**。空なら `YYMMDD内容名.ext`。
    ・内容名は空なら「資料」。
    """
    parsed = parse_date_input(date_part)
    if parsed is None:
        today = datetime.now()
        parsed = (today.year, today.month, today.day)
    date_digits = date_prefix(*parsed)
    group_token = normalize_token(group, "")
    content_token = normalize_token(content, "") or "資料"
    suffix = ext if ext.startswith(".") or not ext else f".{ext}"
    stem = f"{date_digits}{group_token}_{content_token}" if group_token else f"{date_digits}{content_token}"
    return truncate_filename(f"{stem}{suffix}")


def parse_date_input(value: str) -> tuple[int, int, int] | None:
    """画面から来た日付（260914 / 19220402 / 2026-09-14 / 令和8年9月13日）を解く。

    空なら None（呼び出し側が今日で補う）。
    空でないが日付として読めなければ ValueError を送出する（今日に黙って置換しない）。
    """
    text = z2h(safe_text(value))
    text = text.split()[0] if text.split() else text
    if not text:
        return None
    patterns: list[tuple[str, str]] = [
        (r"^(\d{8})(?=[^\d]|$)", "yyyymmdd"),
        (r"^(\d{6})(?=[^\d]|$)", "yymmdd"),
        (r"^(\d{4})\s*[年\-_./]\s*(\d{1,2})\s*[月\-_./]\s*(\d{1,2})\s*日?", "ymd4"),
        (r"^(\d{2})\s*[年\-_./]\s*(\d{1,2})\s*[月\-_./]\s*(\d{1,2})\s*日?", "ymd2"),
        (r"^(令和|平成|昭和|大正|明治)\s*(元|\d{1,2})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日?", "era"),
    ]
    for pattern, kind in patterns:
        match = re.match(pattern, text)
        if not match:
            continue
        if kind == "yyyymmdd":
            digits = match.group(1)
            candidate = (int(digits[:4]), int(digits[4:6]), int(digits[6:8]))
        elif kind == "yymmdd":
            digits = match.group(1)
            short = int(digits[:2])
            candidate = ((1900 + short) if short >= 69 else (2000 + short), int(digits[2:4]), int(digits[4:6]))
        elif kind == "era":
            era, year_text, month_text, day_text = match.groups()
            base = ERA_BASE[era]
            candidate = (base + (1 if year_text == "元" else int(year_text)), int(month_text), int(day_text))
        else:
            year_text, month_text, day_text = match.groups()
            year = int(year_text)
            if kind == "ymd2":
                year = 1900 + year if year >= 69 else 2000 + year
            candidate = (year, int(month_text), int(day_text))
        if _valid_date(*candidate):
            return candidate
    raise ValueError("日付が読めませんでした。例: 26.9.13 / 260913 / 2026-09-13 / 令和8年9月13日")


def group_options() -> list[str]:
    """団体名の入力候補（UI の候補リストに使う）。"""
    return sorted({*config.org_names(), *GENERIC_GROUP_WORDS})


def build_suggestion(original_name: str, text: str, image_extensions: set[str] | None = None) -> dict[str, object]:
    """命名の提案一式を組み立てる（UI が根拠を表示できるように理由も返す）。"""
    images = image_extensions or set()
    stem = Path(original_name).stem
    source_ext = Path(original_name).suffix.lower()
    ext = ".pdf" if source_ext == ".pdf" or source_ext in images else Path(original_name).suffix
    date_part, date_reason = infer_date(f"{text}\n{stem}")
    group_part, group_reason = infer_group(text, stem)
    content_part, content_reason = infer_content(text, stem, avoid=group_part)
    return {
        "filename": compose_filename(date_part, group_part, content_part, ext),
        "date": date_part,
        "group": group_part,
        "content": content_part,
        "date_reason": date_reason,
        "group_reason": group_reason,
        "content_reason": content_reason,
        "extension": ext,
        "date_candidates": extract_date_candidates(f"{text}\n{stem}"),
    }


def truncate_filename(name: str, limit: int = MAX_FILENAME_LENGTH) -> str:
    """長すぎる名前を、拡張子を保ったまま縮める。"""
    if len(name) <= limit:
        return name
    suffix = Path(name).suffix
    stem = name[: max(1, limit - len(suffix))]
    return f"{stem}{suffix}"


def normalize_user_filename(name: str, fallback_ext: str = "") -> str:
    """利用者が入力した名前を規則の形へ寄せる。

    受け付ける揺れ: 2026-09-13_名前.pdf / 260913名前.pdf /
    ２０２６年９月１３日_名前.pdf / 名前だけ（日付なし → 今日を付ける）
    """
    value = z2h(safe_text(name))
    if not value:
        value = "資料"
    value = value.replace("/", "_").replace("\\", "_").replace(":", "_")
    value = re.sub(r"\s+", "", value)
    value = re.sub(r"_+", "_", value)
    value = value.lstrip("_")

    suffix = Path(value).suffix
    if not suffix and fallback_ext:
        suffix = fallback_ext
        value = f"{value}{suffix}"
    stem = Path(value).stem if suffix else value

    date_part = ""
    rest = stem
    patterns: list[tuple[str, str]] = [
        (r"^(\d{8})(?=[^\d]|$)", "yyyymmdd"),
        (r"^(\d{6})(?=[^\d]|$)", "yymmdd"),
        (r"^(\d{4})\s*[年\-_./]\s*(\d{1,2})\s*[月\-_./]\s*(\d{1,2})\s*日?\s*[-_._ ]*", "ymd4"),
        (r"^(\d{2})\s*[年\-_./]\s*(\d{1,2})\s*[月\-_./]\s*(\d{1,2})\s*日?\s*[-_._ ]*", "ymd2"),
        (r"^(令和|平成|昭和|大正|明治)\s*(元|\d{1,2})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日?\s*[-_._ ]*", "era"),
    ]
    for pattern, kind in patterns:
        match = re.match(pattern, rest)
        if not match:
            continue
        if kind == "yyyymmdd":
            digits = match.group(1)
            year, month, day = int(digits[:4]), int(digits[4:6]), int(digits[6:8])
        elif kind == "yymmdd":
            digits = match.group(1)
            yy = int(digits[:2])
            year, month, day = (1900 + yy if yy >= 69 else 2000 + yy), int(digits[2:4]), int(digits[4:6])
        elif kind == "era":
            era, year_text, month_text, day_text = match.groups()
            year = ERA_BASE[era] + (1 if year_text == "元" else int(year_text))
            month, day = int(month_text), int(day_text)
        else:
            year_text, month_text, day_text = match.groups()
            year = int(year_text)
            if kind == "ymd2":
                short = int(year_text)
                year = 1900 + short if short >= 69 else 2000 + short
            else:
                year = int(year_text)
            month, day = int(month_text), int(day_text)
        if not _valid_date(year, month, day):
            if kind in {"yyyymmdd", "ymd4", "ymd2", "era"}:
                raise ValueError(f"先頭の日付「{match.group(0).strip()}」が実在しない日付です。確認してください。")
            continue
        date_part = date_prefix(year, month, day)
        rest = rest[match.end():]
        break

    if not date_part:
        date_part = datetime.now().strftime("%y%m%d")
    rest = re.sub(r"^[-_._ ]+", "", rest) or "資料"
    rest = re.sub(r"_+", "_", rest).strip("_") or "資料"
    return truncate_filename(f"{date_part}{rest}{suffix}")


def validate_filename(name: str) -> str:
    """保存名として成立しているか検証する。問題があれば日本語で例外を投げる。"""
    if not name:
        raise ValueError("ファイル名を入力してください。")
    if len(name) > MAX_FILENAME_LENGTH:
        raise ValueError(f"ファイル名が長すぎます（{MAX_FILENAME_LENGTH} 文字まで）。")
    matched = DATE_PREFIX_RE.match(name)
    if not matched:
        raise ValueError("ファイル名の先頭に日付が必要です。例: 260913支部_議事録.pdf")
    digits = matched.group(1)
    valid_8digit_date = len(digits) == 8 and _valid_date(int(digits[:4]), int(digits[4:6]), int(digits[6:8]))
    if not valid_8digit_date and len(digits) < 6:
        raise ValueError("ファイル名の先頭の日付が実在しない日付です。")
    if not valid_8digit_date:
        try:
            datetime.strptime(digits[:6], "%y%m%d")
        except ValueError as exc:
            raise ValueError("ファイル名の先頭の日付が実在しない日付です。") from exc
    if any(char in name for char in "[]#［］＃"):
        raise ValueError("ファイル名に [ ] や # は使えません。")
    if "/" in name or "\\" in name or ".." in name:
        raise ValueError("ファイル名に使えない文字が含まれています。")
    if not FILENAME_RE.fullmatch(name):
        raise ValueError("ファイル名は数字・文字・_・拡張子の「.」を基本にしてください。")
    if not Path(name).suffix:
        raise ValueError("ファイル名に拡張子（.pdf など）を付けてください。")
    return name
