"""Multi-engine web search and page reader.

Engines are independent and run in parallel with graceful failure:
  duckduckgo, wikipedia, mojeek, searx, ddg_instant, arxiv, github
"""
from __future__ import annotations

import concurrent.futures
import html
import json
import re
import urllib.parse
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from html.parser import HTMLParser

from . import http
from .sorting import tokens as _tokens


@dataclass
class SearchResult:
    title: str
    url: str
    snippet: str = ""
    engine: str = ""
    score: float = 0.0

    def to_dict(self) -> dict:
        return {
            "title": self.title, "url": self.url, "snippet": self.snippet,
            "engine": self.engine, "score": round(self.score, 3),
        }


@dataclass
class SearchResponse:
    query: str
    results: list[SearchResult] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    engines_used: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "query": self.query,
            "results": [r.to_dict() for r in self.results],
            "errors": self.errors,
            "engines_used": self.engines_used,
        }


ENGINE_TITLES = {
    "duckduckgo": "DuckDuckGo",
    "wikipedia": "Wikipedia",
    "mojeek": "Mojeek",
    "searx": "SearXNG",
    "ddg_instant": "DuckDuckGo Instant",
    "arxiv": "arXiv",
    "github": "GitHub",
}

STRIP_TAGS = re.compile(r"<[^>]+>")
PERSIAN_RE = re.compile(r"[\u0600-\u06FF]")


def _clean(text: str) -> str:
    text = html.unescape(STRIP_TAGS.sub(" ", text or ""))
    return re.sub(r"\s+", " ", text).strip()


def _unwrap_ddg(url: str) -> str:
    url = html.unescape(url or "")
    if url.startswith("//"):
        url = "https:" + url
    if "duckduckgo.com/l/" in url:
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        if qs.get("uddg"):
            return urllib.parse.unquote(qs["uddg"][0])
    return url


def search_duckduckgo(query: str, limit: int = 8, timeout: float = 10) -> list[SearchResult]:
    resp = http.request(
        "POST", "https://html.duckduckgo.com/html/",
        form={"q": query}, timeout=timeout,
        headers={"Referer": "https://html.duckduckgo.com/"},
    )
    page = resp.text
    blocks = re.split(r'<div class="result\b', page)[1:]
    out: list[SearchResult] = []
    for block in blocks:
        m = re.search(r'<a[^>]*class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', block, re.S)
        if not m:
            continue
        url = _unwrap_ddg(m.group(1))
        title = _clean(m.group(2))
        sm = re.search(r'class="result__snippet"[^>]*>(.*?)</(?:a|div|span)>', block, re.S)
        snippet = _clean(sm.group(1)) if sm else ""
        if url.startswith("http") and title:
            out.append(SearchResult(title, url, snippet, "duckduckgo"))
        if len(out) >= limit:
            break
    return out


def search_wikipedia(query: str, limit: int = 5, timeout: float = 10) -> list[SearchResult]:
    lang = "fa" if PERSIAN_RE.search(query) else "en"
    params = urllib.parse.urlencode({
        "action": "query", "list": "search", "srsearch": query, "format": "json",
        "srlimit": limit, "utf8": 1,
    })
    data = http.get_json(
        f"https://{lang}.wikipedia.org/w/api.php?{params}", timeout=timeout,
        headers={"User-Agent": "Zuzo-Agent/1.0 (search; https://github.com/Mohammad-amin-sabouhi/Zuzo-Agent)"},
    )
    out = []
    for item in (data.get("query", {}) or {}).get("search", []) or []:
        title = item.get("title", "")
        if not title:
            continue
        url = f"https://{lang}.wikipedia.org/wiki/" + urllib.parse.quote(title.replace(" ", "_"))
        out.append(SearchResult(title, url, _clean(item.get("snippet", "")), "wikipedia"))
    return out


def search_mojeek(query: str, limit: int = 8, timeout: float = 10) -> list[SearchResult]:
    params = urllib.parse.urlencode({"q": query})
    resp = http.request("GET", f"https://www.mojeek.com/search?{params}", timeout=timeout)
    page = resp.text
    out: list[SearchResult] = []
    for m in re.finditer(r'<a[^>]*class="ob"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', page, re.S):
        url = html.unescape(m.group(1))
        title = _clean(m.group(2))
        if not url.startswith("http") or not title:
            continue
        tail = page[m.end():m.end() + 900]
        sm = re.search(r'<p class="s">(.*?)</p>', tail, re.S)
        snippet = _clean(sm.group(1)) if sm else ""
        out.append(SearchResult(title, url, snippet, "mojeek"))
        if len(out) >= limit:
            break
    return out


