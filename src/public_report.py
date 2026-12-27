"""公开版早报：内容处理、写公开对象、撤下与重新公开（docs/specs/005-public-morning-report.md）。

内容处理是纯函数，不联网。公开前没有人审，拿不准时一律少发。
对象格式以读取方仓库的 docs/contracts/daily-digest.md 为准。
"""

import json
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from src import state_sync
from src.feedback.preferences import DEFAULT_PREFERENCES_DIR, scan_preferences

DAILY_PREFIX = "public/daily/"
INDEX_KEY = DAILY_PREFIX + "index.json"
# 撤下记号放在 public/ 之外，匿名读者访问不到
MARKER_PREFIX = "takedown/daily/"
DAY_MAX_AGE = 300
INDEX_MAX_AGE = 60
# 日期固定按 Asia/Shanghai（没有夏令时），不跟 schedule.timezone_hours 走
SHANGHAI = timezone(timedelta(hours=8))

SECTION_KEYS = ("rss", "github", "hackernews", "insights")

# 拦截页特征（小写）。长度上限是为了不误伤讨论验证码的正经文章
BLOCKED_PAGE_MARKERS = (
    "enable javascript",
    "javascript is not available",
    "javascript is disabled",
    "verify you are human",
    "checking your browser",
    "just a moment",
    "are you a robot",
    "captcha",
    "access denied",
    "target url returned error",
)
BLOCKED_PAGE_MAX_CHARS = 3000

COMMON_WORDS = ("top_comments", "link_content", "跳过说明")
HN_WORDS = ("数据说明", "本批", "本次输入", "输入未", "输入中")

GITHUB_FIELDS = ("语言/许可", "总 Stars", "仓库", "项目定位", "核心功能", "技术亮点")

_HEADING = re.compile(r"^(#{1,6})\s")
_BOLD_LINE = re.compile(r"^\*\*[^*]+\*\*\s*[:：]?\s*$")
_LIST_ITEM = re.compile(r"^(\s*)(?:[-*+]|\d+\.)\s")
_SEPARATOR = re.compile(r"^(?:-{3,}|\*{3,}|_{3,})\s*$")
_SCORE_LINE = re.compile(r"^\d[\d,]*\s*pts\b")
_ITEM_ID = re.compile(r"item\?id=(\d+)")


def build_public_sections(
    sections: Dict[str, str],
    stories: Sequence[Dict],
    preferences: Sequence[str],
) -> Tuple[Dict[str, str], Dict[str, int]]:
    """返回 (非空的公开版段落, 每条规则删改了几处)。

    sections 是四段原始 Markdown；stories 是 HN 每条的 enrich 结果；
    preferences 是偏好段落原文。
    """
    counts: Counter = Counter()
    words = COMMON_WORDS + tuple(p.strip() for p in preferences if p.strip())

    public: Dict[str, str] = {}
    for key in SECTION_KEYS:
        text = _strip_front_matter(sections.get(key) or "")
        text = re.sub(r"<!--.*?(?:-->|\Z)", "", text, flags=re.DOTALL)
        if key == "hackernews":
            text = _clean_hackernews(text, list(stories), counts)
        elif key == "github":
            text = _clean_github(text, counts)
        section_words = words + HN_WORDS if key == "hackernews" else words
        text = _drop_words(text, section_words, counts)
        text = _finish(text)
        if text:
            public[key] = text
    return public, dict(counts)


def _strip_front_matter(text: str) -> str:
    return re.sub(r"\A\s*---\n.*?\n---[ \t]*(?:\n|\Z)", "", text, flags=re.DOTALL)


def _finish(text: str) -> str:
    """去掉第一个 `## ` 标题，收掉多余空行。"""
    text = re.sub(r"^## .*(?:\n|\Z)", "", text, count=1, flags=re.MULTILINE)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


# ---- Hacker News ----


def _clean_hackernews(text: str, stories: List[Dict], counts: Counter) -> str:
    lines = text.split("\n")
    starts = [i for i, line in enumerate(lines) if line.startswith("### ")]
    if not starts:
        return ""
    preamble = lines[: starts[0]]
    if any(line.strip() and not line.startswith("## ") for line in preamble):
        counts["hn_preamble"] += 1

    blocks = [lines[a:b] for a, b in zip(starts, starts[1:] + [len(lines)])]
    matched = _match_stories(blocks, stories)
    return "\n\n".join(
        _clean_story(block, matched.get(i), counts) for i, block in enumerate(blocks)
    )


