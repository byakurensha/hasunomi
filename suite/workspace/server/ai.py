"""AI 機能（提案のみ・DB への本文書き込みなし）。

推論は OpenAI 互換の Gateway（env WORKSPACE_AI_GATEWAY で指定）経由のみ。
**既定では無効**（WORKSPACE_AI_GATEWAY を設定しない場合、AI エンドポイントは 503 を返す）。
モデル名は env WORKSPACE_AI_MODEL（既定 "default"）。

資格情報は $CREDENTIALS_DIRECTORY/gateway.key（systemd LoadCredential 等）または
env WORKSPACE_AI_GATEWAY_KEY から読む。
コード・DB・ログ・git にキーを書かない。ログには本文を出さず、件数・action・所要時間だけ。
"""
from __future__ import annotations

import json
import os
import re
import socket
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler
from typing import Any

from . import db
from .http_util import (
    NOTE_TEXT_MAX,
    ApiError,
    clean_text,
    json_response,
    now_iso,
    read_json,
)

# 既定は無効（WORKSPACE_AI_GATEWAY 未設定時は AI を使わない）。テストでは env で差し替える。
DEFAULT_GATEWAY_URL = ""
DEFAULT_MODEL = "default"
DEFAULT_TIMEOUT_SECONDS = 120.0
AI_INPUT_MAX = 8000          # 入力上限（超過は 400・黙切り詰めなし）
AI_INSTRUCTION_MAX = 2000    # draft の instruction 上限
MAX_OUTPUT_TOKENS = 1024
NOTE_CONTEXT_MAX = 6000      # 回答案の文脈（system ページ本文）の上限


def gateway_url() -> str:
    return (os.environ.get("WORKSPACE_AI_GATEWAY") or DEFAULT_GATEWAY_URL).rstrip("/")


def ai_configured() -> bool:
    """AI が使える設定か（Gateway URL が指定されているか）。既定は無効。"""
    return bool(gateway_url())


def ai_model() -> str:
    return os.environ.get("WORKSPACE_AI_MODEL") or DEFAULT_MODEL


def ai_timeout() -> float:
    try:
        return float(os.environ.get("WORKSPACE_AI_TIMEOUT") or DEFAULT_TIMEOUT_SECONDS)
    except ValueError:
        return DEFAULT_TIMEOUT_SECONDS


def api_key() -> str:
    """キーの読み取り（値はログ・応答・git に出さない）。

    systemd 等の LoadCredential が置いた $CREDENTIALS_DIRECTORY/gateway.key。
    一時試験: env WORKSPACE_AI_GATEWAY_KEY（値を表示しない経路で渡す用）。
    どちらも無ければ空（認証なしで送る＝モック Gateway 用）。
    """
    directory = os.environ.get("CREDENTIALS_DIRECTORY") or ""
    if directory:
        path = os.path.join(directory, "gateway.key")
        try:
            with open(path, "r", encoding="utf-8") as fh:
                key = fh.read().strip()
            if key:
                return key
        except OSError:
            pass
    return (os.environ.get("WORKSPACE_AI_GATEWAY_KEY") or "").strip()


# --- action ごとの日本語システムプロンプト（出力は本文だけ・前置き禁止） ---------

_NO_PREAMBLE = "出力は本文だけです。前置き・説明・「以上」等の结语・コードフェンスを書かないでください。"

