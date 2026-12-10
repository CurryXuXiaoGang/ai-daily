"""订阅源的输入解析、feed 发现与验证、来源反查。"""

import re
from datetime import date, timedelta
from typing import Dict, List, Optional, Tuple, Union
from urllib.parse import urljoin, urlparse

import feedparser
from bs4 import BeautifulSoup

from src.fetcher import _fetch_aiohttp_content, _fetch_nitter_content, is_nitter_url
from src.storage import get_fetch_file, read_entries

X_HOSTS = {
    "x.com",
    "www.x.com",
    "twitter.com",
    "www.twitter.com",
    "mobile.twitter.com",
}
X_RESERVED = {
    "i", "home", "search", "explore", "hashtag", "intent", "share",
    "settings", "notifications", "messages",
}
FEED_TYPES = {
    "application/rss+xml",
    "application/atom+xml",
    "application/rdf+xml",
    "application/xml",
    "text/xml",
}
FALLBACK_PATHS = ("/feed", "/rss.xml", "/atom.xml", "/index.xml", "/feed.xml")
_HANDLE_RE = re.compile(r"^[A-Za-z0-9_]{1,15}$")
_URL_RE = re.compile(r"https?://[^\s<>()\[\]\"']+")
_TRAILING_PUNCT = ".,;:!?*、，。）"


def classify_input(text: str) -> Tuple[str, str]:
    value = (text or "").strip()
    if value.startswith("@"):
        handle = value[1:]
        if not _HANDLE_RE.match(handle):
            raise ValueError(f"不是合法的 X 账号: {value}")
        return "handle", handle
    parsed = urlparse(value)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("需要链接（http/https）或 @handle")
    if parsed.netloc.lower() in X_HOSTS:
        segments = [s for s in parsed.path.split("/") if s]
        if (
            not segments
            or segments[0].lower() in X_RESERVED
            or not _HANDLE_RE.match(segments[0])
        ):
            raise ValueError(f"无法从这个 X 链接识别账号: {value}")
        return "handle", segments[0]
    return "url", value


def to_xcancel_url(handle: str) -> str:
    return f"https://xcancel.com/{handle}/rss"


async def fetch_feed_text(url: str, timeout: int = 15) -> Union[str, bytes, None]:
    if is_nitter_url(url):
        return await _fetch_nitter_content(url, timeout)
    try:
        return await _fetch_aiohttp_content(url, timeout)
    except Exception as e:
        print(f"⚠️ 抓取失败 {url}: {e}")
        return None


def parse_feed(content) -> Optional[str]:
    """返回 feed 标题；None 表示内容不是合法 feed（空串表示合法但无标题）。"""
    if not content:
        return None
    feed = feedparser.parse(content)
    if not feed.get("version"):
        return None
    return (feed.feed.get("title") or "").strip()


async def discover_feed(url: str, timeout: int = 15) -> Optional[Tuple[str, str]]:
    content = await fetch_feed_text(url, timeout)
    if content is None:
        return None
    title = parse_feed(content)
    if title is not None:
        return url, title

    candidates: List[str] = []
    soup = BeautifulSoup(content, "html.parser")
    for link in soup.find_all("link", href=True):
        rels = link.get("rel") or []
        rels = [rels] if isinstance(rels, str) else rels
        if "alternate" in [r.lower() for r in rels] and (
            (link.get("type") or "").lower() in FEED_TYPES
        ):
            candidates.append(urljoin(url, link["href"]))
    parsed = urlparse(url)
    base = f"{parsed.scheme}://{parsed.netloc}"
    candidates.extend(base + path for path in FALLBACK_PATHS)

    seen = {url}
    for candidate in candidates:
        if candidate in seen:
            continue
        seen.add(candidate)
        body = await fetch_feed_text(candidate, timeout)
        if body is None:
            continue
        candidate_title = parse_feed(body)
        if candidate_title is not None:
            return candidate, candidate_title
    return None


def extract_links(text: Optional[str]) -> List[str]:
    return [u.rstrip(_TRAILING_PUNCT) for u in _URL_RE.findall(text or "")]


def lookup_sources_by_links(
    links: List[str], days: int, data_dir: str, today: date
) -> List[Dict]:
    wanted = set(links)
    found: Dict[Tuple[str, str], Dict] = {}
    for offset in range(days):
        day = today - timedelta(days=offset)
        for entry in read_entries(get_fetch_file(day, data_dir)):
            if entry.get("link") in wanted:
                key = (entry.get("source_url") or "", entry.get("source") or "")
                found[key] = {"source": key[1], "source_url": key[0]}
    return list(found.values())


def resolve_candidates(found: List[Dict], merged_sources: List[Dict]) -> List[Dict]:
    by_url = {s["xmlUrl"]: s for s in merged_sources}
    result: List[Dict] = []
    seen = set()
    for item in found:
        if item["source_url"]:
            matches = [by_url[item["source_url"]]] if item["source_url"] in by_url else []
        else:
            matches = [s for s in merged_sources if s.get("title") == item["source"]]
        for match in matches:
            if match["xmlUrl"] not in seen:
                seen.add(match["xmlUrl"])
                result.append(match)
    return result


def find_sources(query: str, merged_sources: List[Dict]) -> List[Dict]:
    needle = (query or "").strip().casefold()
    if not needle:
        return []
    exact = [
        s
        for s in merged_sources
        if s["xmlUrl"].casefold() == needle or s.get("title", "").casefold() == needle
    ]
    if exact:
        return exact
    return [
        s
        for s in merged_sources
        if needle in s["xmlUrl"].casefold() or needle in s.get("title", "").casefold()
    ]
