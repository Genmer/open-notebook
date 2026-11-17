"""Async web search for the verification pipelines (GA dates, exam concepts).

Three backends tried in order: Tavily when TAVILY_API_KEY is set, then Bing
(the key-free workhorse), then DuckDuckGo HTML scraping — all over the
already-present httpx (no new dependency). Contract for every public
function: failures degrade to an empty result list — search is best-effort
evidence and must never break a verification run, so nothing here raises.
"""

import asyncio
import base64
import html
import os
import re
from typing import Dict, List, Optional
from urllib.parse import parse_qs, urlparse

import httpx
from loguru import logger

SEARCH_TIMEOUT_SECONDS = 5
SEARCH_CONCURRENCY = 5

TAVILY_ENDPOINT = "https://api.tavily.com/search"
BING_ENDPOINT = "https://cn.bing.com/search"
DUCKDUCKGO_ENDPOINT = "https://html.duckduckgo.com/html/"

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (compatible; OpenNotebook/1.0; "
        "+https://github.com/lfnovo/open-notebook)"
    )
}

# Bing only serves the HTML result page to browser-like agents
_BING_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    )
}

# DuckDuckGo HTML results: one title anchor (result__a) followed by one
# snippet anchor (result__snippet) per result, in document order.
_ANCHOR_RE = re.compile(r"<a\b([^>]*)>(.*?)</a>", re.IGNORECASE | re.DOTALL)
_TAG_RE = re.compile(r"<[^>]+>")
_SPAN_RE = re.compile(r"\s+")

# Bing HTML results: <li class="b_algo"> blocks, each holding one title
# anchor (inside <h2>) and one snippet <p> (possibly missing).
_BING_BLOCK_RE = re.compile(
    r'<li\b[^>]*class="[^"]*\bb_algo\b[^"]*"[^>]*>', re.IGNORECASE
)
_FIRST_ANCHOR_RE = re.compile(
    r'<a\b[^>]*href="([^"]+)"[^>]*>(.*?)</a>', re.IGNORECASE | re.DOTALL
)
_FIRST_P_RE = re.compile(r"<p\b[^>]*>(.*?)</p>", re.IGNORECASE | re.DOTALL)

# Created lazily: an asyncio.Semaphore binds to the loop of its first use, so
# an import-time one would leak across pytest event loops. Tests can call
# reset_search_semaphore() between loops.
_SEARCH_SEMAPHORE: Optional[asyncio.Semaphore] = None


def _semaphore() -> asyncio.Semaphore:
    global _SEARCH_SEMAPHORE
    if _SEARCH_SEMAPHORE is None:
        _SEARCH_SEMAPHORE = asyncio.Semaphore(SEARCH_CONCURRENCY)
    return _SEARCH_SEMAPHORE


def reset_search_semaphore() -> None:
    global _SEARCH_SEMAPHORE
    _SEARCH_SEMAPHORE = None


def _strip_tags(fragment: str) -> str:
    return _SPAN_RE.sub(" ", _TAG_RE.sub("", fragment)).strip()


def _clean_text(fragment: str) -> str:
    return _strip_tags(html.unescape(str(fragment or "")))


def _result_url(href: str) -> str:
    """DuckDuckGo wraps outbound links as /l/?uddg=<encoded-url>; unwrap."""
    href = html.unescape(str(href or "").strip())
    if href.startswith("//"):
        href = f"https:{href}"
    parsed = urlparse(href)
    if parsed.path.startswith("/l/"):
        target = parse_qs(parsed.query).get("uddg", [""])[0]
        return target or href
    return href


def _bing_result_url(href: str) -> str:
    """Bing wraps outbound links as /ck/a?...&u=a1<base64>; unwrap when present."""
    href = html.unescape(str(href or "").strip())
    if href.startswith("//"):
        href = f"https:{href}"
    parsed = urlparse(href)
    # page-relative /ck/a links are Bing's too
    if parsed.path.startswith("/ck/a") and (
        not parsed.netloc or "bing.com" in parsed.netloc
    ):
        encoded = parse_qs(parsed.query).get("u", [""])[0]
        candidate = encoded[2:] if encoded.startswith("a1") else encoded
        try:
            decoded = base64.b64decode(candidate + "=" * (-len(candidate) % 4)).decode(
                "utf-8", "ignore"
            )
            if decoded.startswith("http"):
                return decoded
        except Exception:
            pass
    return href


async def search_tavily(query: str, max_results: int = 5) -> List[Dict[str, str]]:
    """Tavily API search; [] on any failure (missing key, HTTP error, bad shape)."""
    api_key = os.getenv("TAVILY_API_KEY", "").strip()
    if not api_key:
        return []
    async with _semaphore():
        try:
            async with httpx.AsyncClient(
                timeout=SEARCH_TIMEOUT_SECONDS, headers=_HEADERS
            ) as client:
                response = await client.post(
                    TAVILY_ENDPOINT,
                    json={
                        "api_key": api_key,
                        "query": query,
                        "max_results": max_results,
                    },
                )
                response.raise_for_status()
                payload = response.json()
        except Exception as e:
            logger.warning(f"Tavily search failed for query {query!r}: {e}")
            return []
    results: List[Dict[str, str]] = []
    for item in (payload or {}).get("results") or []:
        url = str(item.get("url") or "").strip()
        if not url:
            continue
        results.append(
            {
                "title": _clean_text(item.get("title")),
                "url": url,
                "snippet": _clean_text(item.get("content")),
            }
        )
        if len(results) >= max_results:
            break
    return results


