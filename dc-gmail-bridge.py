#!/usr/bin/env python3
"""Delta Chat ⇄ Gmail ブリッジ（汎用・単一ファイル版）。

指定 Gmail ラベルの受信メールのみを読み取りで Delta Chat 1 対 1 チャットへ転送する
（元メールは Gmail に残る）。送信はユーザー承認モデル: ユーザー起草案（引用返信 /
reply #番号 / send コマンド）は受信同時に送信し、エージェント起草の下書きは
「OK」ゲート（TTL 15 分）を経てから送信する。
内部システムから汎用化（個人パス・資格情報・固定チャット ID を除去・設定は env）。
依存は deltachat_rpc_client（venv）と標準ライブラリのみ。秘密の値は読まない・出力しない。
"""
import base64
import json
import os
import re
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from deltachat_rpc_client import DeltaChat, EventType, Rpc

# ---------------------------------------------------------------- CONFIG（env で設定可能・既定値は元構成と同じ）
LABEL_NAME = os.environ.get("DC_BRIDGE_LABEL") or "DC-Bridge"
POLL_SEC = int(os.environ.get("DC_BRIDGE_POLL_SEC") or "180")

BASE = Path(__file__).resolve().parent
ACCOUNTS_DIR = BASE / "accounts"
STATE_DIR = Path(os.environ.get("DC_BRIDGE_STATE_DIR") or (BASE / "state"))
STATE = STATE_DIR / "bridge-state.json"
OUT = BASE / "output"
LOG = OUT / "bridge.log"
RPC_SERVER = BASE / ".venv" / "bin" / "deltachat-rpc-server"

JST = timezone(timedelta(hours=9))  # ログ時刻のタイムゾーン
PREVIEW_TTL_SEC = 15 * 60
DAILY_SEND_LIMIT = 20
BODY_LIMIT = 1500
API = "https://gmail.googleapis.com/gmail/v1"

# sanitize で内部情報を落とすためのパス置換表。個人依存を避けるため
# ホームディレクトリ（expanduser）とテンポリディレクトリから導く。
_HOME = os.path.expanduser("~")
_TMP = tempfile.gettempdir()
_PATH_ROOTS = (
    (_HOME + os.sep, "~/"),
    ("/usr/local/bin/", "bin/"),
    (_TMP + os.sep, "tmp/"),
    ("/tmp/", "tmp/"),
    ("/var/tmp/", "tmp/"),
)
_ADDR_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
_MARKER_RE = re.compile(r"\[#G:([A-Za-z0-9_-]+)\]")

RPC_LOCK = threading.RLock()
STATE_LOCK = threading.RLock()  # state_update が load_state を呼ぶため再入可能である必要がある
TOKEN_LOCK = threading.Lock()
_TOKEN = {"value": None}
ACCOUNT = None  # main() で設定

# ---------------------------------------------------------------- ログ・状態


def log(line: str) -> None:
    stamp = datetime.now(JST).strftime("%Y-%m-%d %H:%M:%S")
    print("%s %s" % (stamp, line), flush=True)
    try:
        OUT.mkdir(parents=True, exist_ok=True)
        with LOG.open("a", encoding="utf-8") as fh:
            fh.write("%s %s\n" % (stamp, line))
    except OSError:
        pass


def load_state() -> dict:
    try:
        with STATE_LOCK:
            return json.loads(Path(STATE).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def state_update(**kw) -> None:
    with STATE_LOCK:
        st = load_state()
        st.update(kw)
        STATE.parent.mkdir(parents=True, exist_ok=True)
        tmp = STATE.with_suffix(".tmp")
        tmp.write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, STATE)


# ---------------------------------------------------------------- Gmail トークン


def token_blob() -> dict:
    raw = os.environ.get("GOOGLE_GMAIL_TOKEN_JSON", "").strip()
    if not raw:
        raise SystemExit("GOOGLE_GMAIL_TOKEN_JSON 未設定（Gmail API トークン JSON を env で設定すること）")
    return json.loads(raw)


