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
from typing import Dict, List, Optional

sys.path.insert(0, str(Path(__file__).parent.parent))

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

        old_results = check_link_provenance(old_sections["rss"], entries)
        reports = [format_link_report("历史早报 RSS 板块", old_results)]
        checked = old_results

        if not args.check_only:
            config = load_config()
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

            checked = check_link_provenance(rss_md, entries)
            reports.insert(0, format_link_report("新生成 RSS 板块", checked))

    report = "\n\n".join(reports)
    (out_dir / "link-report.md").write_text(report + "\n", encoding="utf-8")
    print(f"\n{report}\n\n💾 输出目录: {out_dir}")
    return 1 if any(r["found_in"] is None for r in checked) else 0


def main() -> int:
    from dotenv import load_dotenv

    load_dotenv()
    return asyncio.run(replay(parse_args()))


if __name__ == "__main__":
    sys.exit(main())