async def search_duckduckgo(query: str, max_results: int = 5) -> List[Dict[str, str]]:
    """DuckDuckGo HTML search; [] on any failure (blocked, timeout, layout change)."""
    async with _semaphore():
        try:
            async with httpx.AsyncClient(
                timeout=SEARCH_TIMEOUT_SECONDS,
                headers=_HEADERS,
                follow_redirects=True,
            ) as client:
                response = await client.get(DUCKDUCKGO_ENDPOINT, params={"q": query})
                response.raise_for_status()
                body = response.text
        except Exception as e:
            logger.warning(f"DuckDuckGo search failed for query {query!r}: {e}")
            return []

    titles: List[str] = []
    snippets: List[str] = []
    urls: List[str] = []
    for attrs, inner in _ANCHOR_RE.findall(body):
        if "result__a" in attrs.lower():
            href_match = re.search(r'href="([^"]+)"', attrs, re.IGNORECASE)
            url = _result_url(href_match.group(1)) if href_match else ""
            if not url:
                continue
            urls.append(url)
            titles.append(_clean_text(inner))
        elif "result__snippet" in attrs.lower():
            snippets.append(_clean_text(inner))

    results: List[Dict[str, str]] = []
    for index, url in enumerate(urls):
        if len(results) >= max_results:
            break
        results.append(
            {
                "title": titles[index] if index < len(titles) else "",
                "url": url,
                # a missing snippet keeps the result usable for GA extraction
                "snippet": snippets[index] if index < len(snippets) else "",
            }
        )
    return results


async def search_bing(query: str, max_results: int = 5) -> List[Dict[str, str]]:
    """Bing (cn.bing.com) HTML search; [] on any failure (blocked, timeout,
    layout change). Key-free and domestically reachable, so it is the
    workhorse of the chain before the dying DuckDuckGo fallback."""
    async with _semaphore():
        try:
            async with httpx.AsyncClient(
                timeout=SEARCH_TIMEOUT_SECONDS,
                headers=_BING_HEADERS,
                follow_redirects=True,
            ) as client:
                response = await client.get(BING_ENDPOINT, params={"q": query})
                response.raise_for_status()
                body = response.text
        except Exception as e:
            logger.warning(f"Bing search failed for query {query!r}: {e}")
            return []

    results: List[Dict[str, str]] = []
    for block in _BING_BLOCK_RE.split(body)[1:]:
        anchor = _FIRST_ANCHOR_RE.search(block)
        if not anchor:
            continue
        url = _bing_result_url(anchor.group(1))
        if not url:
            continue
        snippet_match = _FIRST_P_RE.search(block)
        results.append(
            {
                "title": _clean_text(anchor.group(2)),
                "url": url,
                # a missing snippet keeps the result usable for GA extraction
                "snippet": _clean_text(snippet_match.group(1)) if snippet_match else "",
            }
        )
        if len(results) >= max_results:
            break
    return results


async def web_search(query: str, max_results: int = 5) -> List[Dict[str, str]]:
    """Search the web for one query, best channel first: Tavily when
    configured, then the key-free Bing, then DuckDuckGo as the last resort.
    Returns a list of {title, url, snippet}; never raises — failures return
    [], with one summary warning once every channel came up empty."""
    query = str(query or "").strip()
    if not query:
        return []
    tavily_state = "未配置"
    if os.getenv("TAVILY_API_KEY", "").strip():
        tavily_state = "空"
        results = await search_tavily(query, max_results)
        if results:
            return results
    results = await search_bing(query, max_results)
    if results:
        return results
    results = await search_duckduckgo(query, max_results)
    if results:
        return results
    logger.warning(
        f"联网搜索全部通道不可用：tavily={tavily_state}, bing=空, ddg=空，本次核验无联网证据"
    )
    return []


def snippets_text(results: List[Dict[str, str]], max_chars: int = 2000) -> str:
    """Flatten search results into one plain-text block for downstream
    extraction (GA month parsing, concept definitions). The returned text is
    at most max_chars long including the newline separators."""
    lines: List[str] = []
    used = 0
    for result in results or []:
        piece = " ".join(
            part
            for part in (
                str(result.get("title") or ""),
                str(result.get("snippet") or ""),
            )
            if part
        )
        if not piece:
            continue
        budget = max_chars - used - (1 if lines else 0)
        if budget <= 0:
            break
        piece = piece[:budget]
        lines.append(piece)
        used += len(piece) + (1 if used else 0)
    return "\n".join(lines)


def tavily_configured() -> bool:
    return bool(os.getenv("TAVILY_API_KEY", "").strip())