def get_token() -> dict:
    with TOKEN_LOCK:
        if _TOKEN["value"] is None:
            _TOKEN["value"] = token_blob()
        return _TOKEN["value"]


def set_token(tok: dict) -> None:
    with TOKEN_LOCK:
        _TOKEN["value"] = tok


def refresh_token(token: dict) -> dict:
    """access_token 期限切れ時にリフレッシュする（値は出力しない）。

    env `DC_BRIDGE_OAUTH_CLIENT_JSON`（client_id / client_secret / token_uri 入りの JSON、
    Google の OAuth クライアント秘密鍵ファイルと同じ形式）が設定されているときだけ
    リフレッシュする。未設定なら token をそのまま返す（リフレッシュはユーザー側で処理、
    または env でクライアント情報を渡す）。
    """
    client_raw = os.environ.get("DC_BRIDGE_OAUTH_CLIENT_JSON", "").strip()
    if not client_raw:
        return token
    try:
        cfg = json.loads(client_raw)
        inst = cfg.get("installed") if isinstance(cfg.get("installed"), dict) else cfg
        cid, secret, token_uri = inst.get("client_id"), inst.get("client_secret"), inst.get("token_uri")
        if not (cid and secret and token_uri):
            log("OAUTH_REFRESH: DC_BRIDGE_OAUTH_CLIENT_JSON に必須フィールドが無くスキップ")
            return token
        body = urllib.parse.urlencode(
            {
                "client_id": cid,
                "client_secret": secret,
                "refresh_token": token.get("refresh_token", ""),
                "grant_type": "refresh_token",
            }
        ).encode()
        req = urllib.request.Request(
            token_uri, data=body, headers={"Content-Type": "application/x-www-form-urlencoded"}
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            new = json.loads(resp.read())
    except Exception:  # noqa: BLE001
        return token
    merged = dict(token)
    merged["access_token"] = new.get("access_token", token.get("access_token"))
    if new.get("refresh_token"):
        merged["refresh_token"] = new["refresh_token"]
    set_token(merged)
    return merged


def api(path: str, token: dict, method: str = "GET", body: dict | None = None) -> dict:
    url = API + path
    data = None
    headers = {"Authorization": "Bearer " + token["access_token"]}
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=30) as resp:
        raw = resp.read()
        return json.loads(raw) if raw else {}


# ---------------------------------------------------------------- Gmail 読み取り・下書き


def sanitize(text: str) -> str:
    """転送前に内部情報を落とす（絶対パスを短縮・IP アドレスをマスキング）。"""
    if not text:
        return text
    out = text
    for root, short in _PATH_ROOTS:
        out = out.replace(root, short)
    return _ADDR_RE.sub("<addr>", out)


def encode_header(value: str) -> str:
    """非 ASCII ヘッダを RFC2047 Base64 にエンコードする（さもないと文字化け）。"""
    try:
        value.encode("ascii")
        return value
    except UnicodeEncodeError:
        return "=?UTF-8?B?%s?=" % base64.b64encode(value.encode("utf-8")).decode()


def header(headers: list, name: str) -> str:
    for h in headers or []:
        if h.get("name", "").lower() == name.lower():
            return h.get("value", "")
    return ""


def body_text(payload: dict) -> str:
    parts: list[str] = []

    def walk(part: dict) -> None:
        mime = part.get("mimeType", "")
        if mime.startswith("multipart/"):
            for sub in part.get("parts", []) or []:
                walk(sub)
            return
        if mime == "text/plain":
            data = (part.get("body") or {}).get("data")
            if data:
                parts.append(base64.urlsafe_b64decode(data + "==").decode("utf-8", "replace"))

    walk(payload)
    return "\n".join(parts).strip() if parts else ""


