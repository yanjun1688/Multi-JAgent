"""Built-in web search and public URL reader with SSRF protection."""

from __future__ import annotations

import ipaddress
import re
from html.parser import HTMLParser
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

import httpx

_USER_AGENT = "Mozilla/5.0 (compatible; MultiJAgent/2.0; +https://github.com/multijagent)"


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._skip_depth = 0
        self._in_title = False
        self.title_parts: list[str] = []
        self.text_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        low = tag.lower()
        if low in {"script", "style", "noscript", "svg"}:
            self._skip_depth += 1
        elif low == "title":
            self._in_title = True
        elif low in {"p", "div", "br", "li", "h1", "h2", "h3", "h4", "tr"}:
            self.text_parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        low = tag.lower()
        if low in {"script", "style", "noscript", "svg"} and self._skip_depth > 0:
            self._skip_depth -= 1
        elif low == "title":
            self._in_title = False

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0:
            return
        if self._in_title:
            self.title_parts.append(data)
        self.text_parts.append(data)


class _DDGResultParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.results: list[dict[str, str]] = []
        self._in_link = False
        self._in_snippet = False
        self._cur_title: list[str] = []
        self._cur_url = ""
        self._cur_snippet: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        cls = attr_map.get("class") or ""
        if tag.lower() == "a" and "result__a" in cls:
            self._in_link = True
            self._cur_title = []
            self._cur_url = attr_map.get("href") or ""
        elif tag.lower() in {"a", "div", "span"} and "result__snippet" in cls:
            self._in_snippet = True
            self._cur_snippet = []

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "a" and self._in_link:
            self._in_link = False
            title = " ".join("".join(self._cur_title).split())
            url = _unwrap_ddg_url(self._cur_url)
            if title and url:
                self.results.append({"title": title, "url": url, "snippet": ""})
        elif self._in_snippet and tag.lower() in {"a", "div", "span"}:
            self._in_snippet = False
            snippet = " ".join("".join(self._cur_snippet).split())
            if self.results and snippet and not self.results[-1]["snippet"]:
                self.results[-1]["snippet"] = snippet

    def handle_data(self, data: str) -> None:
        if self._in_link:
            self._cur_title.append(data)
        elif self._in_snippet:
            self._cur_snippet.append(data)


def _unwrap_ddg_url(raw: str) -> str:
    if "uddg=" in raw:
        qs = parse_qs(urlparse(raw).query)
        if qs.get("uddg"):
            return unquote(qs["uddg"][0])
    if raw.startswith("//"):
        return "https:" + raw
    return raw


def _validate_public_url(url: str, *, allowed_domains: tuple[str, ...] = ()) -> str:
    raw = (url or "").strip()
    parsed = urlparse(raw)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("URL 必须以 http:// 或 https:// 开头")
    host = (parsed.hostname or "").strip().lower()
    if not host:
        raise ValueError("URL 缺少主机名")
    if host in {"localhost", "0.0.0.0", "::1"} or host.endswith(".local"):
        raise ValueError(f"出于安全限制，禁止访问内网或本地地址: {host}")
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            raise ValueError(f"出于安全限制，禁止访问内网 IP: {host}")
    except ValueError as exc:
        if "安全限制" in str(exc):
            raise
    if allowed_domains and not any(host == d or host.endswith("." + d) for d in allowed_domains):
        raise ValueError(f"域名 {host} 不在出站白名单 MULTIJ_ALLOWED_DOMAINS 内")
    return raw


def _html_to_text(html_str: str) -> tuple[str, str]:
    parser = _TextExtractor()
    parser.feed(html_str)
    parser.close()
    title = " ".join("".join(parser.title_parts).split())
    raw_text = "".join(parser.text_parts)
    lines = [" ".join(line.split()) for line in raw_text.splitlines()]
    cleaned = "\n".join(line for line in lines if line)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return title, cleaned


def fetch_url(
    url: str,
    *,
    max_chars: int = 16_000,
    timeout: float = 20.0,
    allowed_domains: tuple[str, ...] = (),
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    safe_url = _validate_public_url(url, allowed_domains=allowed_domains)
    owns = client is None
    http = client or httpx.Client(timeout=timeout, follow_redirects=True, headers={"User-Agent": _USER_AGENT})
    try:
        resp = http.get(safe_url)
        resp.raise_for_status()
        ctype = (resp.headers.get("content-type") or "").lower()
        body = resp.text
        if "html" in ctype or "<html" in body[:500].lower():
            title, text = _html_to_text(body)
        else:
            title, text = "", body
        truncated = len(text) > max_chars
        return {
            "ok": True,
            "url": str(resp.url),
            "status_code": resp.status_code,
            "title": title,
            "content": text[:max_chars],
            "truncated": truncated,
        }
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "url": safe_url, "error": f"{type(exc).__name__}: {exc}"}
    finally:
        if owns:
            http.close()


def web_search(
    query: str,
    *,
    max_results: int = 6,
    timeout: float = 15.0,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    clean_q = (query or "").strip()
    if not clean_q:
        raise ValueError("搜索关键词 query 不能为空")
    limit = max(1, min(int(max_results), 12))
    owns = client is None
    http = client or httpx.Client(timeout=timeout, follow_redirects=True, headers={"User-Agent": _USER_AGENT})
    try:
        resp = http.post("https://html.duckduckgo.com/html/", data={"q": clean_q})
        resp.raise_for_status()
        parser = _DDGResultParser()
        parser.feed(resp.text)
        parser.close()
        results = parser.results[:limit]
        return {"ok": True, "query": clean_q, "count": len(results), "results": results}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "query": clean_q, "error": f"{type(exc).__name__}: {exc}", "results": []}
    finally:
        if owns:
            http.close()
