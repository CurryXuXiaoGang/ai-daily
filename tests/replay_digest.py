#!/usr/bin/env python3
"""早报回放：用当前提示词和代码，重新生成历史某一天早报的 RSS 板块与洞察板块

固定输入放在 news-data/replay/（不入库）：fetch-YYYY-MM-DD.json，以及当天和更早的
push-*.md。脚本把该日早报推送那一刻能看到的输入拷到临时目录，走和线上相同的
run_rss_section / run_insights_section，不发任何推送。

输出（默认在系统临时目录，仓库之外）：
    rss.md / rss.published.md            新生成的与历史上实际发出的 RSS 板块
    insights.md / insights.published.md  洞察板块，同上
    link-report.md                       参考链接出处检查

注意：*.published.md 是线上当时的模型生成的，新生成的用的是本机 config.json 里的模型，
两者不能直接比较提示词的好坏。要比较改动前后，用同一份配置在改动前后各跑一遍，
用 --out 分开输出目录。

出处检查：每个链接必须出现在回放窗口内抓到的某个条目的 link 里，或某个条目的正文
(title/summary/content) 里；都不在就是没有出处，脚本以非零状态退出。

链接规则检查（见 docs/tech-spec.md）：每个事件的参考链接至多 2 条，二手链接只能在
没有一手来源时出现一条且标成"媒体报道"；违规同样使脚本以非零状态退出。

Usage:
    .venv/bin/python tests/replay_digest.py --date 2026-12-15
    .venv/bin/python tests/replay_digest.py --date 2026-12-15 --check-only
"""

import argparse
import asyncio
import copy
import re
import shutil
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

sys.path.insert(0, str(Path(__file__).parent.parent))

from src.first_party import get_first_party_file, load_first_party_sources
from src.storage import (
    extract_push_time,
    extract_section,
    parse_time_to_local,
    read_fetch_data,
    save_fetch_file,
)

URL_RE = re.compile(r"https?://[^\s<>\[\]()\"'`「」]+")
URL_TRAILING_PUNCT = ".,;:!?*_，。；：！？、"
SECTIONS = ("rss", "github", "hackernews", "insights")


def extract_links(md: str) -> List[str]:
    """按出现顺序取出 markdown 里的全部 http(s) 链接，去重"""
    seen, links = set(), []
    for match in URL_RE.finditer(md):
        url = match.group(0).rstrip(URL_TRAILING_PUNCT)
        if url and url not in seen:
            seen.add(url)
            links.append(url)
    return links


def _norm(url: str) -> str:
    """去掉 utm_* 跟踪参数和末尾的 /，其余原样比较（早报里常把条目链接上的跟踪参数去掉）"""
    base, sep, query = url.partition("?")
    if sep:
        kept = [p for p in query.split("&") if p and not p.startswith("utm_")]
        if kept:
            base = base + "?" + "&".join(kept)
    return base.rstrip("/")


def check_link_provenance(md: str, entries: List[Dict]) -> List[Dict]:
    """逐个链接找出处，返回 [{url, found_in: "link"|"content"|None, source}]"""
    by_link = {_norm(e["link"]): e for e in entries if e.get("link")}
    texts = [
        (e, " ".join(str(e.get(k) or "") for k in ("title", "summary", "content")))
        for e in entries
    ]

    results = []
    for url in extract_links(md):
        key = _norm(url)
        if key in by_link:
            results.append(
                {"url": url, "found_in": "link", "source": by_link[key].get("source")}
            )
            continue
        hit = next((e for e, text in texts if key in text), None)
        results.append(
            {
                "url": url,
                "found_in": "content" if hit else None,
                "source": hit.get("source") if hit else None,
            }
        )
    return results


def format_link_report(label: str, results: List[Dict]) -> str:
    by_link = sum(1 for r in results if r["found_in"] == "link")
    by_content = sum(1 for r in results if r["found_in"] == "content")
    missing = [r for r in results if r["found_in"] is None]
    lines = [
        f"### {label}：共 {len(results)} 个链接，条目 link 命中 {by_link}，"
        f"条目正文命中 {by_content}，无出处 {len(missing)}"
    ]
    lines += [f"- ❌ 无出处：{r['url']}" for r in missing]
    return "\n".join(lines)


MD_LINK_RE = re.compile(r"\[([^\]]*)\]\((https?://[^)\s]+)\)")
AGGREGATOR_DOMAINS = ("news.ycombinator.com",)
MAX_LINKS_PER_EVENT = 2
SECONDARY_LABEL = "媒体报道"


def split_events(md: str) -> List[Tuple[str, str]]:
    """按 ### 标题切出 [(标题, 整段原文)]"""
    parts = re.split(r"(?m)^(?=### )", md)
    return [
        (part.partition("\n")[0][4:].strip(), part)
        for part in parts
        if part.startswith("### ")
    ]


