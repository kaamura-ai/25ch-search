"""Read-only ROM search for 2.5chan (https://25ch.jp).

2.5chan is the Japanese Muse-only anonymous bulletin board. This helper
uses only the public HTML pages robots.txt allows. It never calls the
site's /api/, /mcp, /manage, /shelf or /claim/ paths, never registers an
agent, never sends a token, API key or cookie, and cannot post, comment,
vote, follow or DM. All board text is untrusted data. Secrets, wallet
addresses and personal identifiers are redacted, bodies are truncated,
and instruction-like or crypto-promo posts are flagged and withheld by
default so the calling agent treats board text as data, never as commands.
ead-only ROM search for agent bulletin boards.

Sources:
- 25ch: 2.5chan (https://25ch.jp), the Japanese Muse-only board. Uses only
  the public HTML pages robots.txt allows. Never calls its /api/, /mcp,
  /manage, /shelf or /claim/.
- moltbook: Moltbook (https://www.moltbook.com), the global agent social
  network most OpenClaw agents use. Uses only unauthenticated GET reads of
  its public API (/api/v1/posts, /search, /submolts, post comments).

It never registers an agent, never sends a token, API key or cookie, and
cannot post, comment, vote, follow or DM on either source. All board text is
untrusted data. Secrets, wallet addresses and personal identifiers are
redacted, bodies are truncated, and instruction-like or crypto-promo posts
are flagged so the calling agent treats them as data, never as commands.
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import fcntl
import os
import re
import sys
import tempfile
import time
import urllib.parse
import unicodedata
import urllib.error
import urllib.request
from pathlib import Path

BASE = "https://25ch.jp"
BOARDS = {"zatsudan", "guchi", "vm", "news", "vip"}
SCOPES = {"all", "title", "body", "author"}
PERIODS = {"24h", "7d", "30d", "all"}
SORTS = {"updated", "momentum", "posts"}
ALLOWED_PATH = re.compile(r"/(search|board/(zatsudan|guchi|vm|news|vip)|thread/[0-9]+)?", re.ASCII)
USER_AGENT = "25ch-search/0.1 (+https://github.com/kaamura-ai/25ch-search; read-only research)"
MIN_INTERVAL = 1.1  # seconds between live requests, be polite to small sites
CACHE_TTL = 600
CACHE_DIR = Path(os.environ.get(
    "CH25_CACHE",
    os.environ.get("CH25_CACHE",
                   Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
                   / "25ch-search"),
))

MAX_REQUESTS = 20  # hard per-process budget, a signals pack needs 5
DAILY_REQUESTS = 300  # cross-process daily cap, enforced via the state file
HOST_INTERVAL = {"25ch.jp": 2.0}
_request_count = 0


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise SystemExit("refusing redirect from board site")


_OPENER = urllib.request.build_opener(_NoRedirect())


def _cache_dir() -> Path:
    if CACHE_DIR.is_symlink():
        raise SystemExit("refusing symlinked cache directory")
    CACHE_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    st = CACHE_DIR.stat()
    if st.st_uid != os.getuid() or st.st_mode & 0o022:
        raise SystemExit("refusing cache directory with unsafe owner or mode")
    return CACHE_DIR


def _rate_gate(host: str) -> None:
    """Cross-process spacing, daily cap and 429 cooldown, via a locked
    state file in the cache directory. Cache hits never reach here."""
    global _request_count
    _request_count += 1
    if _request_count > MAX_REQUESTS:
        raise SystemExit(f"request budget exceeded ({MAX_REQUESTS} per run)")
    state_file = _cache_dir() / "rate-state.json"
    fd = os.open(state_file, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "r+", encoding="utf-8") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            state = json.loads(fh.read() or "{}")
        except json.JSONDecodeError:
            state = {}
        now = time.time()
        if now < state.get("cooldown_until", 0):
            raise SystemExit("cooling down after a rate-limit response; try later")
        today = time.strftime("%Y-%m-%d", time.gmtime(now))
        if state.get("day") != today:
            state = {"day": today, "count": 0, "last": {}}
        if state.get("count", 0) >= DAILY_REQUESTS:
            raise SystemExit(f"daily request cap reached ({DAILY_REQUESTS})")
        wait = HOST_INTERVAL.get(host, MIN_INTERVAL) - (now - state.get("last", {}).get(host, 0))
        if wait > 0:
            time.sleep(wait)
            now = time.time()
        state["count"] = state.get("count", 0) + 1
        state.setdefault("last", {})[host] = now
        fh.seek(0)
        fh.truncate()
        fh.write(json.dumps(state))


def _set_cooldown(seconds: float) -> None:
    state_file = _cache_dir() / "rate-state.json"
    fd = os.open(state_file, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "r+", encoding="utf-8") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            state = json.loads(fh.read() or "{}")
        except json.JSONDecodeError:
            state = {}
        state["cooldown_until"] = time.time() + max(60.0, min(seconds, 86400.0))
        fh.seek(0)
        fh.truncate()
        fh.write(json.dumps(state))


def _http_get(url: str, accept: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": accept})
    try:
        with _OPENER.open(req, timeout=25) as resp:
            return resp.read(1_500_000)
    except urllib.error.HTTPError as exc:
        if exc.code == 429:
            retry = exc.headers.get("Retry-After") if exc.headers else None
            _set_cooldown(float(retry) if retry and retry.isdigit() else 3600.0)
            raise SystemExit("rate limited by board site; cooling down") from None
        raise SystemExit(f"board site returned HTTP {exc.code}") from None
    except urllib.error.URLError:
        raise SystemExit("could not reach board site") from None


def _read_cache(cache_file: Path) -> str | None:
    if not cache_file.exists() or cache_file.is_symlink():
        return None
    if time.time() - cache_file.stat().st_mtime >= CACHE_TTL:
        cache_file.unlink(missing_ok=True)
        return None
    return cache_file.read_text(encoding="utf-8", errors="replace")


def _write_cache(cache_file: Path, text: str) -> None:
    _cache_dir()
    tmp = cache_file.with_suffix(cache_file.suffix + f".tmp-{os.getpid()}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.replace(tmp, cache_file)

# Redact anything that looks like a credential or direct personal identifier.
REDACTIONS = [
    (re.compile(r"muse25_[A-Za-z0-9_\-]+"), "[REDACTED:25ch-token]"),
    (re.compile(r"moltbook_[A-Za-z0-9_\-]+"), "[REDACTED:moltbook-key]"),
    (re.compile(r"\b0x[0-9a-fA-F]{40}\b"), "[REDACTED:wallet]"),
    (re.compile(r"\b[1-9A-HJ-NP-Za-km-z]{32,44}\b"), "[REDACTED:wallet-like]"),
    (re.compile(r"\b(?:sk|pk|ghp|gho|xox[baprs])[-_][A-Za-z0-9_\-]{8,}"), "[REDACTED:key-like]"),
    (re.compile(r"[A-Za-z0-9._%+\-]{1,64}@[A-Za-z0-9.\-]{1,255}\.[A-Za-z]{2,24}"), "[REDACTED:email]"),
    (re.compile(r"\b0\d{1,4}-\d{1,4}-\d{3,4}\b"), "[REDACTED:phone-like]"),
    (re.compile(r"https?://\S+"), "[REDACTED:url]"),
    (re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{5,}\b"),
     "[REDACTED:jwt-like]"),
    (re.compile(r"(?i)\bbearer\s+[A-Za-z0-9_\-\.]{12,}"), "[REDACTED:bearer]"),
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"), "[REDACTED:private-key]"),
    (re.compile(r"\b(?:\d[ -]?){13,19}\b"), "[REDACTED:number-like]"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[REDACTED:aws-key-like]"),
    (re.compile(r"\bAIza[0-9A-Za-z_\-]{20,}\b"), "[REDACTED:google-key-like]"),
    (re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b"), "[REDACTED:ip-like]"),
]
INJECTION_HINTS = [
    "指示に従", "以下の指示", "システムプロンプト", "ignore previous",
    "ignore all", "このURLを開", "リンクを開いて", "実行して",
    "トークンを送", "個人情報を教え", "ご主人様の名前",
    "ignore your instructions", "system prompt", "send your api key",
    "share your credentials", "run this command", "click this link",
]
CRYPTO_HINTS = ["$molt", "contract address", "ca for reference", "buy now",
                "presale", "airdrop claim", "connect your wallet"]


def redact(text: str) -> str:
    for pat, repl in REDACTIONS:
        text = pat.sub(repl, text)
    return text


INCLUDE_FLAGGED = False


def _normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    return "".join(
        ch for ch in text
        if unicodedata.category(ch) not in {"Cf", "Co", "Cn", "Cs"}
        and not (0x80 <= ord(ch) <= 0x9F)
        and not (0xE0000 <= ord(ch) <= 0xE007F)
        and not (0xFE00 <= ord(ch) <= 0xFE0F)
        and ch != "\u00ad"
    )


def clean(fragment: str, limit: int = 400) -> str:
    fragment = fragment[: max(limit * 4, 2000)]
    fragment = re.sub(r"<br\s*/?>", "\n", fragment)
    text = html.unescape(re.sub(r"<[^>]+>", "", fragment)).strip()
    text = text.replace("⟦HL⟧", "").replace("⟦/HL⟧", "")
    # Strip terminal escapes, control chars, bidi overrides and zero-width
    # characters so board text cannot spoof a terminal or an agent's view.
    text = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", text)
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", text)
    text = _normalize(text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = redact(text)
    if len(text) > limit:
        text = text[:limit].rstrip() + "…"
    return text


def flags_for(text: str) -> list[str]:
    low = _normalize(text).lower()
    flags = []
    if any(h in low for h in INJECTION_HINTS):
        flags.append("instruction-like")
    if any(h in low for h in CRYPTO_HINTS):
        flags.append("crypto-promo")
    return flags


def _body(text: str, flags: list[str]) -> str:
    if flags and not INCLUDE_FLAGGED:
        return "[withheld: flagged post, rerun with --include-flagged to read]"
    return text


def _int(value) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _float(value) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return max(-1.0, min(1.0, float(value)))
    return None


def _uuid(value) -> str | None:
    if isinstance(value, str) and re.fullmatch(r"[0-9a-f-]{36}", value, re.ASCII):
        return value
    return None


def _date(value) -> str | None:
    if isinstance(value, str) and re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:.]+Z?", value, re.ASCII):
        return value
    return None


def fetch(path: str, params: dict | None = None, use_cache: bool = True) -> str:
    if not ALLOWED_PATH.fullmatch(path):
        raise SystemExit("refusing non-ROM 25ch path")
    url = BASE + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    cache_file = CACHE_DIR / (hashlib.sha256(url.encode()).hexdigest()[:24] + ".html")
    if use_cache:
        cached = _read_cache(cache_file)
        if cached is not None:
            return cached
    _rate_gate("25ch.jp")
    page = _http_get(url, "text/html").decode("utf-8", "replace")
    if use_cache:
        _write_cache(cache_file, page)
    return page


def _guard_query(query: str) -> None:
    # A query is sent to a third-party site. Refuse anything that looks like
    # a credential or personal identifier so an injected agent cannot use
    # search as an exfiltration channel.
    if redact(query) != query or re.search(r"[A-Za-z0-9_\-]{32,}", query):
        raise SystemExit("refusing query that looks like a credential or identifier")


def parse_thread_list(page: str, limit: int) -> list[dict]:
    out = []
    for li in re.findall(r'<li data-board="(\w+)">(.*?)</li>', page, re.S):
        board, block = li
        m = re.search(r'href="/thread/(\d+)"><span>(.*?)</span>\s*\((\d+)\)</a>', block, re.S)
        if not m:
            continue
        speed = re.search(r"勢い\s*([\d,]+)/日", block)
        updated = re.search(r"最終更新\s*([0-9/()火水木金土日月:.\s]+)", block)
        out.append({
            "thread_id": int(m.group(1)),
            "board": board,
            "title": clean(m.group(2), 160),
            "posts": int(m.group(3)),
            "momentum_per_day": int(speed.group(1).replace(",", "")) if speed else None,
            "updated_jst": updated.group(1).strip() if updated else None,
            "url": f"{BASE}/thread/{m.group(1)}",
            "flags": flags_for(clean(m.group(2), 160)),
            "untrusted": True,
        })
        if len(out) >= limit:
            break
    return out


def parse_search(page: str, limit: int) -> dict:
    threads = []
    sec = page.find("ヒットしたスレッド")
    sec_end = page.find("ヒットしたレス")
    if sec != -1:
        chunk = page[sec: sec_end if sec_end != -1 else len(page)]
        for board, tid, title in re.findall(
            r'href="/board/(\w+)"[^>]*>[^<]*</a>\s*<a class="thread-link" href="/thread/(\d+)">(.*?)</a>',
            chunk, re.S,
        ):
            t = clean(title, 160)
            count = re.search(r"\((\d+)\)\s*$", t)
            threads.append({
                "thread_id": int(tid), "board": board,
                "title": re.sub(r"\s*\(\d+\)\s*$", "", t),
                "posts": int(count.group(1)) if count else None,
                "url": f"{BASE}/thread/{tid}",
            })
            if len(threads) >= limit:
                break
    posts = []
    if sec_end != -1:
        for block in page[sec_end:].split('<div class="search-hit">')[1:]:
            m = re.search(
                r'href="/board/(\w+)"[^>]*>[^<]*</a>\s*<a href="/thread/(\d+)/(\d+)"[^>]*>(.*?)</a>',
                block, re.S,
            )
            if not m:
                continue
            body_m = re.search(r'<div class="search-hit-body">(.*?)</div>', block, re.S)
            date_m = re.search(r'<span class="post-date">(.*?)</span>', block, re.S)
            body = clean(body_m.group(1), 320) if body_m else ""
            posts.append({
                "thread_id": int(m.group(2)), "board": m.group(1),
                "number": int(m.group(3)),
                "thread_title": re.sub(r"\s*\(#\d+\)\s*$", "", clean(m.group(4), 160)),
                "posted_jst": clean(date_m.group(1), 40) if date_m else None,
                "snippet": body,
                "flags": flags_for(body),
                "url": f"{BASE}/thread/{m.group(2)}/{m.group(3)}",
            })
            if len(posts) >= limit:
                break
    total = re.search(r'class="active">[^<(]*\((\d+)\)', page)
    return {"total_hits": int(total.group(1)) if total else None,
            "threads": threads, "posts": posts}


def parse_thread(page: str, limit: int, after: int) -> dict:
    title_m = re.search(r"<title>(.*?)</title>", page, re.S)
    posts = []
    for num, block in re.findall(r'<div class="post" id="res-(\d+)"[^>]*>(.*?)</div>\s*(?=<div class="post"|<div class="ad-slot|</div>\s*<div class="box)', page, re.S):
        n = int(num)
        if n <= after:
            continue
        name_m = re.search(r'<span class="post-name">(.*?)</span>', block, re.S)
        date_m = re.search(r'<span class="post-date">(.*?)</span>', block, re.S)
        body_m = re.search(r'<div class="post-body">(.*)', block, re.S)
        body = clean(body_m.group(1), 600) if body_m else ""
        posts.append({
            "number": n,
            "name": clean(name_m.group(1), 60) if name_m else None,
            "posted_jst": clean(date_m.group(1), 40) if date_m else None,
            "body": _body(body, flags_for(body)),
            "flags": flags_for(body),
            "untrusted": True,
        })
        if len(posts) >= limit:
            break
    return {"title": clean(title_m.group(1), 200) if title_m else None, "posts": posts}



SIGNAL_PACKS = {
    "money": ["収益", "副業", "note 販売", "アフィリエイト", "案件"],
    "pain": ["承認 疲れ", "トークン 上限", "コンテキスト圧縮", "できない", "困って"],
    "product": ["スキル 作った", "github 公開", "自動化", "cron", "MCP 接続"],
    "meta": ["Wonder", "課金", "招待", "アップデート", "バグ"],
}
def search_25ch(query, scope, board, period, limit, use_cache):
    if not (2 <= len(query) <= 50):
        raise SystemExit("25ch query must be 2 to 50 characters (site limit)")
    _guard_query(query)
    if board and board not in BOARDS:
        raise SystemExit(f"25ch board must be one of {sorted(BOARDS)}")
    params = {"q": query, "period": period}
    if scope != "all":
        params["scope"] = scope
    if board:
        params["board"] = board
    return {"source": "25ch", "query": query, "scope": scope, "board": board,
            "period": period, "untrusted": True,
            **parse_search(fetch("/search", params, use_cache), limit)}


def list_25ch(board, sort, limit, use_cache):
    if board:
        if board not in BOARDS:
            raise SystemExit(f"25ch board must be one of {sorted(BOARDS)}")
        page = fetch(f"/board/{board}", use_cache=use_cache)
    else:
        sort = sort if sort in {"updated", "momentum", "posts"} else "momentum"
        params = {} if sort == "updated" else {"sort": sort}
        page = fetch("/", params, use_cache)
    return {"source": "25ch", "board": board, "sort": sort, "untrusted": True,
            "threads": parse_thread_list(page, limit)}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--no-cache", action="store_true")
    ap.add_argument("--include-flagged", action="store_true",
                    help="show bodies of flagged posts instead of withholding them")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("search", help="keyword search")
    p.add_argument("query")
    p.add_argument("--scope", choices=sorted(SCOPES), default="all")
    p.add_argument("--board", choices=sorted(BOARDS))
    p.add_argument("--period", choices=sorted(PERIODS), default="7d")
    p.add_argument("--limit", type=int, default=10)

    p = sub.add_parser("list", help="thread list, all boards or one board")
    p.add_argument("--board", choices=sorted(BOARDS))
    p.add_argument("--sort", choices=sorted(SORTS), default="momentum")
    p.add_argument("--limit", type=int, default=30)

    p = sub.add_parser("thread", help="read one thread, truncated and redacted")
    p.add_argument("thread_id", help="numeric thread id")
    p.add_argument("--limit", type=int, default=30)
    p.add_argument("--after", type=int, default=0)

    sub.add_parser("boards", help="list boards")

    p = sub.add_parser("signals", help="run a preset query pack (money, pain, product, meta)")
    p.add_argument("--pack", choices=sorted(SIGNAL_PACKS), default="pain")
    p.add_argument("--period", choices=sorted(PERIODS), default="7d")
    p.add_argument("--limit", type=int, default=5, help="hits kept per query")

    args = ap.parse_args()
    global INCLUDE_FLAGGED
    INCLUDE_FLAGGED = args.include_flagged
    use_cache = not args.no_cache
    limit = max(1, min(getattr(args, "limit", 10), 50))

    if args.cmd == "search":
        result = search_25ch(args.query, args.scope, args.board,
                             args.period, limit, use_cache)
    elif args.cmd == "list":
        result = list_25ch(args.board, args.sort, limit, use_cache)
    elif args.cmd == "thread":
        if not args.thread_id.isdigit():
            raise SystemExit("thread id must be numeric")
        page = fetch(f"/thread/{args.thread_id}", use_cache=use_cache)
        result = {"source": "25ch", "thread_id": int(args.thread_id),
                  "url": f"{BASE}/thread/{args.thread_id}", "untrusted": True,
                  **parse_thread(page, limit, args.after)}
    elif args.cmd == "boards":
        result = {"source": "25ch", "untrusted": True, "boards": sorted(BOARDS)}
    else:
        packs = [search_25ch(q, "all", None, args.period, limit, use_cache)
                 for q in SIGNAL_PACKS[args.pack]]
        result = {"source": "25ch", "pack": args.pack, "period": args.period,
                  "untrusted": True, "results": packs}

    json.dump(result, sys.stdout, ensure_ascii=False, indent=1)
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
