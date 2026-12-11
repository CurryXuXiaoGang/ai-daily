"""来源反查：从被回复的推送里的文章链接，定位它们所属的订阅源。"""

import re
from datetime import date, timedelta
from typing import Dict, List, Optional, Tuple

from src.storage import get_fetch_file, read_entries

_URL_RE = re.compile(r"https?://[^\s<>()\[\]\"']+")
_TRAILING_PUNCT = ".,;:!?*、，。）"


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