def check_link_policy(
    md: str, entries: List[Dict], first_party: Set[str]
) -> List[str]:
    """检查参考链接规则，返回违规描述（空表示全部符合）

    链接按它在条目里的订阅源判断：来自名单外订阅源的条目链接、HN 讨论链接算二手；
    其余（名单内订阅源、只在条目正文里出现的链接）按一手处理，不做更细的判断。
    规则：每个事件至多 2 条；有一手链接的事件不能再放二手链接；
    没有一手链接时至多放 1 条二手链接，且链接文字含"媒体报道"。
    """
    source_by_link = {_norm(e["link"]): e.get("source") for e in entries if e.get("link")}
    violations = []
    for title, block in split_events(md):
        labels = {url: label for label, url in MD_LINK_RE.findall(block)}
        urls = extract_links(block)
        if len(urls) > MAX_LINKS_PER_EVENT:
            violations.append(f"「{title}」有 {len(urls)} 条链接，超过 {MAX_LINKS_PER_EVENT} 条")

        secondary = []
        for url in urls:
            key = _norm(url)
            is_aggregator = any(d in url for d in AGGREGATOR_DOMAINS)
            not_listed = key in source_by_link and (
                (source_by_link[key] or "").strip() not in first_party
            )
            if is_aggregator or not_listed:
                secondary.append(url)

        if not secondary:
            continue
        if len(secondary) < len(urls):
            violations.append(f"「{title}」已有一手来源的链接，仍放了二手链接: {', '.join(secondary)}")
        elif len(secondary) > 1 or SECONDARY_LABEL not in labels.get(secondary[0], ""):
            violations.append(
                f"「{title}」找不到一手来源时只能放 1 条标成\"{SECONDARY_LABEL}\"的二手链接: "
                + ", ".join(secondary)
            )
    return violations


def find_unjudged_links(
    md: str, entries: List[Dict]
) -> List[Tuple[str, str, List[str]]]:
    """找出无法按订阅源判断的链接：只在条目正文里出现（不是任何条目自己的链接）

    返回 [(事件标题, 链接, 正文里带着它的订阅源)]，供人工看一眼是不是一手来源。
    """
    own_links = {_norm(e["link"]) for e in entries if e.get("link")}
    unjudged = []
    for title, block in split_events(md):
        for url in extract_links(block):
            key = _norm(url)
            if key in own_links or any(d in url for d in AGGREGATOR_DOMAINS):
                continue
            sources = []
            for e in entries:
                text = " ".join(str(e.get(k) or "") for k in ("title", "summary", "content"))
                src = (e.get("source") or "").strip()
                if key in text and src not in sources:
                    sources.append(src)
            unjudged.append((title, url, sources[:2]))
    return unjudged


def format_policy_report(
    label: str,
    violations: List[str],
    unjudged: Optional[List[Tuple[str, str, List[str]]]] = None,
) -> str:
    lines = (
        [f"### {label}：链接规则全部符合"]
        if not violations
        else [f"### {label}：{len(violations)} 处违反链接规则"]
        + [f"- ❌ {v}" for v in violations]
    )
    if unjudged:
        lines.append(f"- 需人工看一眼（只在条目正文里出现，无法自动判断是否一手）{len(unjudged)} 条：")
        lines += [
            f"  - 「{title}」{url}（出自 {'、'.join(sources) or '?'}）"
            for title, url, sources in unjudged
        ]
    return "\n".join(lines)


def pick_morning_push(replay_dir: Path, day: str) -> Path:
    """当天最早的一次 push 文件就是早报"""
    files = sorted(Path(replay_dir).glob(f"push-{day}-*.md"))
    if not files:
        raise FileNotFoundError(f"{replay_dir} 里没有 {day} 的 push 文件")
    return files[0]


def stage_replay_inputs(
    replay_dir: Path, push_file: Path, staging_dir: Path
) -> List[Dict]:
    """把该次推送当时能看到的输入拷进 staging_dir，返回其中的全部条目

    只保留不晚于推送时间抓到的条目、不晚于当天的 fetch 文件、早于该次推送的 push 文件。
    """
    push_time = extract_push_time(str(push_file))
    if push_time is None:
        raise ValueError(f"无法从文件名解析推送时间: {push_file.name}")

    staging_dir.mkdir(parents=True, exist_ok=True)

    for f in sorted(replay_dir.glob("push-*.md")):
        t = extract_push_time(str(f))
        if t and t < push_time:
            shutil.copy(f, staging_dir / f.name)

    entries: List[Dict] = []
    last_day = push_time.date().isoformat()
    for f in sorted(replay_dir.glob("fetch-*.json")):
        if f.stem.removeprefix("fetch-") > last_day:
            continue
        data = read_fetch_data(str(f))
        kept = []
        for e in data.get("entries", []):
            fetched = parse_time_to_local(e.get("fetched_at", ""))
            if fetched is None or fetched <= push_time:
                kept.append(e)
        save_fetch_file(str(staging_dir / f.name), data.get("meta", {}), kept)
        entries.extend(kept)
    return entries