ACTIONS: dict[str, dict[str, Any]] = {
    "proofread": {
        "prompt": (
            "あなたは日本語の校正担当です。入力文の誤字脱字・表記ゆれ・送り仮名・助詞の間違いを"
            "修正してください。内容や主張は変えないでください。"
            "出力は JSON のみで、次の形式にしてください: "
            '{"fixed": "修正後の本文", "changes": ["修正点1", "修正点2"]}。'
            "修正がなければ changes は空配列にしてください。" + _NO_PREAMBLE
        ),
        "json": True,
    },
    "polish": {"prompt": "以下の文章の意味は変えずに、読みやすく整えてください。" + _NO_PREAMBLE},
    "shorter": {"prompt": "以下の文章の意味を保ったまま、半分程度に短く要約してください。" + _NO_PREAMBLE},
    "longer": {"prompt": "以下の文章の内容から、補足や説明を加えて詳しく長く書き直してください。事実のない創作はしないこと。" + _NO_PREAMBLE},
    "polite": {"prompt": "以下の文章を丁寧な敬語（です・ます調またはそれ以上の敬語）に書き直してください。" + _NO_PREAMBLE},
    "casual": {"prompt": "以下の文章を親しみやすいカジュアルな話し言葉に書き直してください。" + _NO_PREAMBLE},
    "bullets": {"prompt": "以下の文章を箇条書き（各項目 1 行・「- 」始まり）に整理し直してください。" + _NO_PREAMBLE},
    "translate_en": {"prompt": "以下の文章を英語に翻訳してください。" + _NO_PREAMBLE},
    "translate_ja": {"prompt": "以下の文章を自然な日本語に翻訳してください。" + _NO_PREAMBLE},
    "explain": {"prompt": "以下の文章が何を言っているのか、日本語で分かりやすく説明してください。" + _NO_PREAMBLE},
    "summarize": {"prompt": "以下の文章を要点つきの要約にしてください（3〜5 行）。" + _NO_PREAMBLE},
    "action_items": {"prompt": "以下の文章から「やること」だけを抜き出し、1 行 1 項目の箇条書きにしてください。やることがない場合は「やることはありません。」とだけ返してください。" + _NO_PREAMBLE},
    "continue": {"prompt": "以下の文章の続きを自然に書いてください。書いた分だけ本文として返し、続きではない文は書かないでください。" + _NO_PREAMBLE, "temperature": 0.7},
    "draft": {"prompt": "次の指示に合う下書きを日本語で書いてください。指示だけを読み、指示文そのものは返さないでください。" + _NO_PREAMBLE, "temperature": 0.7},
}


class GatewayBusy(Exception):
    """Gateway が 429（lane 満杯）。Retry-After（秒・不明なら None）を運ぶ。"""

    def __init__(self, retry_after: int | None) -> None:
        super().__init__("busy")
        self.retry_after = retry_after


class GatewayError(Exception):
    """Gateway のその他の失敗（接続不可・5xx・空応答・401 等）。"""


def _parse_retry_after(value: str | None) -> int | None:
    text = (value or "").strip()
    if not text.isdigit():
        return None
    return max(0, int(text))


def call_gateway(system_prompt: str, user_text: str, temperature: float = 0.3) -> str:
    """OpenAI 互換 /v1/chat/completions へ 1 回だけ送る（再試行しない・429 は従う）。"""
    if not ai_configured():
        raise ApiError("AI は設定されていません（WORKSPACE_AI_GATEWAY を設定してください）。", 503)
    url = gateway_url() + "/v1/chat/completions"
    body = {
        "model": ai_model(),
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_text},
        ],
        "temperature": temperature,
        "max_tokens": MAX_OUTPUT_TOKENS,
        "stream": False,
    }
    headers = {"Content-Type": "application/json"}
    key = api_key()
    if key:
        headers["Authorization"] = "Bearer " + key
    request = urllib.request.Request(url, json.dumps(body, ensure_ascii=False).encode("utf-8"), headers)
    try:
        with urllib.request.urlopen(request, timeout=ai_timeout()) as response:
            data = json.load(response)
    except urllib.error.HTTPError as exc:
        if exc.code == 429:
            raise GatewayBusy(_parse_retry_after(exc.headers.get("Retry-After"))) from None
        raise GatewayError(f"gateway http {exc.code}") from None
    except (urllib.error.URLError, socket.timeout, TimeoutError, OSError) as exc:
        raise GatewayError(f"gateway unreachable ({type(exc).__name__})") from None
    try:
        message = (data.get("choices") or [{}])[0].get("message") or {}
    except (AttributeError, IndexError, TypeError):
        raise GatewayError("gateway response malformed") from None
    content = str(message.get("content") or "").strip()
    if not content:
        raise GatewayError("gateway returned empty content")
    return content


def _parse_proofread_json(raw: str) -> dict[str, Any]:
    """proofread の JSON 出力を許容的にパースする（壊れていたら本文そのままに fallback）。"""
    text = raw.strip()
    text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    start, end = text.find("{"), text.rfind("}")
    if start >= 0 and end > start:
        try:
            parsed = json.loads(text[start:end + 1])
        except (ValueError, TypeError):
            parsed = None
        if isinstance(parsed, dict):
            fixed = str(parsed.get("fixed") or "").strip()
            changes = parsed.get("changes")
            if not isinstance(changes, list):
                changes = []
            changes = [str(item).strip() for item in changes if str(item).strip()][:50]
            if fixed:
                return {"fixed": fixed[:AI_INPUT_MAX], "changes": changes}
    return {"fixed": raw.strip()[:AI_INPUT_MAX], "changes": []}