def _match_stories(blocks: List[List[str]], stories: List[Dict]) -> Dict[int, Dict]:
    """依次按 item id、原文链接、标题对号；两边都唯一才算对上。"""
    matched: Dict[int, int] = {}
    for is_same in (_same_id, _same_url, _same_title):
        candidates = {
            b: [
                s
                for s, story in enumerate(stories)
                if s not in matched.values() and is_same(block, story)
            ]
            for b, block in enumerate(blocks)
            if b not in matched
        }
        claims = Counter(s for found in candidates.values() for s in found)
        for b, found in candidates.items():
            if len(found) == 1 and claims[found[0]] == 1:
                matched[b] = found[0]
    return {b: stories[s] for b, s in matched.items()}


def _first(block: List[str], test: Callable[[str], object]) -> Optional[str]:
    return next((line for line in block if test(line)), None)


def _link_line(block: List[str]) -> Optional[str]:
    return _first(block, lambda line: line.startswith("🔗"))


def _score_line(block: List[str]) -> Optional[str]:
    return _first(block, _SCORE_LINE.match)


def _same_id(block: List[str], story: Dict) -> bool:
    lines = f"{_score_line(block) or ''}\n{_link_line(block) or ''}"
    return str(story.get("id")) in _ITEM_ID.findall(lines)


def _same_url(block: List[str], story: Dict) -> bool:
    link_line = _link_line(block)
    if link_line:
        found = re.search(r"\[原文\]\((\S+?)\)(?:\s|$)", link_line)
    else:
        found = re.search(r"\]\((\S+?)\)\s*$", _score_line(block) or "")
    url = (story.get("url") or "").rstrip("/")
    return bool(found and url) and found.group(1).rstrip("/") == url


def _same_title(block: List[str], story: Dict) -> bool:
    return block[0][4:].strip() == (story.get("title") or "").strip()


def _has_content(story: Dict) -> bool:
    content = story.get("link_content") or ""
    if not content.strip():
        return False
    if len(content) > BLOCKED_PAGE_MAX_CHARS:
        return True
    lowered = content.lower()
    return not any(marker in lowered for marker in BLOCKED_PAGE_MARKERS)


def _clean_story(block: List[str], story: Optional[Dict], counts: Counter) -> str:
    # 对不上号的按「有正文、没评论」处理
    has_comments = bool(story and story.get("top_comments"))
    has_content = _has_content(story) if story else True

    if has_comments and has_content:
        return "\n".join(block).strip()
    if not has_comments and not has_content:
        counts["hn_rewritten"] += 1
        return (
            f"### {story.get('title', '')}\n\n"
            f"{story.get('points', 0)} pts · {story.get('comments', 0)} comments\n\n"
            f"🔗 [原文]({story.get('url', '')}) · "
            f"[HN 讨论页]({story.get('comments_url', '')})"
        )

    # 保留清单：不在清单上的一律去掉
    if has_comments:
        counts["hn_no_content"] += 1
        section = _subsection(block, "讨论总结")
    else:
        counts["hn_no_comments"] += 1
        section = _drop_hn_focus(_subsection(block, "内容总结"))
    parts = [block[0], _score_line(block), "\n".join(section).strip(), _link_line(block)]
    return "\n\n".join(p for p in parts if p)


def _subsection(block: List[str], name: str) -> List[str]:
    """从带 name 的加粗小节标题起，到下一个小节标题、链接行或分隔线为止。"""
    out: List[str] = []
    for line in block[1:]:
        if out:
            if (
                _BOLD_LINE.match(line)
                or _HEADING.match(line)
                or _SEPARATOR.match(line)
                or line.startswith(("🔗", ">"))
            ):
                break
            out.append(line)
        elif _BOLD_LINE.match(line) and name in line:
            out.append(line)
    return out


def _drop_hn_focus(lines: List[str]) -> List[str]:
    """去掉「HN 关注点」列表项及其子项。"""
    out: List[str] = []
    skip_indent: Optional[int] = None
    for line in lines:
        indent = len(line) - len(line.lstrip())
        if skip_indent is not None:
            if not line.strip() or indent > skip_indent:
                continue
            skip_indent = None
        item = _LIST_ITEM.match(line)
        if item and re.match(r"\**HN\s*关注点", line[item.end() :]):
            skip_indent = len(item.group(1))
            continue
        out.append(line)
    return out


# ---- GitHub ----


