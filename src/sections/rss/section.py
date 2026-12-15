"""RSS 板块:收集待推送条目(collect_entries_for_push),再用 compose_digest 汇总

迁移自 src/main.py::run_push_job 中 RSS digest 部分,行为保持一致。
"""

import re
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple

from src.config import get_timezone
from src.feedback.apply import (
    adjust_scores,
    load_feedback_preferences,
    render_preferences,
)
from src.first_party import (
    get_first_party_file,
    load_first_party_sources,
    mark_first_party,
)
from src.llm import compose_digest, parse_digest_with_metadata
from src.storage import (
    extract_push_time,
    get_fetch_file,
    get_last_push_file,
    load_recent_push_content,
    parse_time_to_local,
    read_entries,
)


OTHER_HEADING_RE = re.compile(r"(?:#{1,6}\s*)?\*{0,2}其他值得看\*{0,2}")
ONE_LINER_RE = re.compile(r"[-*]\s")


def split_digest_events(rss_md: str) -> Tuple[List[Tuple[str, str]], List[str]]:
    """切出 RSS 板块里的事件：([(详写事件的标题, 整段原文)], [一行事件的整行])

    详写事件以 `### ` 标题开头；`其他值得看` 之后以 `- ` 开头的行是一行事件。
    """
    detailed: List[Tuple[str, List[str]]] = []
    one_liners: List[str] = []
    in_other = False
    for line in rss_md.splitlines():
        stripped = line.strip()
        if OTHER_HEADING_RE.fullmatch(stripped):
            in_other = True
        elif stripped.startswith("### "):
            detailed.append((stripped[4:].strip(), [line]))
            in_other = False
        elif in_other:
            if ONE_LINER_RE.match(stripped):
                one_liners.append(stripped)
        elif detailed:
            detailed[-1][1].append(line)
    return [(title, "\n".join(lines)) for title, lines in detailed], one_liners


def count_events(rss_md: str) -> int:
    """事件总数：详写的事件，加上"其他值得看"下一行一个的事件"""
    detailed, one_liners = split_digest_events(rss_md)
    return len(detailed) + len(one_liners)


def collect_entries_for_push(
    last_push_time: Optional[datetime],
    context_days: int = 2,
    min_score: int = 60,
    data_dir: str = "news-data",
    rules: Optional[List[Dict]] = None,
    hot_threshold: int = 90,
    now: Optional[datetime] = None,
) -> tuple[List[Dict], List[Dict]]:
    """
    收集推送所需的条目，返回 (待推送条目, 上下文条目)

    逻辑：
    1. 获取 context_days 天内的所有条目
    2. 按 min_score 过滤
    3. push_time = max(last_push_time, now - 24h)
    4. 晚于 push_time 的 → 待推送条目
    5. 早于 push_time 的 → 上下文条目（用于LLM去重参考）
    """
    now = now or datetime.now(get_timezone())

    # 获取 context_days 天的所有条目
    all_entries = []
    today = now.date()
    for i in range(context_days):
        d = today - timedelta(days=i)
        fetch_file = get_fetch_file(d, data_dir)
        for entry in read_entries(fetch_file):
            all_entries.append(entry)

    print(
        f"📋 收集总条目: {len(all_entries)} 条 , context_days: {context_days}, min_score:{min_score}"
    )

    # 按用户反馈规则调分（读时视图，不改写磁盘上的原始分）
    all_entries = adjust_scores(all_entries, rules, hot_threshold)

    # 按 min_score 过滤
    qualified_entries = [e for e in all_entries if (e.get("score") or 0) >= min_score]
    print(f"📋 过滤后条目: {len(qualified_entries)} 条 ")

    # 计算推送时间边界：max(last_push_time, now - 24h)
    past_24h = now - timedelta(hours=24)
    push_cutoff = (
        last_push_time if last_push_time and last_push_time > past_24h else past_24h
    )

    print(f"推送时间边界: {push_cutoff.strftime('%Y-%m-%d %H:%M:%S')}")

    # 分割条目
    to_push = []
    context = []
    # context 只供 LLM 做去重/历史参考,不需要 content/link/fetched_at 等大字段
    CONTEXT_FIELDS = ("title", "source", "score", "summary", "tags", "published")

    for entry in qualified_entries:
        entry_time = parse_time_to_local(entry.get("fetched_at", ""))
        if entry_time and entry_time > push_cutoff:
            to_push.append(entry)
        else:
            context.append({k: entry.get(k) for k in CONTEXT_FIELDS})

    # 上下文按分数排序，取前50
    context = sorted(context, key=lambda x: x.get("score", 0), reverse=True)[:50]

    return to_push, context


async def run_rss_section(
    config: Dict, now: Optional[datetime] = None, data_dir: str = "news-data"
) -> Tuple[str, Optional[Dict], Optional[str]]:
    """生成 RSS digest markdown 段(不含 sentinel)。

    返回:
        (markdown_body, metadata, error)
        - 无新内容时返回 ("", None, None)
        - compose_digest 失败时返回 ("", None, error_message)
        - metadata 字段:title / lead / highlights / profile=default / date
          早报场景下调用方可丢弃 metadata(由 insights 段覆盖)
    """
    last_push_file = get_last_push_file(data_dir)
    last_push_time = extract_push_time(last_push_file) if last_push_file else None

    min_score = config["filter"]["min_score"]
    context_days = config["filter"]["context_days"]

    preferences = load_feedback_preferences(config)
    to_push, context = collect_entries_for_push(
        last_push_time=last_push_time,
        context_days=context_days,
        min_score=min_score,
        data_dir=data_dir,
        rules=preferences.score_rules,
        hot_threshold=config["filter"]["hot_threshold"],
        now=now,
    )

    if not to_push:
        print("ℹ️ RSS: 无新消息")
        return "", None, None

    push_context_days = config["filter"].get("push_context_days", 5)
    recent = load_recent_push_content(push_context_days, data_dir=data_dir, now=now)
    to_push = mark_first_party(
        to_push, load_first_party_sources(get_first_party_file(config))
    )

    try:
        raw = await compose_digest(
            to_push,
            context,
            config["llm"],
            recent_push_context=recent,
            user_preferences=render_preferences(preferences),
        )
    except Exception as e:
        msg = f"compose_digest 失败: {e}"
        print(f"⚠️ RSS: {msg}")
        return "", None, msg

    date_str = (now or datetime.now()).strftime("%Y-%m-%d")
    body, metadata = parse_digest_with_metadata(raw or "", date_str)
    return body, metadata, None