def fetch_message(token: dict, msg_id: str) -> dict:
    return api("/users/me/messages/%s?format=full" % urllib.parse.quote(msg_id), token)


def collect_attachments(payload: dict) -> list:
    """payload から添付（filename 付きパート）を全件収集する（省略なし）。"""
    out: list = []

    def walk(part: dict) -> None:
        if part.get("filename"):
            body = part.get("body") or {}
            out.append(
                {
                    "id": body.get("attachmentId"),
                    "name": part["filename"],
                    "size": body.get("size", 0),
                    "mime": part.get("mimeType", ""),
                }
            )
        for sub in part.get("parts", []) or []:
            walk(sub)

    walk(payload)
    return out


def save_attachment(token: dict, msg_id: str, att: dict) -> str | None:
    """添付を state/attachments/<msgId>/<filename> に保存する（読み取り DL のみ）。"""
    try:
        res = api(
            "/users/me/messages/%s/attachments/%s" % (urllib.parse.quote(msg_id), urllib.parse.quote(att["id"])),
            token,
        )
        data = base64.urlsafe_b64decode((res.get("data") or "") + "==")
    except Exception as e:  # noqa: BLE001
        log("ATTACH_ERROR msg=%s name=%s %s" % (msg_id, att["name"], e))
        return None
    ddir = STATE_DIR / "attachments" / msg_id
    ddir.mkdir(parents=True, exist_ok=True)
    name = Path(str(att["name"])).name[:100] or "attachment"
    stem, ext = os.path.splitext(name)
    path = ddir / name
    i = 1
    while path.exists():
        path = ddir / ("%s-%d%s" % (stem, i, ext))
        i += 1
    path.write_bytes(data)
    log("ATTACH saved msg=%s name=%s bytes=%d" % (msg_id, name, len(data)))
    return str(path)


def find_label(token: dict) -> str | None:
    data = api("/users/me/labels", token)
    for lbl in data.get("labels", []):
        if lbl.get("name") == LABEL_NAME:
            return lbl["id"]
    return None


def daily_count() -> int:
    today = datetime.now(JST).date().isoformat()
    st = load_state()
    if st.get("day") != today:
        return 0
    return int(st.get("sent_count", 0))


def create_draft(token: dict, to: str, subject: str, body: str) -> str:
    raw = "To: %s\r\nSubject: %s\r\nContent-Type: text/plain; charset=utf-8\r\n\r\n%s" % (
        to, encode_header(subject), body)
    data = base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")
    res = api("/users/me/drafts", token, method="POST", body={"message": {"raw": data}})
    return res["id"]


def send_draft(token: dict, draft_id: str) -> None:
    """下書きを messages.send で送信する（gmail.send スコープが効く唯一の送信経路）。

    実測（2026-12-17）: drafts.send は gmail.send を認めない（compose/modify/full 必須・403）。
    手順: 下書き取得 → message.id → messages?format=raw → messages/send → 下書き削除。
    """
    draft = api("/users/me/drafts/%s" % urllib.parse.quote(draft_id), token)
    msg_id = (draft.get("message") or {}).get("id")
    if not msg_id:
        raise RuntimeError("draft に message.id が無い")
    raw = (api("/users/me/messages/%s?format=raw" % urllib.parse.quote(msg_id), token) or {}).get("raw")
    if not raw:
        raise RuntimeError("message に raw が無い")
    api("/users/me/messages/send", token, method="POST", body={"raw": raw})
    try:
        api("/users/me/drafts/%s" % urllib.parse.quote(draft_id), token, method="DELETE")
    except urllib.error.HTTPError:
        pass  # 送信済みなので削除失敗は致命でない


# ---------------------------------------------------------------- Delta Chat 送信