def _log_ai(action: str, input_chars: int, elapsed_ms: int, status: str) -> None:
    """本文は出さない（件数・action・所要時間だけ）。"""
    print(f"[workspace-ai] action={action} input_chars={input_chars} elapsed_ms={elapsed_ms} status={status}")


def _page_text(conn: Any, page_id: str) -> str:
    """ページタイトル＋ブロック本文を連結する（AI の入力文に使う）。"""
    page = conn.execute("SELECT title FROM pages WHERE id = ?", (page_id,)).fetchone()
    if page is None:
        raise ApiError("Page not found.", 404)
    parts = [str(page["title"] or "").strip()]
    for row in conn.execute("SELECT text FROM blocks WHERE page_id = ? ORDER BY sort_order", (page_id,)):
        text = str(row["text"] or "").strip()
        if text:
            parts.append(text)
    return "\n".join(parts)


def handle_ai_run(handler: BaseHTTPRequestHandler) -> None:
    """POST /api/v2/ai/run — 提案を返すだけ（DB に書かない）。"""
    payload = read_json(handler)
    action = clean_text(payload.get("action") or "", 32)
    if action not in ACTIONS:
        raise ValueError("action は proofread/polish/shorter/longer/polite/casual/bullets/"
                         "translate_en/translate_ja/explain/summarize/action_items/continue/draft "
                         "のいずれかです。")
    instruction_raw = str(payload.get("instruction") or "")
    if len(instruction_raw) > AI_INSTRUCTION_MAX:
        raise ApiError(f"instruction は {AI_INSTRUCTION_MAX} 字以内で指定してください。", 400)
    instruction = instruction_raw.strip()
    if action == "draft" and not instruction:
        raise ApiError("draft には instruction（書いてもらう内容の指示）が必要です。", 400)

    page_id = clean_text(payload.get("page_id") or "", 64) or None
    text = str(payload.get("text") or "")
    if page_id:
        with db.connect() as conn:
            row = conn.execute("SELECT kind FROM pages WHERE id = ?", (page_id,)).fetchone()
            if row is None:
                raise ApiError("Page not found.", 404)
            if row["kind"] == "system":
                raise ApiError("system ページの本文は AI action の対象外です。", 403)
            text = _page_text(conn, page_id)
    if len(text) > AI_INPUT_MAX:
        raise ApiError(f"入力は {AI_INPUT_MAX} 字以内で指定してください。", 400)
    if action != "draft" and not text.strip():
        # draft は instruction だけで動く（text 不要）。他は text か page_id が必要。
        raise ApiError("対象の本文がありません。text か page_id を指定してください。", 400)

    spec = ACTIONS[action]
    user_text = instruction if action == "draft" else text
    started = time.monotonic()
    try:
        raw = call_gateway(str(spec["prompt"]), user_text, float(spec.get("temperature", 0.3)))
    except GatewayBusy as exc:
        _log_ai(action, len(text), int((time.monotonic() - started) * 1000), "busy")
        _busy_response(handler, exc.retry_after)
        return
    except GatewayError as exc:
        # 理由だけ記録する（本文・キーは出さない）
        _log_ai(action, len(text), int((time.monotonic() - started) * 1000), f"error:{exc}")
        if "401" in str(exc):
            raise ApiError("AI が利用できません（Gateway の認証設定を確認してください）。", 503) from None
        raise ApiError("AI 呼び出しに失敗しました。少し待って再試行してください。", 502) from None
    elapsed_ms = int((time.monotonic() - started) * 1000)
    _log_ai(action, len(text), elapsed_ms, "ok")
    if spec.get("json"):
        result = _parse_proofread_json(raw)
    else:
        result = {"text": raw[:AI_INPUT_MAX]}
    json_response(handler, 200, {"ok": True, "action": action, "result": result, "elapsed_ms": elapsed_ms})


def _busy_response(handler: BaseHTTPRequestHandler, retry_after: int | None) -> None:
    """429 を Retry-After ヘッダ付きで返す（「混雑中」と分かる応答）。"""
    payload: dict[str, Any] = {
        "ok": False,
        "error": "AI が混雑しています。少し待って再試行してください。",
        "retryable": True,
    }
    if retry_after is not None:
        payload["retry_after"] = retry_after
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    handler.send_response(429)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    if retry_after is not None:
        handler.send_header("Retry-After", str(retry_after))
    handler.end_headers()
    try:
        handler.wfile.write(body)
    except (BrokenPipeError, ConnectionResetError):
        return


# --- 質問・メモの AI 回答案（system_notes・ai_answer 欄） -----------------------