def _clean_github(text: str, counts: Counter) -> str:
    """去掉最后一个项目之后的内容（跳过说明等）。一个项目都没有时整段为空。"""
    lines = text.split("\n")
    starts = [i for i, line in enumerate(lines) if line.startswith("### ")]
    if not starts:
        return ""
    last = starts[-1]
    cut = next(
        (i for i in range(last + 1, len(lines)) if _SEPARATOR.match(lines[i])),
        None,
    )
    if cut is None:
        cut = _end_of_project(lines, last)
    if any(line.strip() and not _SEPARATOR.match(line) for line in lines[cut:]):
        counts["github_tail"] += 1
    return "\n".join(lines[:cut]).rstrip()


def _end_of_project(lines: List[str], start: int) -> int:
    """没有分隔线时：第一个不属于项目模板字段的段落的行号。"""
    label_only = False  # 上一段只有字段名时，下一段是它的内容
    i = start + 1
    while i < len(lines):
        if not lines[i].strip():
            i += 1
            continue
        end = i
        while end < len(lines) and lines[end].strip():
            if lines[end].startswith("**") and not _is_field(lines[end]):
                return end
            end += 1
        if not (_is_field(lines[i]) or label_only):
            return i
        label_only = end - i == 1 and bool(_BOLD_LINE.match(lines[i].rstrip()))
        i = end
    return len(lines)


def _is_field(line: str) -> bool:
    return line.startswith(tuple(f"**{name}" for name in GITHUB_FIELDS))


# ---- 词表 ----


def _split_units(text: str) -> List[Tuple[str, List[str]]]:
    """拆成删除单位：标题、小节标题、列表项（不含子项）、引用块、段落、空行。"""
    units: List[Tuple[str, List[str]]] = []
    for line in text.split("\n"):
        if not line.strip():
            kind = "blank"
        elif _HEADING.match(line):
            kind = "heading"
        elif _BOLD_LINE.match(line):
            kind = "label"
        elif _SEPARATOR.match(line):
            kind = "separator"
        elif _LIST_ITEM.match(line):
            kind = "item"
        elif line.startswith("🔗"):
            kind = "link"
        elif line.lstrip().startswith(">"):
            kind = "quote"
        else:
            kind = "para"
        previous = units[-1][0] if units else None
        if (kind == previous and kind in ("quote", "para")) or (
            kind == "para" and previous == "item"
        ):
            units[-1][1].append(line)
        else:
            units.append((kind, [line]))
    return units


def _drop_words(text: str, words: Sequence[str], counts: Counter) -> str:
    """命中词表的段落、列表项（含子项）、引用块整块删；删空的小节标题一并删。"""
    lowered = [w.lower() for w in words]
    units = _split_units(text)
    dropped = set()
    for i, (kind, lines) in enumerate(units):
        if i in dropped or kind in ("blank", "heading", "separator"):
            continue
        body = "\n".join(lines).lower()
        if not any(w in body for w in lowered):
            continue
        counts["word_list"] += 1
        dropped.add(i)
        if kind == "item":
            indent = len(_LIST_ITEM.match(lines[0]).group(1))
            for j in range(i + 1, len(units)):
                child_kind, child_lines = units[j]
                child = child_lines[0]
                if child_kind == "blank":
                    continue
                if len(child) - len(child.lstrip()) <= indent:
                    break
                dropped.add(j)

    # 从后往前，子标题先处理：只删「原来有内容、现在删光了」的标题
    for i in range(len(units) - 1, -1, -1):
        rank = _rank(units[i])
        if rank is None or i in dropped:
            continue
        body = []
        for j in range(i + 1, len(units)):
            other = _rank(units[j])
            # 链接行属于整条新闻，不算小节标题下的内容
            if (
                (other is not None and other <= rank)
                or units[j][0] == "separator"
                or (units[i][0] == "label" and units[j][0] == "link")
            ):
                break
            if units[j][0] != "blank":
                body.append(j)
        if body and all(j in dropped for j in body):
            dropped.add(i)

    return "\n".join(
        line for i, (_, lines) in enumerate(units) if i not in dropped for line in lines
    )


def _rank(unit: Tuple[str, List[str]]) -> Optional[int]:
    """标题层级；加粗小节标题排在所有 `#` 标题之下。"""
    kind, lines = unit
    if kind == "heading":
        return len(_HEADING.match(lines[0]).group(1))
    return 7 if kind == "label" else None


# ---- 发布 ----