def parse_args(argv: Optional[List[str]] = None):
    parser = argparse.ArgumentParser(description="用固定的历史输入回放一期早报")
    parser.add_argument("--date", "-d", required=True, help="日期，YYYY-MM-DD")
    parser.add_argument(
        "--replay-dir", default="news-data/replay", help="固定输入目录"
    )
    parser.add_argument(
        "--out", default=None, help="输出目录（默认：系统临时目录/ai-daily-replay/<date>）"
    )
    parser.add_argument(
        "--check-only",
        action="store_true",
        help="只检查历史上实际发出的早报的链接出处，不调用 LLM",
    )
    return parser.parse_args(argv)


def check_section(
    label: str, md: str, entries: List[Dict], first_party: Set[str]
) -> Tuple[str, bool]:
    """出处检查加链接规则检查，返回 (报告文本, 是否有不通过的项)"""
    provenance = check_link_provenance(md, entries)
    violations = check_link_policy(md, entries, first_party)
    unjudged = find_unjudged_links(md, entries)
    report = "\n".join(
        [
            format_link_report(label, provenance),
            format_policy_report(label, violations, unjudged),
        ]
    )
    return report, bool(violations) or any(r["found_in"] is None for r in provenance)


async def replay(args) -> int:
    from src.config import load_config
    from src.sections.insights.section import run_insights_section
    from src.sections.rss.section import run_rss_section

    replay_dir = Path(args.replay_dir)
    push_file = pick_morning_push(replay_dir, args.date)
    push_time: datetime = extract_push_time(str(push_file))
    out_dir = (
        Path(args.out)
        if args.out
        else Path(tempfile.gettempdir()) / "ai-daily-replay" / args.date
    )
    out_dir.mkdir(parents=True, exist_ok=True)

    print(f"📂 回放 {args.date} 早报（原推送 {push_file.name}）")

    old = push_file.read_text(encoding="utf-8")
    old_sections = {name: extract_section(old, name).strip() for name in SECTIONS}
    (out_dir / "rss.published.md").write_text(
        old_sections["rss"] + "\n", encoding="utf-8"
    )
    (out_dir / "insights.published.md").write_text(
        old_sections["insights"] + "\n", encoding="utf-8"
    )

    with tempfile.TemporaryDirectory(prefix="ai-daily-staging-") as staging:
        entries = stage_replay_inputs(replay_dir, push_file, Path(staging))
        print(f"   窗口内共 {len(entries)} 个条目")

        config = {} if args.check_only else load_config()
        first_party = load_first_party_sources(get_first_party_file(config))

        old_report, old_failed = check_section(
            "历史早报 RSS 板块", old_sections["rss"], entries, first_party
        )
        reports = [old_report]
        failed = old_failed

        if not args.check_only:
            llm = config["llm"]
            print(f"🤖 模型: {llm.get('provider')} / {llm.get('model')}")
            rss_md, _meta, err = await run_rss_section(
                config, now=push_time, data_dir=staging
            )
            if err or not rss_md:
                print(f"❌ RSS 板块生成失败: {err or '没有新内容'}")
                return 1
            (out_dir / "rss.md").write_text(rss_md + "\n", encoding="utf-8")

            insights_config = copy.deepcopy(config)
            insights_config.setdefault("sections", {}).setdefault("insights", {})[
                "enabled"
            ] = True
            insights_md, _imeta, ierr = await run_insights_section(
                rss_md,
                old_sections["github"],
                old_sections["hackernews"],
                insights_config,
                push_time,
            )
            if ierr:
                print(f"⚠️ 洞察板块生成失败: {ierr}")
            else:
                (out_dir / "insights.md").write_text(
                    insights_md + "\n", encoding="utf-8"
                )

            new_report, failed = check_section(
                "新生成 RSS 板块", rss_md, entries, first_party
            )
            reports.insert(0, new_report)

    report = "\n\n".join(reports)
    (out_dir / "link-report.md").write_text(report + "\n", encoding="utf-8")
    print(f"\n{report}\n\n💾 输出目录: {out_dir}")
    return 1 if failed else 0


def main() -> int:
    from dotenv import load_dotenv

    load_dotenv()
    return asyncio.run(replay(parse_args()))


if __name__ == "__main__":
    sys.exit(main())