def search_searx(query: str, limit: int = 8, timeout: float = 8) -> list[SearchResult]:
    instances = [
        "https://searx.be",
        "https://search.inetol.net",
        "https://priv.au",
        "https://searx.tiekoetter.com",
    ]
    last_err: Exception | None = None
    for base in instances:
        try:
            params = urllib.parse.urlencode({"q": query, "format": "json", "language": "auto"})
            data = http.get_json(f"{base}/search?{params}", timeout=timeout)
            out = []
            for item in (data.get("results") or [])[:limit]:
                url = item.get("url") or ""
                title = item.get("title") or ""
                if url.startswith("http") and title:
                    out.append(SearchResult(title, url, item.get("content") or "", "searx"))
            if out:
                return out
        except Exception as exc:  # try next instance
            last_err = exc
            continue
    if last_err:
        raise last_err
    return []


def search_ddg_instant(query: str, limit: int = 5, timeout: float = 8) -> list[SearchResult]:
    params = urllib.parse.urlencode({"q": query, "format": "json", "no_html": 1, "skip_disambig": 1})
    data = http.get_json(f"https://api.duckduckgo.com/?{params}", timeout=timeout)
    out: list[SearchResult] = []
    if data.get("AbstractText"):
        url = data.get("AbstractURL") or f"https://duckduckgo.com/?q={urllib.parse.quote(query)}"
        out.append(SearchResult(data.get("Heading") or query, url, data["AbstractText"], "ddg_instant"))
    for topic in data.get("RelatedTopics") or []:
        if isinstance(topic, dict) and topic.get("Text") and topic.get("FirstURL"):
            out.append(SearchResult(topic["Text"][:80], topic["FirstURL"], topic["Text"], "ddg_instant"))
        if len(out) >= limit:
            break
    return out


def search_arxiv(query: str, limit: int = 5, timeout: float = 10) -> list[SearchResult]:
    params = urllib.parse.urlencode({"search_query": f"all:{query}", "start": 0, "max_results": limit})
    resp = http.request("GET", f"https://export.arxiv.org/api/query?{params}", timeout=timeout)
    root = ET.fromstring(resp.body)
    ns = {"a": "http://www.w3.org/2005/Atom"}
    out = []
    for entry in root.findall("a:entry", ns):
        title = _clean(entry.findtext("a:title", default="", namespaces=ns))
        url = entry.findtext("a:id", default="", namespaces=ns)
        summary = _clean(entry.findtext("a:summary", default="", namespaces=ns))
        if title and url:
            out.append(SearchResult(title, url, summary, "arxiv"))
    return out


def search_github(query: str, limit: int = 5, timeout: float = 10) -> list[SearchResult]:
    params = urllib.parse.urlencode({"q": query, "per_page": limit})
    data = http.get_json(
        f"https://api.github.com/search/repositories?{params}", timeout=timeout,
        headers={"Accept": "application/vnd.github+json", "User-Agent": "Zuzo-Agent"},
    )
    out = []
    for item in (data.get("items") or [])[:limit]:
        out.append(SearchResult(
            item.get("full_name", ""), item.get("html_url", ""),
            (item.get("description") or "") + f" ⭐ {item.get('stargazers_count', 0)}", "github",
        ))
    return out


ENGINES = {
    "duckduckgo": search_duckduckgo,
    "wikipedia": search_wikipedia,
    "mojeek": search_mojeek,
    "searx": search_searx,
    "ddg_instant": search_ddg_instant,
    "arxiv": search_arxiv,
    "github": search_github,
}


def _norm_url(url: str) -> str:
    p = urllib.parse.urlparse(url)
    host = p.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    path = p.path.rstrip("/")
    return f"{host}{path}?{p.query}" if p.query else f"{host}{path}"