def system_context() -> str:
    """全体図の system ページ本文だけを文脈として集める（上限付き）。"""
    with db.connect() as conn:
        pages = conn.execute(
            "SELECT id, title FROM pages WHERE kind = 'system' ORDER BY sort_order, title"
        ).fetchall()
        parts: list[str] = []
        used = 0
        for page in pages:
            text_rows = conn.execute(
                "SELECT text FROM blocks WHERE page_id = ? ORDER BY sort_order", (page["id"],)
            ).fetchall()
            body = "\n".join(str(r["text"] or "") for r in text_rows if str(r["text"] or "").strip())
            chunk = f"## {page['title']}\n{body}".strip()
            if used + len(chunk) > NOTE_CONTEXT_MAX:
                chunk = chunk[: max(0, NOTE_CONTEXT_MAX - used)]
            if chunk:
                parts.append(chunk)
                used += len(chunk)
            if used >= NOTE_CONTEXT_MAX:
                break
    return "\n\n".join(parts).strip()


def _answer_prompt(context: str, question: str) -> tuple[str, str]:
    system_prompt = (
        "あなたはワークスペースのドキュメント担当の AI です。"
        "次の「文脈」 ONLY に基づいて質問に答えてください。文脈にないことは絶対に推測せず、"
        "「分かりません。管理者が確認します。」とだけ答えてください。"
        "文脈は全体図の system ページの本文です。" + _NO_PREAMBLE
    )
    user_text = f"【文脈】\n{context or '（文脈なし）'}\n\n【質問】\n{question}"
    return system_prompt, user_text


def generate_ai_answer(note_id: str) -> bool:
    """note の ai_answer を作って保存する（失敗しても例外を投げない・本文はログに出さない）。"""
    started = time.monotonic()
    try:
        with db.connect() as conn:
            row = conn.execute("SELECT body FROM system_notes WHERE id = ?", (note_id,)).fetchone()
        if row is None:
            _log_ai("note-answer", 0, 0, "missing-note")
            return False
        context = system_context()
        system_prompt, user_text = _answer_prompt(context, str(row["body"] or ""))
        raw = call_gateway(system_prompt, user_text)
        answer = raw[:NOTE_TEXT_MAX]
        ts = now_iso()
        with db.connect() as conn:
            conn.execute(
                "UPDATE system_notes SET ai_answer = ?, ai_answered_at = ? WHERE id = ?",
                (answer, ts, note_id),
            )
        _log_ai("note-answer", len(user_text), int((time.monotonic() - started) * 1000), "ok")
        return True
    except GatewayBusy:
        _log_ai("note-answer", 0, int((time.monotonic() - started) * 1000), "busy")
    except GatewayError as exc:
        _log_ai("note-answer", 0, int((time.monotonic() - started) * 1000), f"error:{exc}")
    except Exception as exc:  # noqa: BLE001 - 回答案の失敗は投稿を止めない
        _log_ai("note-answer", 0, int((time.monotonic() - started) * 1000), f"error:{type(exc).__name__}")
    return False


def ai_auto_enabled() -> bool:
    """notes 投稿時の自動回答案を有効にするか。

    WORKSPACE_AI_GATEWAY が明示指定されいているときだけ有効（既定は無効）。
    未設定の開発環境では自動生成しない＝意図せず Gateway を叩かない。
    """
    return ai_configured()


def spawn_ai_answer(note_id: str) -> None:
    """投稿の応答を止めない非同期の回答案生成（daemon スレッド・失敗はログだけ）。"""
    if not ai_auto_enabled():
        return
    thread = threading.Thread(target=generate_ai_answer, args=(note_id,), daemon=True)
    thread.start()


def handle_ai_answer_note(handler: BaseHTTPRequestHandler) -> None:
    """POST /api/v2/ai/answer-note — 指定 note の AI 回答案を同期生成して保存する。"""
    payload = read_json(handler)
    note_id = clean_text(payload.get("note_id") or "", 64)
    if not note_id:
        raise ValueError("note_id を指定してください。")
    with db.connect() as conn:
        row = conn.execute("SELECT id FROM system_notes WHERE id = ?", (note_id,)).fetchone()
    if row is None:
        raise ApiError("Note not found.", 404)
    generate_ai_answer(note_id)  # 失敗しても 200（ai_answer は null のまま）
    with db.connect() as conn:
        row = conn.execute("SELECT * FROM system_notes WHERE id = ?", (note_id,)).fetchone()
    from .systemmap import note_payload
    json_response(handler, 200, {"ok": True, "note": note_payload(row)})