def publish_morning_report(
    config: Dict, sections: Dict[str, str], stories: Sequence[Dict], now: datetime
) -> None:
    """把早报的公开版写进状态桶。开关关着或没有 STATE_BUCKET 时什么都不做。

    失败抛异常，由调用方转成异常通知。
    """
    if config.get("public_report", {}).get("enabled") is not True:
        return
    bucket = state_sync.state_bucket()
    if not bucket:
        print("ℹ️ 公开版: 未设置 STATE_BUCKET，跳过发布")
        return

    date = now.astimezone(SHANGHAI).date().isoformat()
    client = state_sync._client()
    # 查询失败会抛异常：不确定有没有撤下记号时不发布
    if _exists(client, bucket, _marker_key(date)):
        print(f"ℹ️ 公开版: {date} 已撤下，不发布（解除用 scripts/public_report.py republish）")
        return

    public, counts = build_public_sections(sections, stories, _preference_texts(config))
    print(
        "🧹 公开版删改: "
        + (", ".join(f"{rule}={n}" for rule, n in sorted(counts.items())) or "无")
    )
    if not public:
        raise RuntimeError("处理后四段全空，未写任何公开对象")

    day = {
        "version": 1,
        "date": date,
        "publishedAt": datetime.now(SHANGHAI).isoformat(timespec="seconds"),
        "sections": public,
    }
    _put_json(client, bucket, _day_key(date), _encode(day), DAY_MAX_AGE)
    rewrite_index(client, bucket)
    print(f"🌐 公开版已写入 {_day_key(date)}")


def _preference_texts(config: Dict) -> List[str]:
    """偏好段落原文。有读不了的偏好段落就抛异常：词表缺了原文时不能发布。"""
    root = config.get("feedback", {}).get("preferences_dir", DEFAULT_PREFERENCES_DIR)
    items, errors = scan_preferences(Path(root))
    broken = [e for e in errors if e.startswith("prefs/")]
    if broken:
        raise RuntimeError(f"偏好加载失败: {broken[0]}")
    return [p.get("text", "") for p in items["pref"]]


# ---- 撤下与重新公开 ----


def takedown(client, bucket: str, date: str) -> None:
    """先留记号（内容是撤下前的日文件），再删日文件、重写索引。可重复执行。"""
    current = _read(client, bucket, _day_key(date))
    marker = _marker_key(date)
    # 当天没发布时写空记号；已有非空记号时不能被空的盖掉
    if current is not None or not _read(client, bucket, marker):
        client.put_object(Bucket=bucket, Key=marker, Body=current or b"")
    client.delete_object(Bucket=bucket, Key=_day_key(date))
    rewrite_index(client, bucket)


def republish(client, bucket: str, date: str) -> None:
    """写回记号里的日文件、重写索引、删记号。可重复执行。"""
    original = _read(client, bucket, _marker_key(date))
    if original:
        _put_json(client, bucket, _day_key(date), original, DAY_MAX_AGE)
    rewrite_index(client, bucket)
    client.delete_object(Bucket=bucket, Key=_marker_key(date))


# ---- S3 ----


def rewrite_index(client, bucket: str) -> None:
    """按实有的日文件重写索引，不在旧列表上追加。"""
    names = (
        obj["Key"][len(DAILY_PREFIX) :]
        for obj in state_sync._list(client, bucket, DAILY_PREFIX)
    )
    dates = sorted(
        (n[:-5] for n in names if re.fullmatch(r"\d{4}-\d{2}-\d{2}\.json", n)),
        reverse=True,
    )
    body = _encode({"version": 1, "dates": dates})
    _put_json(client, bucket, INDEX_KEY, body, INDEX_MAX_AGE)


def _day_key(date: str) -> str:
    return f"{DAILY_PREFIX}{date}.json"


def _marker_key(date: str) -> str:
    return f"{MARKER_PREFIX}{date}.json"


def _encode(data: Dict) -> bytes:
    return json.dumps(data, ensure_ascii=False).encode("utf-8")


def _put_json(client, bucket: str, key: str, body: bytes, max_age: int) -> None:
    client.put_object(
        Bucket=bucket,
        Key=key,
        Body=body,
        ContentType="application/json; charset=utf-8",
        CacheControl=f"max-age={max_age}",
    )


def _exists(client, bucket: str, key: str) -> bool:
    return any(o["Key"] == key for o in state_sync._list(client, bucket, key))


def _read(client, bucket: str, key: str) -> Optional[bytes]:
    from botocore.exceptions import ClientError

    try:
        return client.get_object(Bucket=bucket, Key=key)["Body"].read()
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") in ("NoSuchKey", "404"):
            return None
        raise