def web_search(
    query: str,
    engines: list[str] | None = None,
    max_results: int = 8,
    timeout: float = 10,
) -> SearchResponse:
    query = (query or "").strip()
    response = SearchResponse(query=query)
    if not query:
        response.errors.append("پرسش جستجو خالی است")
        return response
    engines = engines or ["duckduckgo", "wikipedia", "mojeek"]
    engines = [e for e in engines if e in ENGINES]
    if not engines:
        response.errors.append("هیچ موتور جستجوی معتبری انتخاب نشده است")
        return response

    raw: list[SearchResult] = []
    errors: list[str] = []

    def run_engine(name: str):
        try:
            return name, ENGINES[name](query, max_results, timeout), None
        except Exception as exc:
            return name, [], exc

    with concurrent.futures.ThreadPoolExecutor(max_workers=min(6, len(engines))) as pool:
        futures = [pool.submit(run_engine, name) for name in engines]
        for fut in concurrent.futures.as_completed(futures):
            try:
                name, results, err = fut.result(timeout=timeout + 5)
            except Exception as exc:
                errors.append(f"{exc}")
                continue
            if err is not None:
                errors.append(f"{ENGINE_TITLES.get(name, name)}: {str(err)[:140]}")
            elif results:
                response.engines_used.append(name)
                for rank, item in enumerate(results):
                    item.score = (10 - min(rank, 9)) * (1.2 if name == "wikipedia" else 1.0)
                    raw.append(item)
            else:
                errors.append(f"{ENGINE_TITLES.get(name, name)}: نتیجه‌ای برنگشت")

    # Merge, dedupe and rank
    q_tokens = set(_tokens(query))
    merged: dict[str, SearchResult] = {}
    for item in raw:
        key = _norm_url(item.url)
        overlap = len(q_tokens & set(_tokens(item.title + " " + item.snippet)))
        item.score += overlap * 1.5
        if key not in merged:
            merged[key] = item
        else:
            existing = merged[key]
            existing.score += 1.0
            if len(item.snippet) > len(existing.snippet):
                existing.snippet = item.snippet
            if item.engine not in existing.engine:
                existing.engine = existing.engine + "+" + item.engine
    ranked = sorted(merged.values(), key=lambda r: (-r.score, r.engine))
    response.results = ranked[:max_results]
    response.errors = errors
    return response


class _TextExtractor(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "head", "template", "iframe", "canvas"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.title_parts: list[str] = []
        self._skip_depth = 0
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in self.SKIP:
            self._skip_depth += 1
        if tag == "title":
            self._in_title = True
        if tag in ("p", "br", "div", "li", "h1", "h2", "h3", "h4", "tr", "article", "section"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in self.SKIP and self._skip_depth > 0:
            self._skip_depth -= 1
        if tag == "title":
            self._in_title = False
        if tag in ("p", "div", "li", "h1", "h2", "h3", "h4", "tr"):
            self.parts.append("\n")

    def handle_data(self, data):
        if self._in_title:
            self.title_parts.append(data)
            return
        if self._skip_depth > 0:
            return
        text = re.sub(r"[ \t]+", " ", data)
        if text.strip():
            self.parts.append(text)

    def text(self) -> str:
        raw = "".join(self.parts)
        lines = [re.sub(r"\s+", " ", ln).strip() for ln in raw.splitlines()]
        return "\n".join(ln for ln in lines if ln)


def fetch_url(url: str, max_chars: int = 6000, timeout: float = 20) -> dict:
    ok, reason = http.is_public_url(url)
    if not ok:
        raise ValueError(f"آدرس مجاز نیست: {reason}")
    resp = http.request("GET", url, timeout=timeout, max_bytes=2 * 1024 * 1024)
    ctype = resp.headers.get("content-type", "")
    if "json" in ctype or "xml" in ctype or "text/plain" in ctype:
        text = resp.text.strip()
        title = url
    else:
        parser = _TextExtractor()
        try:
            parser.feed(resp.text)
        except Exception:
            pass
        title = re.sub(r"\s+", " ", "".join(parser.title_parts)).strip() or url
        text = parser.text()
    if not text:
        text = resp.text
    return {"url": resp.url or url, "title": title, "text": text[:max_chars], "length": len(text)}


def format_results(resp: SearchResponse, max_results: int = 8) -> str:
    if not resp.results:
        err = ("; ".join(resp.errors[:3])) if resp.errors else "نتیجه‌ای پیدا نشد"
        return f"🔍 جستجو برای «{resp.query}» نتیجه‌ای نداشت.\n⚠️ {err}"
    lines = [f"🔍 نتایج جستجو برای «{resp.query}» ({len(resp.results[:max_results])} نتیجه):", ""]
    for i, r in enumerate(resp.results[:max_results], 1):
        lines.append(f"{i}. {r.title}")
        lines.append(f"   🔗 {r.url}")
        if r.snippet:
            lines.append(f"   📄 {r.snippet[:280]}")
        lines.append(f"   ⚙️ {r.engine}")
        lines.append("")
    if resp.errors:
        lines.append("⚠️ بعضی موتورها پاسخ ندادند: " + "; ".join(resp.errors[:3]))
    return "\n".join(lines).strip()


def engine_list_text() -> str:
    return "\n".join(f"• {k} — {v}" for k, v in ENGINE_TITLES.items())