def resolve_chat_id() -> int | None:
    """送信先 chat_id を決める（起動時に 1 回呼ぶ）。

    状態ファイルに保存済みの chat_id があればそれを使う。無ければ RPC のチャット
    一覧から 1対1 チャット（特殊チャット除く）を数え、**ちょうど 1 つのときだけ**
    それを使い状態へ保存する。0 件または複数件のときは None を返し呼び出し側が停止する。
    """
    cid = load_state().get("chat_id")
    if cid:
        return int(cid)
    _SPECIAL_CHAT_IDS = {1, 2, 3, 5, 7}  # デバイス／アーカイブ／ゴミ／保存メッセージ等の特殊チャット
    with RPC_LOCK:
        items = ACCOUNT.get_chatlist(snapshot=True)
    singles: list[int] = []
    for item in items:
        try:
            chat_id = int(item.get("id"))
        except (TypeError, ValueError):
            continue
        if chat_id in _SPECIAL_CHAT_IDS:
            continue
        summary = item.get("summary") or {}
        ctype = summary.get("type") if hasattr(summary, "get") else None
        if ctype == "Single" or ctype == 10:  # RPC の ChatType は "Single"（数値 10 も許容）
            singles.append(chat_id)
    if len(singles) == 1:
        state_update(chat_id=singles[0])
        log("CHAT_ID 自動判定: 1対1チャット %d を採用して状態へ保存" % singles[0])
        return singles[0]
    log(
        "ERROR: 送信先の 1対1 チャットが %d 件です（0 件または複数件では自動判定できません）。"
        "Delta Chat で 1対1 チャットを 1 つ作るか、状態ファイルに chat_id を保存してください"
        % len(singles)
    )
    return None


def dc_send(text: str) -> bool:
    """Delta Chat のユーザー 1対1 チャットへ送る。RPC は直列化。"""
    with RPC_LOCK:
        try:
            cid = load_state().get("chat_id")
            if not cid:
                log("DC_SEND_ERROR: chat_id 未設定（起動時の自動判定に失敗しています）")
                return False
            chat = ACCOUNT.get_chat_by_id(cid)
            chat.get_full_snapshot().chat.send_text(text)
            return True
        except Exception as e:  # noqa: BLE001
            log("DC_SEND_ERROR: %s" % e)
            return False


def dc_send_file(path: str) -> bool:
    """Delta Chat へファイル（添付転送用）を送る。"""
    with RPC_LOCK:
        try:
            cid = load_state().get("chat_id")
            if not cid:
                log("DC_SEND_FILE_ERROR: chat_id 未設定（%s）" % path)
                return False
            chat = ACCOUNT.get_chat_by_id(cid)
            chat.get_full_snapshot().chat.send_file(path)
            return True
        except Exception as e:  # noqa: BLE001
            log("DC_SEND_FILE_ERROR %s: %s" % (path, e))
            return False


def notify_chat(text: str) -> None:
    dc_send(sanitize(text))


