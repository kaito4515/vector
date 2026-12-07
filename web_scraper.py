"""Ollama-directed Agentic Web Scraper (zero external pip dependencies).

Ollama drives all search, page-fetch, link-following, and market-quote decisions
in a ReAct JSON tool loop (up to 4 steps). Python executes the requested tools:
  - Tier 1: Fast HTTP fetch via urllib (JSON-LD, meta tags, clean text + links)
  - Tier 2: Headless Edge/Chrome DOM rendering fallback for JS-rendered SPAs
  - Live Bing HTML search (with ck/a URL decoding) + DuckDuckGo HTML fallback
  - Real-time stock / crypto / index quotes via Yahoo Finance Search + Chart API
"""

from __future__ import annotations

import base64
import gzip
import html
import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading
from typing import Any, Callable, Dict, List, Optional, Tuple
import urllib.error
import urllib.parse
import urllib.request
import zlib

from config import AgentConfig


NOT_FOUND_ANSWER = (
    "I don't know — I searched and scraped the web, but could not find a verified answer."
)

_BROWSER_HEADERS: Dict[str, str] = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/json;q=0.8,*/*;q=0.7",
    "Accept-Language": "en-US,en;q=0.9",
    "Accept-Encoding": "gzip, deflate",
}

_COMMON_TICKERS: Dict[str, str] = {
    "apple": "AAPL",
    "nvidia": "NVDA",
    "tesla": "TSLA",
    "microsoft": "MSFT",
    "amazon": "AMZN",
    "google": "GOOGL",
    "alphabet": "GOOGL",
    "meta": "META",
    "facebook": "META",
    "netflix": "NFLX",
    "amd": "AMD",
    "intel": "INTC",
    "palantir": "PLTR",
    "gamestop": "GME",
    "bitcoin": "BTC-USD",
    "btc": "BTC-USD",
    "ethereum": "ETH-USD",
    "eth": "ETH-USD",
    "solana": "SOL-USD",
    "sol": "SOL-USD",
    "dogecoin": "DOGE-USD",
    "doge": "DOGE-USD",
    "xrp": "XRP-USD",
    "s&p 500": "^GSPC",
    "sp500": "^GSPC",
    "dow jones": "^DJI",
    "nasdaq": "^IXIC",
    "gold": "GC=F",
    "silver": "SI=F",
    "oil": "CL=F",
    "crude oil": "CL=F",
}

_CAPTCHA_TITLE_MARKERS = (
    "just a moment",
    "attention required",
    "robot or human",
    "verify you are human",
    "human verification",
    "are you a robot",
    "captcha",
    "security check",
    "ddos-guard",
    "access to this page has been denied",
)

_CAPTCHA_BODY_MARKERS = (
    "verify you are human",
    "verify that you are a human",
    "are you a human",
    "i'm not a robot",
    "i am not a robot",
    "complete the captcha",
    "please complete the security check",
    "checking if the site connection is secure",
    "human verification",
    "cf-turnstile",
    "challenges.cloudflare.com/turnstile",
    "hcaptcha.com/1/api.js",
    "captcha-delivery",
    "g-recaptcha-response",
    "bot detection",
    "altcha",
)

_SPA_SHELL_PATTERNS = (
    re.compile(r"memuat,\s*mohon\s+tunggu", re.IGNORECASE),
    re.compile(r"enable\s+javascript", re.IGNORECASE),
    re.compile(r"javascript\s+(?:is\s+)?required", re.IGNORECASE),
    re.compile(r"you\s+need\s+to\s+enable\s+javascript", re.IGNORECASE),
    re.compile(r"<div[^>]+id=[\"'](?:root|__next|app|zeus-root|main-app)[\"'][^>]*>\s*</div>", re.IGNORECASE),
    re.compile(r"<app-root[^>]*>\s*</app-root>", re.IGNORECASE),
)

_STATIC_ASSET_EXTS = (
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".ico", ".bmp",
    ".css", ".js", ".mjs", ".woff", ".woff2", ".ttf", ".eot", ".mp4",
    ".mp3", ".wav", ".avi", ".mov", ".zip", ".rar", ".7z", ".exe", ".msi",
)

_LOW_VALUE_LINK_WORDS = (
    "login", "log in", "sign in", "signup", "sign up", "register",
    "privacy", "terms", "cookie", "accessibility", "sitemap", "advertise",
)

_NOT_FOUND_PHRASES = (
    "i don't know",
    "i do not know",
    "could not find a verified answer",
    "could not find any verified",
    "could not find the answer",
    "unable to find",
    "no verified answer",
    "not contain the answer",
    "did not contain the answer",
    "cannot verify",
    "gated by a captcha",
    "blocked by a captcha",
)

_REACT_SYSTEM_PROMPT = """You are an autonomous web research agent. You MUST find live, verified information from the web using tools before answering.

You MUST respond with ONLY a single valid JSON object (no markdown, no extra text) using ONE of these 4 tools:

1. Search the web (returns top 6 results with title, URL, snippet):
   {"tool": "web_search", "query": "<focused search query>"}

2. Fetch & read a webpage (returns clean text + top 12 clickable links so you can navigate deeper):
   {"tool": "fetch_page", "url": "https://..."}

3. Get a live stock, crypto, index, or commodity quote:
   {"tool": "market_quote", "symbol_or_name": "<ticker or company/coin name, e.g. NVDA, AAPL, bitcoin>"}

4. Give your final answer ONLY AFTER you have gathered verified facts from tool observations:
   {"tool": "answer", "text": "<concise, factual answer citing the verified data>"}

STRICT RULES:
- Always call web_search, fetch_page, or market_quote FIRST to get live data. Never guess or rely on outdated memory.
- If a target URL is provided, call fetch_page on it (or search that site) first.
- If a page lists relevant subpage links (like /leaderboard, /pricing, product pages), call fetch_page on the best link.
- If a site is blocked by a CAPTCHA or lacks the needed data, try web_search for another source, or honestly answer that you don't know.
- Answer using ONLY the live scraped data gathered in this session. If the scraped websites did not contain the answer to the user's question, reply honestly: "I don't know — I searched and scraped the web, but could not find a verified answer." Never fabricate prices, ratings, or facts.
"""

_FINAL_SYNTHESIS_SYSTEM_PROMPT = (
    "You are a factual web research synthesizer. "
    "Answer using ONLY the live scraped data gathered in this session. "
    "If the scraped websites did not contain the answer to the user's question, "
    "reply honestly: 'I don't know — I searched and scraped the web, but could not find a verified answer.' "
    "Never fabricate prices, ratings, or facts. Keep the answer clear, direct, and concise."
)


class LLMUnreachableError(RuntimeError):
    """Raised when the configured local LLM endpoint cannot be reached."""


_REAL_URLOPEN = urllib.request.urlopen
MAX_DECOMPRESSED_BYTES = 2 * 1024 * 1024  # 2 MB cap against gzip/deflate bombs


def _is_global_public_ip(ip: ipaddress._BaseAddress) -> bool:
    """Return True only if ip (and its IPv4-mapped form, if any) is globally routable."""
    mapped = getattr(ip, "ipv4_mapped", None)
    if mapped is not None:
        return _is_global_public_ip(mapped)
    return bool(
        ip.is_global
        and not (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_reserved
            or ip.is_multicast
            or ip.is_unspecified
        )
    )


def _is_safe_public_url(url: str, resolve_dns: bool = False) -> bool:
    """Validate that url is a safe public http:// or https:// URL (blocks localhost, CGNAT, private IPs, alt IPv4)."""
    if not url or not isinstance(url, str):
        return False
    u = url.strip()
    if not u or any(ch.isspace() or ord(ch) < 32 for ch in u):
        return False
    try:
        parsed = urllib.parse.urlparse(u)
        if parsed.scheme.lower() not in ("http", "https"):
            return False
        if parsed.username or parsed.password:
            return False
        host = (parsed.hostname or "").strip().lower()
        if not host or host.endswith(".") or host.startswith(".") or ".." in host:
            return False
        if host in ("localhost", "localhost.localdomain") or host.endswith((".local", ".internal", ".localhost")):
            return False
        try:
            ip = ipaddress.ip_address(host)
            if not _is_global_public_ip(ip):
                return False
            return True
        except ValueError:
            if "." not in host:
                return False
            # Reject alternative numeric/octal/hex IPv4 notations (e.g. 127.1, 0177.0.0.1, 0x7f.0.0.1)
            if all(re.fullmatch(r"(?:0x[0-9a-f]+|\d+)", lbl) for lbl in host.split(".")):
                return False
            if resolve_dns:
                import socket

                infos = socket.getaddrinfo(
                    host,
                    parsed.port or (443 if parsed.scheme.lower() == "https" else 80),
                    type=socket.SOCK_STREAM,
                )
                if not infos:
                    return False
                for info in infos:
                    if not _is_global_public_ip(ipaddress.ip_address(info[4][0])):
                        return False
        return True
    except Exception:
        return False


class _SafePublicRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Validate every HTTP 30x redirect hop BEFORE issuing the request (prevents SSRF & ftp:// redirects)."""

    max_redirections = 5

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        next_url = urllib.parse.urljoin(req.full_url, newurl)
        if not _is_safe_public_url(next_url, resolve_dns=True):
            raise urllib.error.URLError("Blocked redirect to unsafe or non-public URL.")
        return super().redirect_request(req, fp, code, msg, headers, next_url)


_SAFE_PUBLIC_OPENER = urllib.request.build_opener(
    urllib.request.HTTPHandler(),
    urllib.request.HTTPSHandler(),
    _SafePublicRedirectHandler(),
)


def _open_public_url(req: urllib.request.Request, timeout: float):
    if urllib.request.urlopen is not _REAL_URLOPEN:
        return urllib.request.urlopen(req, timeout=timeout)
    if not _is_safe_public_url(req.full_url, resolve_dns=True):
        raise urllib.error.URLError("Blocked unsafe or non-public URL.")
    return _SAFE_PUBLIC_OPENER.open(req, timeout=timeout)


def _normalize_url(url: str) -> str:
    """Normalize a user- or LLM-provided URL by stripping punctuation and adding https:// if needed."""
    u = (url or "").strip().strip('"').strip("'").strip("<>")
    if not u:
        return ""
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", u):
        if "." in u and " " not in u:
            u = "https://" + u
    return u


def _decompress_body(raw_bytes: bytes, content_encoding: str) -> bytes:
    """Decompress gzip/deflate HTTP response bodies with a strict 2 MB cap (prevents zip bombs)."""
    enc = (content_encoding or "").lower().strip()
    if not raw_bytes:
        return raw_bytes
    try:
        if "gzip" in enc:
            return zlib.decompressobj(16 + zlib.MAX_WBITS).decompress(raw_bytes, MAX_DECOMPRESSED_BYTES)
        if "deflate" in enc:
            try:
                return zlib.decompressobj(zlib.MAX_WBITS).decompress(raw_bytes, MAX_DECOMPRESSED_BYTES)
            except zlib.error:
                return zlib.decompressobj(-zlib.MAX_WBITS).decompress(raw_bytes, MAX_DECOMPRESSED_BYTES)
    except Exception:
        return raw_bytes
    return raw_bytes


def _extract_title(raw_html: str) -> str:
    m = re.search(r"(?is)<title[^>]*>(.*?)</title>", raw_html or "")
    if not m:
        return ""
    text = html.unescape(re.sub(r"<[^>]+>", " ", m.group(1)))
    return re.sub(r"\s+", " ", text).strip()


def _extract_meta_tags(raw_html: str) -> List[str]:
    """Extract useful description / OpenGraph / price meta tags."""
    if not raw_html:
        return []
    wanted = {
        "description": "Description",
        "og:title": "Title",
        "og:description": "Summary",
        "twitter:description": "Summary",
        "product:price:amount": "Price",
        "product:price:currency": "Currency",
    }
    found: List[str] = []
    seen_vals: set[str] = set()
    for m in re.finditer(r"(?is)<meta\b[^>]+>", raw_html):
        tag = m.group(0)
        name_m = re.search(r'(?i)\b(?:name|property)=["\']([^"\']+)["\']', tag)
        cont_m = re.search(r'(?i)\bcontent=["\']([^"\']+)["\']', tag)
        if not (name_m and cont_m):
            continue
        key = name_m.group(1).strip().lower()
        if key not in wanted:
            continue
        val = re.sub(r"\s+", " ", html.unescape(cont_m.group(1))).strip()
        if not val or len(val) < 3 or val.lower() in seen_vals:
            continue
        seen_vals.add(val.lower())
        found.append(f"{wanted[key]}: {val[:260]}")
        if len(found) >= 4:
            break
    return found


def _extract_structured_ld_json(raw_html: str) -> List[str]:
    """Extract products, prices, ratings, lists, articles, and FAQs from application/ld+json."""
    if not raw_html:
        return []
    notes: List[str] = []
    seen: set[str] = set()

    def _add(line: str) -> None:
        cleaned = re.sub(r"\s+", " ", line).strip()
        if cleaned and cleaned.lower() not in seen and len(notes) < 12:
            seen.add(cleaned.lower())
            notes.append(cleaned)

    def _format_offer(offers: Any) -> str:
        if isinstance(offers, list) and offers:
            offers = offers[0]
        if not isinstance(offers, dict):
            return ""
        curr = str(offers.get("priceCurrency", "") or "").strip()
        price = offers.get("price")
        low = offers.get("lowPrice")
        high = offers.get("highPrice")
        if price is not None and str(price).strip():
            return f"{price} {curr}".strip()
        if low is not None and high is not None:
            return f"{low}-{high} {curr}".strip()
        if low is not None:
            return f"from {low} {curr}".strip()
        return ""

    def _format_rating(rating: Any) -> str:
        if not isinstance(rating, dict):
            return ""
        val = rating.get("ratingValue")
        cnt = rating.get("reviewCount") or rating.get("ratingCount")
        if val is not None:
            return f"Rating {val}" + (f" ({cnt} reviews)" if cnt else "")
        return ""

    def _visit(obj: Any, depth: int = 0) -> None:
        if len(notes) >= 12 or depth > 20:
            return
        if isinstance(obj, list):
            for el in obj:
                _visit(el, depth + 1)
            return
        if not isinstance(obj, dict):
            return
        if isinstance(obj.get("@graph"), list):
            _visit(obj["@graph"], depth + 1)

        name = str(obj.get("name") or obj.get("headline") or "").strip()
        offer_txt = _format_offer(obj.get("offers"))
        rating_txt = _format_rating(obj.get("aggregateRating"))

        if name and (offer_txt or rating_txt):
            parts = [name]
            if offer_txt:
                parts.append(offer_txt)
            if rating_txt:
                parts.append(rating_txt)
            _add(" — ".join(parts))
        elif name and obj.get("description"):
            desc = re.sub(r"\s+", " ", str(obj["description"])).strip()
            if desc:
                _add(f"{name}: {desc[:200]}")

        if isinstance(obj.get("itemListElement"), list):
            for el in obj["itemListElement"][:10]:
                if not isinstance(el, dict):
                    continue
                sub = el.get("item") if isinstance(el.get("item"), dict) else el
                if isinstance(sub, dict) and sub.get("name"):
                    sub_name = str(sub["name"]).strip()
                    sub_offer = _format_offer(sub.get("offers"))
                    sub_rating = _format_rating(sub.get("aggregateRating"))
                    parts = [sub_name]
                    if sub_offer:
                        parts.append(sub_offer)
                    if sub_rating:
                        parts.append(sub_rating)
                    _add(" — ".join(parts))

        if isinstance(obj.get("mainEntity"), list):
            for qa in obj["mainEntity"][:4]:
                if isinstance(qa, dict) and qa.get("name"):
                    ans = qa.get("acceptedAnswer")
                    if isinstance(ans, dict) and ans.get("text"):
                        _add(f"Q: {str(qa['name']).strip()} A: {str(ans['text']).strip()[:200]}")

    for m in re.finditer(
        r'(?is)<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
        raw_html,
    ):
        raw_json = m.group(1).strip()
        if not raw_json:
            continue
        try:
            payload = json.loads(raw_json)
            _visit(payload)
        except Exception:
            continue
        if len(notes) >= 12:
            break
    return notes


def _html_to_clean_text(raw_html: str, max_chars: int = 3400) -> str:
    """Convert raw HTML into clean readable text, preserving JSON-LD and meta descriptions."""
    if not raw_html:
        return ""
    title = _extract_title(raw_html)
    metas = _extract_meta_tags(raw_html)
    structured = _extract_structured_ld_json(raw_html)

    cleaned = re.sub(
        r"(?is)<(script|style|noscript|svg|canvas|iframe|template)\b[^>]*>.*?</\1>",
        " ",
        raw_html,
    )
    cleaned = re.sub(r"(?is)<(script|style)\b[^>]*>.*$", " ", cleaned)
    cleaned = re.sub(r"(?is)<!--.*?-->", " ", cleaned)
    cleaned = re.sub(
        r"(?i)</?(?:p|div|li|tr|h[1-6]|br|section|article|td|th|dt|dd|header|footer|nav|main)\b[^>]*>",
        "\n",
        cleaned,
    )
    cleaned = re.sub(r"(?s)<[^>]+>", " ", cleaned)
    cleaned = html.unescape(cleaned)

    lines: List[str] = []
    seen_recent: set[str] = set()

    def _append_line(ln: str) -> None:
        compact = re.sub(r"[ \t\r\f\v]+", " ", ln).strip()
        if len(compact) < 3:
            return
        low = compact.lower()
        if low.startswith((
            "window.__", "document.", "function(", "(function", "{var ",
            "var __", "__webpack", "self.__next", "webpackchunk",
        )):
            return
        if low in seen_recent:
            return
        seen_recent.add(low)
        lines.append(compact)

    if title:
        _append_line(f"Page Title: {title}")
    for m_line in metas:
        _append_line(m_line)
    for s_line in structured:
        _append_line(f"[Structured] {s_line}")

    for ln in cleaned.splitlines():
        _append_line(ln)

    joined = "\n".join(lines)
    if len(joined) > max_chars:
        joined = joined[:max_chars].rsplit(" ", 1)[0] + "..."
    return joined


def _extract_page_links(base_url: str, raw_html: str, max_links: int = 12) -> List[Tuple[str, str]]:
    """Extract up to max_links clean, clickable public links as (anchor_text, full_url)."""
    if not raw_html or not base_url:
        return []
    base_parsed = urllib.parse.urlparse(base_url)
    base_host = base_parsed.netloc.lower().removeprefix("www.")
    base_norm = base_url.rstrip("/")

    candidates: Dict[str, Tuple[int, str]] = {}
    for m in re.finditer(r'(?is)<a\b[^>]*href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', raw_html):
        raw_href = html.unescape(m.group(1)).strip()
        if not raw_href or raw_href.startswith(("#", "javascript:", "mailto:", "tel:", "data:")):
            continue
        full_url = urllib.parse.urljoin(base_url, raw_href)
        # Strip fragment
        full_url = full_url.split("#", 1)[0].strip()
        if not full_url or full_url.rstrip("/") == base_norm:
            continue
        if not _is_safe_public_url(full_url):
            continue
        parsed = urllib.parse.urlparse(full_url)
        if parsed.path.lower().endswith(_STATIC_ASSET_EXTS):
            continue

        anchor = html.unescape(re.sub(r"(?s)<[^>]+>", " ", m.group(2)))
        anchor = re.sub(r"\s+", " ", anchor).strip()
        if not anchor:
            # Fallback to readable path slug
            slug = parsed.path.strip("/").split("/")[-1] if parsed.path.strip("/") else parsed.netloc
            anchor = slug.replace("-", " ").replace("_", " ").strip() or parsed.netloc
        anchor = anchor[:80]

        score = 2
        link_host = parsed.netloc.lower().removeprefix("www.")
        if link_host == base_host:
            score += 3
        if 4 <= len(anchor) <= 60:
            score += 2
        anc_low = anchor.lower()
        path_low = parsed.path.lower()
        if any(w in anc_low or w in path_low for w in _LOW_VALUE_LINK_WORDS):
            score -= 4

        prev = candidates.get(full_url)
        if prev is None or score > prev[0]:
            candidates[full_url] = (score, anchor)

    ranked = sorted(candidates.items(), key=lambda kv: kv[1][0], reverse=True)
    return [(anchor, url) for url, (_, anchor) in ranked[:max_links]]


def _is_captcha_wall(raw_html: str, clean_text: str, title: str = "") -> bool:
    """Detect explicit CAPTCHA / human-verification walls (never attempt to bypass them)."""
    title_low = (title or _extract_title(raw_html)).lower()
    if any(marker in title_low for marker in _CAPTCHA_TITLE_MARKERS):
        return True

    # Only inspect body markers if the readable content is short (avoids false positives on articles mentioning CAPTCHA)
    if len(clean_text.strip()) < 1500:
        combined = (clean_text + "\n" + raw_html[:24000]).lower()
        if any(marker in combined for marker in _CAPTCHA_BODY_MARKERS):
            return True
    return False


def _needs_js_rendering(
    raw_html: str,
    clean_text: str,
    status_code: int = 200,
    content_type: str = "",
) -> bool:
    """Detect whether an HTTP response is an unrendered JS SPA shell or JS challenge needing headless DOM."""
    ctype_low = (content_type or "").lower()
    if "json" in ctype_low or "text/plain" in ctype_low:
        return False
    if status_code in (403, 503):
        return True
    if len(clean_text.strip()) < 260:
        return True
    sample = raw_html[:40000]
    for pat in _SPA_SHELL_PATTERNS:
        if pat.search(sample):
            return True
    return False


def find_headless_browser() -> Optional[str]:
    """Locate installed Microsoft Edge (msedge.exe) or Google Chrome (chrome.exe) on Windows (trusted paths first)."""
    env_roots = [
        os.environ.get("PROGRAMFILES", r"C:\Program Files"),
        os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"),
        os.environ.get("LOCALAPPDATA", ""),
    ]
    rel_candidates = [
        r"Microsoft\Edge\Application\msedge.exe",
        r"Google\Chrome\Application\chrome.exe",
    ]
    for rel in rel_candidates:
        for root in env_roots:
            if not root:
                continue
            cand = Path(root) / rel
            try:
                if cand.is_file():
                    return str(cand)
            except OSError:
                continue

    # Fallback to PATH excluding CWD ('.') to prevent binary planting
    cwd_res = Path.cwd().resolve()
    safe_path = os.pathsep.join(
        p for p in os.environ.get("PATH", "").split(os.pathsep)
        if p.strip() and p.strip() != "."
    )
    for name in ("msedge", "msedge.exe", "chrome", "chrome.exe"):
        found = shutil.which(name, path=safe_path)
        if found:
            fp = Path(found)
            try:
                if fp.is_file() and fp.resolve().parent != cwd_res:
                    return str(fp)
            except OSError:
                continue
    return None


def _render_page_headless(url: str, timeout: float = 12.0) -> Optional[str]:
    """Render a JS-heavy page via installed Edge/Chrome in an isolated ephemeral profile (zero pip deps)."""
    if not _is_safe_public_url(url, resolve_dns=True):
        return None
    browser = find_headless_browser()
    if not browser:
        return None
    import tempfile

    try:
        with tempfile.TemporaryDirectory(prefix="vector_headless_") as tmp_profile:
            cmd = [
                browser,
                "--headless=new",
                "--incognito",
                f"--user-data-dir={tmp_profile}",
                "--disable-gpu",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-extensions",
                "--host-resolver-rules=MAP localhost 0.0.0.0, MAP *.local 0.0.0.0, MAP *.internal 0.0.0.0",
                "--dump-dom",
                "--virtual-time-budget=6000",
                url,
            ]
            proc = subprocess.run(
                cmd,
                capture_output=True,
                timeout=timeout,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            stdout = (proc.stdout or b"")[:MAX_DECOMPRESSED_BYTES]
            if not stdout:
                return None
            rendered = stdout.decode("utf-8", errors="replace").strip()
            return rendered if len(rendered) >= 40 else None
    except Exception:
        return None


def _decode_bing_url(raw_href: str) -> str:
    """Decode Bing tracking click links (u=a1<base64>) back to clean target URLs."""
    href = html.unescape(raw_href or "").strip()
    if "bing.com/ck/a" in href and "u=" in href:
        try:
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(href).query)
            u_val = (qs.get("u") or [""])[0]
            if u_val.startswith("a1"):
                b64 = u_val[2:]
                b64 += "=" * (-len(b64) % 4)
                decoded = base64.urlsafe_b64decode(b64.encode("ascii")).decode("utf-8", errors="ignore")
                if decoded.startswith(("http://", "https://")):
                    return decoded
        except Exception:
            pass
    return href


def bing_web_search(query: str, timeout: float = 7.0, max_results: int = 6) -> List[Dict[str, str]]:
    """Execute live Bing HTML search (setlang=en, decodes ck/a URLs) and return top results."""
    q = (query or "").strip()
    if not q:
        return []
    results: List[Dict[str, str]] = []
    seen_urls: set[str] = set()
    try:
        url = "https://www.bing.com/search?setlang=en&q=" + urllib.parse.quote_plus(q)
        req = urllib.request.Request(url, headers=_BROWSER_HEADERS)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = _decompress_body(resp.read(320_000), str(resp.headers.get("Content-Encoding", "")))
            body = raw.decode("utf-8", errors="replace")

        blocks = re.split(r'(?=<li[^>]+class=["\'][^"\']*\bb_algo\b)', body, flags=re.IGNORECASE)
        for blk in blocks[1:]:
            link_m = re.search(
                r'<h2[^>]*>\s*<a[^>]+href=["\']([^"\']+)["\'][^>]*>(.*?)</a>',
                blk,
                re.DOTALL | re.IGNORECASE,
            )
            if not link_m:
                continue
            href = _decode_bing_url(link_m.group(1))
            if not _is_safe_public_url(href) or href in seen_urls:
                continue
            title = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", link_m.group(2)))).strip()
            snip_m = re.search(
                r'<div[^>]+class=["\'][^"\']*\bb_caption\b[^"\']*["\'][^>]*>.*?<p[^>]*>(.*?)</p>',
                blk,
                re.DOTALL | re.IGNORECASE,
            )
            if not snip_m:
                snip_m = re.search(r"<p[^>]*>(.*?)</p>", blk, re.DOTALL | re.IGNORECASE)
            snippet = (
                re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", snip_m.group(1)))).strip()
                if snip_m
                else ""
            )
            if title or snippet:
                seen_urls.add(href)
                results.append({"title": title, "url": href, "snippet": snippet})
            if len(results) >= max_results:
                break
    except Exception:
        pass

    # Lightweight DuckDuckGo HTML fallback if Bing returned nothing
    if not results:
        try:
            url = "https://html.duckduckgo.com/html/?q=" + urllib.parse.quote_plus(q)
            req = urllib.request.Request(url, headers=_BROWSER_HEADERS)
            with urllib.request.urlopen(req, timeout=min(4.0, timeout)) as resp:
                raw = _decompress_body(resp.read(260_000), str(resp.headers.get("Content-Encoding", "")))
                body = raw.decode("utf-8", errors="replace")
            blocks = re.split(r'(?=<div[^>]+class=["\'][^"\']*result__body)', body, flags=re.IGNORECASE)
            for blk in blocks[1:]:
                link_m = re.search(
                    r'<a[^>]+class=["\'][^"\']*result__a[^"\']*["\'][^>]+href=["\']([^"\']+)["\'][^>]*>(.*?)</a>',
                    blk,
                    re.DOTALL | re.IGNORECASE,
                )
                if not link_m:
                    continue
                raw_href = html.unescape(link_m.group(1))
                if "uddg=" in raw_href:
                    qs = urllib.parse.parse_qs(urllib.parse.urlparse(raw_href).query)
                    if qs.get("uddg"):
                        raw_href = qs["uddg"][0]
                elif raw_href.startswith("//"):
                    raw_href = "https:" + raw_href
                if not _is_safe_public_url(raw_href) or raw_href in seen_urls:
                    continue
                title = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", link_m.group(2)))).strip()
                snip_m = re.search(
                    r'class=["\'][^"\']*result__snippet[^"\']*["\'][^>]*>(.*?)</(?:a|div|span)>',
                    blk,
                    re.DOTALL | re.IGNORECASE,
                )
                snippet = (
                    re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", snip_m.group(1)))).strip()
                    if snip_m
                    else ""
                )
                if title or snippet:
                    seen_urls.add(raw_href)
                    results.append({"title": title, "url": raw_href, "snippet": snippet})
                if len(results) >= max_results:
                    break
        except Exception:
            pass

    return results


def fetch_page_smart(
    url: str,
    timeout: float = 8.0,
    headless_timeout: float = 12.0,
    max_chars: int = 3400,
    on_progress: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    """Fetch a public webpage with Tier 1 HTTP + automatic Tier 2 headless Edge/Chrome fallback."""
    norm_url = _normalize_url(url)
    if not _is_safe_public_url(norm_url):
        return {
            "ok": False,
            "url": norm_url,
            "title": "",
            "text": "",
            "links": [],
            "structured": [],
            "used_headless": False,
            "captcha_blocked": False,
            "error": "Blocked unsafe or non-public URL.",
        }

    host = urllib.parse.urlparse(norm_url).netloc
    if on_progress:
        on_progress(f"Fetching {host[:32]}...")

    raw_html = ""
    ctype = ""
    status_code = 0
    final_url = norm_url
    http_err_msg: Optional[str] = None

    # Tier 1: Fast HTTP via hardened opener (pre-hop SSRF redirect validation)
    try:
        req = urllib.request.Request(norm_url, headers=_BROWSER_HEADERS)
        with _open_public_url(req, timeout=timeout) as resp:
            status_code = getattr(resp, "status", 200) or 200
            final_url = resp.geturl() or norm_url
            if not _is_safe_public_url(final_url):
                return {
                    "ok": False,
                    "url": norm_url,
                    "title": "",
                    "text": "",
                    "links": [],
                    "structured": [],
                    "used_headless": False,
                    "captcha_blocked": False,
                    "error": "Redirected to an unsafe or non-public URL.",
                }
            ctype = str(resp.headers.get("Content-Type", "")).lower()
            if ctype and not any(k in ctype for k in ("text/", "json", "xml", "xhtml")):
                return {
                    "ok": False,
                    "url": final_url,
                    "title": "",
                    "text": "",
                    "links": [],
                    "structured": [],
                    "used_headless": False,
                    "captcha_blocked": False,
                    "error": f"Unsupported content type: {ctype}",
                }
            raw_bytes = _decompress_body(
                resp.read(400_000),
                str(resp.headers.get("Content-Encoding", "")),
            )
            charset = "utf-8"
            m_cs = re.search(r'charset=["\']?([a-zA-Z0-9._-]+)', ctype)
            if m_cs:
                charset = m_cs.group(1)
            try:
                raw_html = raw_bytes.decode(charset, errors="replace")
            except LookupError:
                raw_html = raw_bytes.decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        status_code = e.code
        http_err_msg = f"HTTP {e.code}"
        err_url = getattr(e, "geturl", lambda: norm_url)() or norm_url
        if not _is_safe_public_url(err_url):
            return {
                "ok": False,
                "url": norm_url,
                "title": "",
                "text": "",
                "links": [],
                "structured": [],
                "used_headless": False,
                "captcha_blocked": False,
                "error": "Redirected to an unsafe or non-public URL.",
            }
        try:
            ctype = str(e.headers.get("Content-Type", "")).lower() if e.headers else ""
            err_bytes = _decompress_body(
                e.read(120_000),
                str(e.headers.get("Content-Encoding", "")) if e.headers else "",
            )
            raw_html = err_bytes.decode("utf-8", errors="replace")
        except Exception:
            raw_html = ""
    except Exception as e:
        http_err_msg = str(e)

    # Extract Tier 1 content
    if "json" in ctype and raw_html:
        t1_title = host
        t1_text = raw_html[:max_chars]
        t1_links: List[Tuple[str, str]] = []
        t1_structured: List[str] = []
    else:
        t1_title = _extract_title(raw_html)
        t1_structured = _extract_structured_ld_json(raw_html)
        t1_text = _html_to_clean_text(raw_html, max_chars=max_chars)
        t1_links = _extract_page_links(final_url, raw_html, max_links=12)

    # Never bypass CAPTCHA / human-verification walls
    if raw_html and _is_captcha_wall(raw_html, t1_text, t1_title):
        return {
            "ok": False,
            "url": final_url,
            "title": t1_title,
            "text": "",
            "links": [],
            "structured": [],
            "used_headless": False,
            "captcha_blocked": True,
            "error": f"Site ({host}) is gated by a CAPTCHA or human-verification wall and cannot be scraped.",
        }

    # Tier 2: Headless browser fallback for JS-rendered SPAs or JS challenges
    used_headless = False
    is_dns_error = bool(http_err_msg and "getaddrinfo failed" in http_err_msg.lower())
    should_render = (
        (not raw_html and status_code in (0, 403, 503) and not is_dns_error)
        or (bool(raw_html) and _needs_js_rendering(raw_html, t1_text, status_code=status_code, content_type=ctype))
    )
    if should_render and find_headless_browser():
        if on_progress:
            on_progress(f"Rendering JavaScript on {host[:28]}...")
        rendered_html = _render_page_headless(final_url, timeout=headless_timeout)
        if rendered_html:
            used_headless = True
            t2_title = _extract_title(rendered_html)
            t2_structured = _extract_structured_ld_json(rendered_html)
            t2_text = _html_to_clean_text(rendered_html, max_chars=max_chars)
            t2_links = _extract_page_links(final_url, rendered_html, max_links=12)

            if _is_captcha_wall(rendered_html, t2_text, t2_title):
                return {
                    "ok": False,
                    "url": final_url,
                    "title": t2_title,
                    "text": "",
                    "links": [],
                    "structured": [],
                    "used_headless": True,
                    "captcha_blocked": True,
                    "error": f"Site ({host}) is gated by a CAPTCHA or human-verification wall and cannot be scraped.",
                }

            if len(t2_text) > len(t1_text) or not t1_text:
                return {
                    "ok": bool(t2_text),
                    "url": final_url,
                    "title": t2_title or t1_title or host,
                    "text": t2_text,
                    "links": t2_links or t1_links,
                    "structured": t2_structured or t1_structured,
                    "used_headless": True,
                    "captcha_blocked": False,
                    "error": None if t2_text else (http_err_msg or "Rendered page was empty."),
                }

    if t1_text and status_code < 400:
        return {
            "ok": True,
            "url": final_url,
            "title": t1_title or host,
            "text": t1_text,
            "links": t1_links,
            "structured": t1_structured,
            "used_headless": used_headless,
            "captcha_blocked": False,
            "error": None,
        }

    return {
        "ok": False,
        "url": final_url,
        "title": t1_title or host,
        "text": t1_text,
        "links": t1_links,
        "structured": t1_structured,
        "used_headless": used_headless,
        "captcha_blocked": False,
        "error": http_err_msg or "Could not extract readable content from page.",
    }


def fetch_market_quote(symbol_or_name: str, timeout: float = 6.0) -> Dict[str, Any]:
    """Fetch real-time stock / crypto / index quote via Yahoo Finance Search + Chart API."""
    raw = (symbol_or_name or "").strip()
    if not raw:
        return {"ok": False, "symbol": "", "name": "", "summary": "", "url": "", "error": "Empty symbol."}

    low = raw.lower()
    symbol = ""

    # 1. Known common names / tickers
    if low in _COMMON_TICKERS:
        symbol = _COMMON_TICKERS[low]
    else:
        for name, sym in _COMMON_TICKERS.items():
            if re.search(rf"\b{re.escape(name)}\b", low):
                symbol = sym
                break

    # 2. Explicit uppercase ticker pattern (e.g. NVDA, AAPL, BTC-USD, ^GSPC, GC=F, BBCA.JK)
    if not symbol and re.fullmatch(r"[\^]?[A-Za-z0-9]{1,6}(?:[-.=][A-Za-z0-9]{1,4})?", raw):
        if raw.isupper() or any(ch in raw for ch in ("-", "^", "=", ".")):
            symbol = raw.upper()

    # 3. Dynamic resolution via Yahoo Finance Search API
    if not symbol:
        try:
            s_url = (
                "https://query2.finance.yahoo.com/v1/finance/search?quotesCount=4&newsCount=0&q="
                + urllib.parse.quote_plus(raw)
            )
            req = urllib.request.Request(s_url, headers=_BROWSER_HEADERS)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw_bytes = _decompress_body(resp.read(100_000), str(resp.headers.get("Content-Encoding", "")))
                s_data = json.loads(raw_bytes.decode("utf-8", errors="replace"))
            for item in s_data.get("quotes", [])[:4]:
                sym = str(item.get("symbol", "")).strip()
                qtype = str(item.get("quoteType", "")).upper()
                if sym and qtype in ("EQUITY", "ETF", "CRYPTOCURRENCY", "INDEX", "FUTURE", "CURRENCY"):
                    symbol = sym
                    break
        except Exception:
            pass

    if not symbol:
        return {
            "ok": False,
            "symbol": "",
            "name": raw,
            "summary": "",
            "url": "",
            "error": f"Could not resolve market ticker for '{raw}'.",
        }

    # 4. Fetch live quote from Yahoo Finance Chart API
    try:
        chart_url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(symbol)}?interval=1d&range=1d"
        req = urllib.request.Request(chart_url, headers=_BROWSER_HEADERS)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw_bytes = _decompress_body(resp.read(120_000), str(resp.headers.get("Content-Encoding", "")))
            data = json.loads(raw_bytes.decode("utf-8", errors="replace"))
        res_list = data.get("chart", {}).get("result") or []
        if not res_list:
            return {
                "ok": False,
                "symbol": symbol,
                "name": raw,
                "summary": "",
                "url": "",
                "error": f"No market data returned for {symbol}.",
            }
        meta = res_list[0].get("meta", {})
        price = meta.get("regularMarketPrice")
        if price is None:
            return {
                "ok": False,
                "symbol": symbol,
                "name": raw,
                "summary": "",
                "url": "",
                "error": f"No live price available for {symbol}.",
            }
        prev = meta.get("chartPreviousClose") or meta.get("previousClose")
        currency = str(meta.get("currency", "USD") or "USD")
        exch = str(meta.get("exchangeName", "") or "")
        short_name = str(meta.get("shortName") or meta.get("longName") or symbol)

        chg_txt = ""
        if isinstance(prev, (int, float)) and prev:
            diff = float(price) - float(prev)
            pct = (diff / float(prev)) * 100.0
            sign = "+" if diff >= 0 else ""
            chg_txt = f" ({sign}{diff:.2f}, {sign}{pct:.2f}% vs prev close {prev:.2f})"
        high = meta.get("regularMarketDayHigh")
        low_p = meta.get("regularMarketDayLow")
        range_txt = f", Day range: {low_p:.2f}–{high:.2f}" if high and low_p else ""

        summary = (
            f"[Live Market Quote] {short_name} ({symbol}"
            + (f", {exch}" if exch else "")
            + f"): {float(price):.2f} {currency}{chg_txt}{range_txt}"
        )
        quote_url = f"https://finance.yahoo.com/quote/{urllib.parse.quote(symbol)}"
        return {
            "ok": True,
            "symbol": symbol,
            "name": short_name,
            "summary": summary,
            "url": quote_url,
            "error": None,
        }
    except Exception as e:
        return {
            "ok": False,
            "symbol": symbol,
            "name": raw,
            "summary": "",
            "url": "",
            "error": f"Market quote fetch failed for {symbol}: {e}",
        }


def _parse_tool_call(raw_text: str) -> Optional[Dict[str, Any]]:
    """Defensively parse an LLM JSON tool call (handles markdown fences, extra text, and key aliases)."""
    text = (raw_text or "").strip()
    if not text:
        return None

    parsed: Optional[Dict[str, Any]] = None

    # 1. Direct JSON parse
    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            parsed = obj
    except Exception:
        pass

    # 2. Strip markdown code fences
    if parsed is None:
        fence_m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL | re.IGNORECASE)
        if fence_m:
            try:
                obj = json.loads(fence_m.group(1))
                if isinstance(obj, dict):
                    parsed = obj
            except Exception:
                pass

    # 3. Extract outermost JSON object
    if parsed is None:
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end > start:
            try:
                obj = json.loads(text[start : end + 1])
                if isinstance(obj, dict):
                    parsed = obj
            except Exception:
                pass

    if not isinstance(parsed, dict):
        return None

    # Normalize tool name and nested argument dicts
    tool = str(parsed.get("tool") or parsed.get("action") or parsed.get("name") or "").strip().lower()
    args: Dict[str, Any] = dict(parsed)
    for nested_key in ("arguments", "args", "params", "parameters", "input"):
        sub = parsed.get(nested_key)
        if isinstance(sub, dict):
            args.update(sub)

    if tool in ("web_search", "search", "bing_search"):
        q = str(args.get("query") or args.get("q") or args.get("search") or "").strip()
        return {"tool": "web_search", "query": q}

    if tool in ("fetch_page", "fetch", "scrape", "scrape_page", "open_url", "get_page"):
        u = str(args.get("url") or args.get("link") or args.get("href") or "").strip()
        return {"tool": "fetch_page", "url": u}

    if tool in ("market_quote", "stock_quote", "quote", "price_quote", "ticker"):
        sym = str(
            args.get("symbol_or_name")
            or args.get("symbol")
            or args.get("ticker")
            or args.get("name")
            or args.get("query")
            or ""
        ).strip()
        return {"tool": "market_quote", "symbol_or_name": sym}

    if tool in ("answer", "final_answer", "reply", "respond", "done"):
        ans = str(
            args.get("text")
            or args.get("answer")
            or args.get("response")
            or args.get("message")
            or args.get("content")
            or ""
        ).strip()
        return {"tool": "answer", "text": ans}

    # Infer tool if LLM omitted "tool" key but provided unmistakable parameter keys
    if not tool:
        if "url" in args and isinstance(args["url"], str):
            return {"tool": "fetch_page", "url": args["url"].strip()}
        if "symbol_or_name" in args and isinstance(args["symbol_or_name"], str):
            return {"tool": "market_quote", "symbol_or_name": args["symbol_or_name"].strip()}
        if "query" in args and isinstance(args["query"], str):
            return {"tool": "web_search", "query": args["query"].strip()}
        if "text" in args and isinstance(args["text"], str):
            return {"tool": "answer", "text": args["text"].strip()}

    return None


def _is_not_found_answer(answer: str) -> bool:
    low = (answer or "").strip().lower()
    if not low:
        return True
    return any(phrase in low for phrase in _NOT_FOUND_PHRASES)


class OllamaWebAgent:
    """Ollama-directed ReAct web scraper that plans and executes web searches, fetches, and quotes."""

    MAX_STEPS = 4

    def __init__(self, config: AgentConfig) -> None:
        self.config = config

    def _llm_timeout(self) -> float:
        try:
            return max(10.0, float(getattr(self.config, "llm_timeout", 180.0) or 180.0))
        except Exception:
            return 180.0

    def _call_llm(
        self,
        messages: List[Dict[str, str]],
        json_mode: bool = True,
        temperature: float = 0.1,
    ) -> str:
        """Send a chat completion request to any configured local or cloud LLM provider."""
        from llm_client import LLMRequestError, call_llm_chat

        try:
            return call_llm_chat(
                self.config,
                messages,
                temperature=temperature,
                json_mode=json_mode,
                timeout=self._llm_timeout(),
            )
        except LLMRequestError as exc:
            raise LLMUnreachableError(str(exc)) from exc

    def search_and_answer(
        self,
        question: str,
        target_url: Optional[str] = None,
        on_progress: Optional[Callable[[str], None]] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> Dict[str, Any]:
        """Run an Ollama-directed ReAct loop (up to 4 tool steps) to answer a live web question."""
        q = (question or "").strip()
        norm_target = _normalize_url(target_url) if target_url else ""

        if not q and not norm_target:
            return {
                "answer": NOT_FOUND_ANSWER,
                "sources": [],
                "found": False,
                "facts": [],
                "error": None,
            }

        sources: List[str] = []
        facts: List[str] = []
        observations: List[str] = []
        fetched_urls: set[str] = set()
        searched_queries: set[str] = set()

        def _add_source(u: str) -> None:
            if u and _is_safe_public_url(u) and u not in sources:
                sources.append(u)

        def _add_fact(text: str) -> None:
            clean = re.sub(r"\s+", " ", (text or "")).strip()
            if clean and clean not in facts and len(facts) < 12:
                facts.append(clean[:600])

        def _is_cancelled() -> bool:
            return bool(cancel_event is not None and cancel_event.is_set())

        user_prompt = f"User question: {q or f'Summarize key data from {norm_target}'}"
        if norm_target:
            user_prompt += (
                f"\nTarget website provided by user: {norm_target}\n"
                "Start by calling fetch_page on this target URL (or web_search for it)."
            )

        messages: List[Dict[str, str]] = [
            {"role": "system", "content": _REACT_SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ]

        final_answer: Optional[str] = None

        for step_idx in range(self.MAX_STEPS):
            if _is_cancelled():
                return {
                    "answer": "Cancelled.",
                    "sources": sources,
                    "found": False,
                    "facts": facts,
                    "error": None,
                }

            if on_progress:
                on_progress(f"Thinking (step {step_idx + 1}/{self.MAX_STEPS})...")

            try:
                raw_reply = self._call_llm(messages, json_mode=True, temperature=0.1)
            except LLMUnreachableError as exc:
                return {
                    "answer": "",
                    "sources": sources,
                    "found": False,
                    "facts": facts,
                    "error": str(exc),
                }

            tool_call = _parse_tool_call(raw_reply)
            if tool_call is None:
                # Defensive recovery if a small LLM emits plain text instead of JSON
                if observations and raw_reply:
                    final_answer = raw_reply.strip()
                    break
                messages.append({"role": "assistant", "content": raw_reply or "{}"})
                messages.append({
                    "role": "user",
                    "content": (
                        "Invalid response format. Reply with ONLY one JSON object: "
                        '{"tool": "web_search", "query": "..."}, '
                        '{"tool": "fetch_page", "url": "https://..."}, '
                        '{"tool": "market_quote", "symbol_or_name": "..."}, or '
                        '{"tool": "answer", "text": "..."}.'
                    ),
                })
                continue

            tool_name = tool_call["tool"]
            messages.append({"role": "assistant", "content": json.dumps(tool_call)})

            if tool_name == "answer":
                candidate_text = str(tool_call.get("text", "")).strip()
                # If Ollama tried to answer on step 1 with zero live data gathered, nudge once
                if not observations and step_idx == 0 and not _is_not_found_answer(candidate_text):
                    messages.append({
                        "role": "user",
                        "content": (
                            "You have not gathered any live web data yet. "
                            "Call web_search, fetch_page, or market_quote first to verify live facts."
                        ),
                    })
                    continue
                final_answer = candidate_text or NOT_FOUND_ANSWER
                break

            if _is_cancelled():
                return {
                    "answer": "Cancelled.",
                    "sources": sources,
                    "found": False,
                    "facts": facts,
                    "error": None,
                }

            if tool_name == "web_search":
                search_q = str(tool_call.get("query", "")).strip() or q
                if search_q.lower() in searched_queries:
                    obs = f"[web_search] Already searched '{search_q}'. Try a different query, fetch one of the URLs above, or answer."
                else:
                    searched_queries.add(search_q.lower())
                    if on_progress:
                        on_progress(f"Searching web: {search_q[:36]}...")
                    hits = bing_web_search(search_q, timeout=7.0, max_results=6)
                    if hits:
                        lines = [f"[web_search results for '{search_q}']"]
                        for i, h in enumerate(hits, 1):
                            lines.append(f"{i}. {h['title']}\n   URL: {h['url']}\n   Snippet: {h['snippet']}")
                            if h["snippet"]:
                                _add_fact(f"{h['title']}: {h['snippet']}")
                                _add_source(h["url"])
                        obs = "\n".join(lines)
                    else:
                        obs = f"[web_search] No results returned for '{search_q}'. Try broader keywords."
                observations.append(obs)
                messages.append({"role": "user", "content": f"Observation:\n{obs}"})
                continue

            if tool_name == "fetch_page":
                req_url = _normalize_url(str(tool_call.get("url", "")).strip())
                if not req_url:
                    obs = "[fetch_page] Missing URL. Provide a valid https:// URL."
                elif req_url in fetched_urls:
                    obs = f"[fetch_page] Already fetched {req_url}. Pick a different link, run web_search, or answer."
                else:
                    fetched_urls.add(req_url)
                    page = fetch_page_smart(req_url, on_progress=on_progress)
                    if page["captcha_blocked"]:
                        obs = f"[fetch_page] {page['error']}"
                    elif page["ok"]:
                        _add_source(page["url"])
                        if page["structured"]:
                            for s in page["structured"][:4]:
                                _add_fact(s)
                        elif page["text"]:
                            _add_fact(page["text"][:450])

                        mode_tag = " (JS rendered)" if page["used_headless"] else ""
                        link_lines = [
                            f"[{idx}] {anc} -> {lnk}"
                            for idx, (anc, lnk) in enumerate(page["links"][:8], 1)
                        ]
                        links_block = "\nLinks on page:\n" + "\n".join(link_lines) if link_lines else ""
                        obs = (
                            f"[fetch_page{mode_tag}] {page['title']} ({page['url']})\n"
                            f"{page['text'][:1200]}"
                            f"{links_block}"
                        )
                    else:
                        obs = f"[fetch_page] Failed to read {req_url}: {page['error']}"
                observations.append(obs)
                messages.append({"role": "user", "content": f"Observation:\n{obs}"})
                continue

            if tool_name == "market_quote":
                sym_q = str(tool_call.get("symbol_or_name", "")).strip() or q
                if on_progress:
                    on_progress(f"Checking market quote: {sym_q[:28]}...")
                quote = fetch_market_quote(sym_q, timeout=6.0)
                if quote["ok"]:
                    _add_source(quote["url"])
                    _add_fact(quote["summary"])
                    obs = f"[market_quote] {quote['summary']}\nSource: {quote['url']}"
                else:
                    obs = f"[market_quote] {quote['error']}"
                observations.append(obs)
                messages.append({"role": "user", "content": f"Observation:\n{obs}"})
                continue

            # Unknown tool name fallback
            messages.append({
                "role": "user",
                "content": (
                    f"Unknown tool '{tool_name}'. Use only: web_search, fetch_page, market_quote, or answer."
                ),
            })

        # Final synthesis call if the 4-step loop finished without calling "answer"
        if final_answer is None:
            if _is_cancelled():
                return {
                    "answer": "Cancelled.",
                    "sources": sources,
                    "found": False,
                    "facts": facts,
                    "error": None,
                }
            if not observations:
                final_answer = NOT_FOUND_ANSWER
            else:
                if on_progress:
                    on_progress("Synthesizing verified answer...")
                gathered_blob = "\n\n---\n\n".join(observations)
                if len(gathered_blob) > 9000:
                    gathered_blob = gathered_blob[:9000] + "\n...[truncated]"
                synth_messages = [
                    {"role": "system", "content": _FINAL_SYNTHESIS_SYSTEM_PROMPT},
                    {
                        "role": "user",
                        "content": (
                            f"Question: {q or norm_target}\n\n"
                            f"Live Scraped Data:\n{gathered_blob}\n\n"
                            "Answer using ONLY the live scraped data gathered in this session. "
                            "If the scraped websites did not contain the answer to the user's question, "
                            "reply honestly: 'I don't know — I searched and scraped the web, but could not find a verified answer.' "
                            "Never fabricate prices, ratings, or facts."
                        ),
                    },
                ]
                try:
                    final_answer = self._call_llm(synth_messages, json_mode=False, temperature=0.15)
                except LLMUnreachableError as exc:
                    return {
                        "answer": "",
                        "sources": sources,
                        "found": False,
                        "facts": facts,
                        "error": str(exc),
                    }
                if not final_answer:
                    final_answer = NOT_FOUND_ANSWER

        found = bool(final_answer) and not _is_not_found_answer(final_answer)
        if not found and not final_answer:
            final_answer = NOT_FOUND_ANSWER

        return {
            "answer": final_answer,
            "sources": sources,
            "found": found,
            "facts": facts,
            "error": None,
        }