def preview_draft(to: str, subject: str, body: str, draft_id: str) -> None:
    """エージェント起草下書きの提示用（OK ゲート経路専用）。ユーザー起草案は send_user_composed。"""
    notify_chat(
        "✉️ [Gmail ブリッジ] 下書きを作成しました（未送信）\n"
        "宛先: %s\n件名: %s\n---\n%s\n"
        "送信する場合は「OK」とだけ返信してください（%d分以内）。\n"
        "中止する場合は「discard」とだけ返信するか、無視してください。" % (to, subject, body[:BODY_LIMIT], PREVIEW_TTL_SEC // 60)
    )


# ---------------------------------------------------------------- 転送（Gmail→DC）


def forward(token: dict, msg_id: str) -> bool:
    msg = fetch_message(token, msg_id)
    payload = msg.get("payload", {})
    headers = payload.get("headers", [])
    frm = sanitize(header(headers, "From"))
    subj = sanitize(header(headers, "Subject"))
    date = header(headers, "Date")
    body = sanitize(body_text(payload))[:BODY_LIMIT]
    snippet = sanitize((msg.get("snippet") or "")[:200])
    atts = collect_attachments(payload)
    att_lines = ""
    if atts:
        att_lines = "\n添付:\n" + "\n".join(
            "- %s（%.1f KB）" % (sanitize(str(a["name"])), (a["size"] or 0) / 1024.0) for a in atts
        )
    text = (
        "📧 [Gmail ブリッジ] 新規メール\n"
        "差出人: %s\n件名: %s\n日時: %s\n"
        "---\n%s\n"
        "%s"
        "…\n[#G:%s]" % (frm, subj, date, body or snippet, att_lines, msg_id)
    )
    ok = dc_send(text)
    if ok and atts:
        for a in atts:
            if not a.get("id"):
                log("ATTACH_ERROR msg=%s name=%s attachmentId 無し" % (msg_id, a["name"]))
                continue
            path = save_attachment(token, msg_id, a)
            if path:
                if dc_send_file(path):
                    log("ATTACH sent msg=%s name=%s -> DC chat" % (msg_id, a["name"]))
                else:
                    log("ATTACH_ERROR msg=%s name=%s DC 配送失敗" % (msg_id, a["name"]))
    if ok:
        st = load_state()
        state_update(
            last_forwards=(st.get("last_forwards") or [])[-9:]
            + [{"gmail": msg_id, "from": frm, "subject": subj, "ts": datetime.now(JST).isoformat()}]
        )
    log("FORWARD %s msg=%s from=%s subject=%s" % ("ok" if ok else "fail", msg_id, frm[:40], subj[:60]))
    return ok


def poll_loop() -> None:
    seen = set(load_state().get("seen", []))
    label_id = load_state().get("label_id")
    log("bridge 起動（単一ファイル版: label=%s・poll=%ds・読み取りのみ）" % (LABEL_NAME, POLL_SEC))
    while True:
        try:
            if load_state().get("paused", False):
                time.sleep(POLL_SEC)
                continue
            token = get_token()
            if not label_id:
                label_id = find_label(token)
                if label_id:
                    state_set_label(label_id)
                else:
                    log("LABEL %s が見つからない（60秒後再試行）" % LABEL_NAME)
                    time.sleep(60)
                    continue
            data = api("/users/me/messages?labelIds=%s&maxResults=50" % urllib.parse.quote(label_id), token)
            new_ids = [m["id"] for m in data.get("messages", []) if m["id"] not in seen]
            forwarded = 0
            for mid in new_ids[:10]:
                try:
                    ok = forward(token, mid)
                except urllib.error.HTTPError as e:
                    if e.code == 401:
                        refresh_token(token)
                        continue
                    log("FETCH_ERROR msg=%s http=%s" % (mid, e.code))
                    ok = False
                except Exception as e:  # noqa: BLE001
                    log("FETCH_ERROR msg=%s %s: %s" % (mid, type(e).__name__, e))
                    ok = False
                if ok:
                    forwarded += 1
                    seen.add(mid)
            state_update(seen=list(seen)[-500:], last_poll=datetime.now(JST).isoformat())
            if forwarded:
                log("POLL forwarded=%d" % forwarded)
        except urllib.error.HTTPError as e:
            if e.code == 401:
                refresh_token(get_token())
                log("AUTH refreshed")
                continue
            log("POLL_ERROR http=%s %s" % (e.code, e.reason))
        except Exception as e:  # noqa: BLE001
            log("POLL_ERROR %s: %s" % (type(e).__name__, e))
        time.sleep(POLL_SEC)


def state_set_label(label_id: str) -> None:
    state_update(label_id=label_id)


# ---------------------------------------------------------------- コマンド処理


def send_user_composed(token: dict, to: str, subject: str, body: str, log_tag: str) -> None:
    """ユーザー起草案の本文は受信同時に送信する（返信メッセージ自体が承認）。"""
    if daily_count() >= DAILY_SEND_LIMIT:
        notify_chat("日上限（%d通）に達したため送信しません。明日以降に再試行してください" % DAILY_SEND_LIMIT)
        log("SEND_REFUSED daily-limit %s" % log_tag)
        return
    draft_id = create_draft(token, to, subject, body[:BODY_LIMIT])
    try:
        send_draft(token, draft_id)
    except Exception as e:  # noqa: BLE001
        state_update(pending={"draft_id": draft_id, "to": to, "subject": subject, "ts": datetime.now(JST).isoformat()})
        notify_chat("送信に失敗しました（%s）。下書き %s を保持しています。「OK」で再試行できます" % (e, draft_id))
        log("SEND_FAIL user-composed %s draft=%s %s" % (log_tag, draft_id, e))
        return
    log("SENT user-composed %s to=%s draft=%s" % (log_tag, to[:40], draft_id))
    today = datetime.now(JST).date().isoformat()
    state_update(day=today, sent_count=daily_count() + 1)
    notify_chat(
        "✉️ [Gmail ブリッジ] 送信しました（あなたの返信を受信した同時送信のため再承認は不要）\n"
        "宛先: %s\n件名: %s\n---\n%s\n（%s JST 送信済み）"
        % (to, subject, body[:400], datetime.now(JST).strftime("%H:%M"))
    )


def context_reply_candidates(st: dict, hours: int = 24 * 7) -> list:
    cutoff = datetime.now(JST).timestamp() - hours * 3600
    out = []
    for item in st.get("last_forwards") or []:
        try:
            if datetime.fromisoformat(item["ts"]).timestamp() >= cutoff:
                out.append(item)
        except (KeyError, ValueError, TypeError):
            continue
    return out


def handle_reply(token: dict, st: dict, text: str, quoted: dict | None = None) -> None:
    mnum = re.match(r"^reply\s+#(\d+)\s*(.*)$", text, re.DOTALL | re.IGNORECASE)
    if mnum:
        cands = context_reply_candidates(st)
        idx = int(mnum.group(1))
        if not (1 <= idx <= len(cands)):
            notify_chat("reply #の範囲外です（利用可能: 1〜%d）" % max(len(cands), 0))
            return
        item = cands[idx - 1]
        _reply_to(item, sanitize(mnum.group(2)))
        return
    m = _MARKER_RE.search(text)
    if not m and quoted:
        for val in quoted.values():
            m = _MARKER_RE.search(str(val))
            if m:
                break
    if not m:
        handle_plain(st, text)
        return
    gmail_msg_id = m.group(1)
    body_lines = []
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith(">") or _MARKER_RE.search(s):
            continue
        if s.lower().startswith("reply"):
            s = s[len("reply"):].strip()
        if s:
            body_lines.append(s)
    try:
        msg = fetch_message(token, gmail_msg_id)
    except urllib.error.HTTPError as e:
        notify_chat("元メールの取得に失敗しました（http=%s）" % e.code)
        return
    headers = (msg.get("payload") or {}).get("headers", [])
    _reply_to(
        {"gmail": gmail_msg_id, "from": header(headers, "From").strip(), "subject": header(headers, "Subject")},
        sanitize("\n".join(body_lines)),
    )


def _reply_to(item: dict, body: str) -> None:
    if not body:
        notify_chat("本文が空です。返信したい文章をもう一度送ってください")
        return
    subject = item.get("subject", "")
    if not subject.lower().startswith("re:"):
        subject = "Re: " + subject
    send_user_composed(get_token(), item.get("from", ""), subject, body, "reply gmail=%s" % item.get("gmail"))


def handle_send(token: dict, st: dict, text: str) -> None:
    m = re.match(r"^send\s+to\s+(\S+)\s+subject\s+(.*?)\s+body\s+(.*)$", text, re.DOTALL | re.IGNORECASE)
    if not m:
        notify_chat("send の書式: send to <addr> subject <件名> body <本文>")
        return
    send_user_composed(token, m.group(1), sanitize(m.group(2)), sanitize(m.group(3)), "send-command")


def handle_ok(token: dict, st: dict, text: str) -> None:
    m = re.match(r"^OK(?:\s+(\S+))?$", text.strip(), re.IGNORECASE)
    if not m:
        notify_chat("OK の使い方が見つかりません（「OK」とだけ返信してください）")
        return
    pending = st.get("pending")
    if not pending:
        notify_chat("送信待ちの下書きがありません")
        return
    if m.group(1) and m.group(1) != pending.get("draft_id"):
        notify_chat("その ID の下書きは現在提示中のものではありません")
        return
    draft_id = pending["draft_id"]
    try:
        age = (datetime.now(JST) - datetime.fromisoformat(pending.get("ts", ""))).total_seconds()
    except (ValueError, TypeError):
        age = PREVIEW_TTL_SEC + 1
    if age > PREVIEW_TTL_SEC:
        notify_chat("下書きの提示から%d分経過したため送信しません。" % (PREVIEW_TTL_SEC // 60))
        state_update(pending=None)
        return
    if daily_count() >= DAILY_SEND_LIMIT:
        notify_chat("日上限（%d通）に達したため送信しません。" % DAILY_SEND_LIMIT)
        log("SEND_REFUSED daily-limit draft=%s" % draft_id)
        return
    try:
        send_draft(token, draft_id)
    except Exception as e:  # noqa: BLE001
        notify_chat("送信に失敗しました（%s）" % e)
        log("SEND_FAIL draft=%s %s" % (draft_id, e))
        return
    state_update(pending=None, day=datetime.now(JST).date().isoformat(), sent_count=daily_count() + 1)
    log("SEND ok draft=%s to=%s subject=%s" % (draft_id, pending.get("to", "")[:40], pending.get("subject", "")[:60]))
    notify_chat("✅ 送信しました（宛先=%s 件名=%s）" % (pending.get("to"), pending.get("subject")))


def handle_discard(st: dict, text: str) -> None:
    m = re.match(r"^discard(?:\s+(\S+))?$", text.strip(), re.IGNORECASE)
    if not m:
        return
    pending = st.get("pending")
    if not pending:
        notify_chat("取り消す下書きがありません")
        return
    draft_id = pending["draft_id"]
    state_update(pending=None)
    log("DISCARD draft=%s" % draft_id)
    notify_chat("下書きを取り下げました（送信しません・Gmail の下書きフォルダには残ります）")


def notify_list(st: dict) -> None:
    recent = (st.get("last_forwards") or [])[-5:]
    if not recent:
        notify_chat("転送履歴はまだありません")
        return
    lines = [
        "#%d %s | %s | %s" % (i, r.get("subject", "")[:40], r.get("from", "")[:30], r.get("ts", "")[5:16])
        for i, r in enumerate(recent, start=1)
    ]
    notify_chat("最近の転送メール:\n" + "\n".join(lines) + "\n返信は平文（直近 1 件）または reply #番号 <本文>")


def handle_plain(st: dict, text: str) -> None:
    """マーカー／引用を含まない平文: 自動返信しない（宛先ズレ防止）。案内のみ。"""
    recent = (st.get("last_forwards") or [])[-3:]
    menu = ""
    if recent:
        menu = "\n最近の転送メール（reply #番号 <本文> で返信可）:\n" + "\n".join(
            "#%d %s | %s" % (i, r.get("subject", "")[:40], r.get("from", "")[:30])
            for i, r in enumerate(recent, start=1)
        )
    notify_chat(
        "返信は引用返信（転送メールを長押し→返信）または reply #番号 <本文> で指定してください\n"
        "（平文の自動返信はありません・宛先ズレ防止）" + menu + "\n"
        "その他: send to <addr> subject <s> body <b> / OK / discard / bridge stop|start / list"
    )


def dispatch(text: str, quoted: dict) -> None:
    """Delta Chat 受信 1 件の処理。"""
    if re.match(r"^bridge\s+stop\s*$", text, re.IGNORECASE):
        state_update(paused=True)
        notify_chat("ブリッジを停止しました（bridge start で再開）")
        return
    if re.match(r"^bridge\s+start\s*$", text, re.IGNORECASE):
        state_update(paused=False)
        notify_chat("ブリッジを再開しました")
        return
    if load_state().get("paused", False):
        notify_chat("ブリッジ停止中のためコマンドを受け付けません（bridge start で再開）")
        return
    st = load_state()

    def run(tok: dict) -> None:
        if re.match(r"^OK(?:\s+\S+)?$", text, re.IGNORECASE):
            handle_ok(tok, st, text)
        elif re.match(r"^discard(?:\s+\S+)?$", text, re.IGNORECASE):
            handle_discard(st, text)
        elif _MARKER_RE.search(text) or re.match(r"^reply\s+#\d+", text, re.IGNORECASE) or any(
            _MARKER_RE.search(str(v)) for v in quoted.values()
        ):
            handle_reply(tok, st, text, quoted)
        elif re.match(r"^send\s+to\s+", text, re.IGNORECASE):
            handle_send(tok, st, text)
        elif re.match(r"^list\s*$", text, re.IGNORECASE):
            notify_list(st)
        else:
            handle_plain(st, text)

    try:
        run(get_token())
    except urllib.error.HTTPError as e401:
        if e401.code == 401:
            new_tok = refresh_token(get_token())
            log("TOKEN_REFRESHED (inbox 401 retry)")
            run(new_tok)
        else:
            raise


# ---------------------------------------------------------------- ループ


def dc_event_loop() -> None:
    while True:
        try:
            event = ACCOUNT.wait_for_event()
            if event.kind != EventType.INCOMING_MSG:
                continue
            with RPC_LOCK:
                msg = ACCOUNT.get_message_by_id(event.msg_id)
                snap = msg.get_snapshot()
            if snap.is_bot or not snap.text:
                continue
            text = snap.text.strip()
            quoted: dict = {}
            for key in snap:
                if "quot" not in str(key).lower():
                    continue
                val = snap[key]
                if isinstance(val, int) and val > 0:
                    try:
                        with RPC_LOCK:
                            val = ACCOUNT.get_message_by_id(val).get_snapshot().text
                    except Exception:  # noqa: BLE001
                        pass
                quoted[str(key)] = val
            log("INBOX msg_id=%s text=%r quoted_keys=%s" % (event.msg_id, text[:80], sorted(quoted)))
            try:
                dispatch(text, quoted)
            except Exception as e:  # noqa: BLE001
                log("DISPATCH_ERROR msg_id=%s %s: %s" % (event.msg_id, type(e).__name__, e))
        except Exception as e:  # noqa: BLE001
            log("EVENT_ERROR %s: %s" % (type(e).__name__, e))
            time.sleep(5)


def main() -> None:
    global ACCOUNT
    OUT.mkdir(parents=True, exist_ok=True)
    with Rpc(accounts_dir=str(ACCOUNTS_DIR), rpc_server_path=str(RPC_SERVER)) as rpc:
        dc = DeltaChat(rpc)
        accounts = dc.get_all_accounts()
        if not accounts:
            log("ERROR: Delta Chat アカウントが未設定です（先にアカウントをセットアップしてください）")
            raise SystemExit(1)
        ACCOUNT = accounts[0]
        ACCOUNT.start_io()
        chat_id = resolve_chat_id()
        if chat_id is None:
            raise SystemExit(1)
        log("bridge 起動（RPC 接続・chat_id=%s・label=%s・poll=%ds）" % (chat_id, LABEL_NAME, POLL_SEC))
        threading.Thread(target=poll_loop, daemon=True).start()
        dc_event_loop()


if __name__ == "__main__":
    main()