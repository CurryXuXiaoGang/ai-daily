"""AI每日资讯推送系统 - 主程序"""

import argparse
import asyncio
import os
import sys
import traceback
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

# 加载 .env 文件
from dotenv import load_dotenv

load_dotenv()

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from croniter import croniter

from src.config import get_timezone, load_config, merge_sources
from src.fetcher import fetch_all_feeds
from src.feedback.apply import (
    load_feedback_preferences,
    render_preferences,
    select_hot_entries,
)
from src.llm import (
    check_llm_available,
    generate_immediate_push,
    parse_immediate_push_with_metadata,
    score_batch,
)
from src.processor import html_to_markdown
from src.public_report import publish_morning_report
from src.push import send_to_platforms
from src.sections.github.section import run_github_section
from src.sections.hackernews.section import run_hackernews_section
from src.sections.insights.section import run_insights_section
from src.sections.rss.section import count_events, run_rss_section
from src.source_health_report import build_report
from src.storage import (
    append_entries,
    append_source_health,
    assemble_with_sentinels,
    cleanup_old_files,
    get_fetch_file,
    get_health_file,
    get_notify_file,
    get_push_file,
    load_existing_links,
    load_source_health,
    load_recent_notify_content,
    load_recent_push_content,
    save_notify_file,
    save_push_file,
)


async def notify_llm_errors(
    stage: str, errors: List[str], config: Dict, heading: str = "LLM异常"
):
    """发送简单的异常通知"""
    if not errors:
        return

    lines = [
        f"## {heading}",
        "",
        f"stage: {stage}",
        f"time: {now_local(config).strftime('%Y-%m-%d %H:%M:%S')}",
        "",
    ]
    lines.extend(f"- {error}" for error in errors)

    try:
        await send_to_platforms("\n".join(lines), config["push"])
    except Exception as e:
        print(f"⚠️ {heading}通知发送失败: {e}")


def now_local(config: Dict = None) -> datetime:
    """获取配置时区的当前时间"""
    return datetime.now(get_timezone(config))


def calculate_push_times(
    cron_list: List[str], offset_days: int = 0, config: Dict = None
) -> List[datetime]:
    base_date = datetime.now(get_timezone(config)).date() + timedelta(days=offset_days)
    times = []
    for cron in cron_list:
        try:
            minute, hour, _, _, _ = cron.split()
            t = datetime.combine(
                base_date,
                datetime.strptime(f"{hour}:{minute}", "%H:%M").time(),
                tzinfo=get_timezone(config),
            )
            times.append(t)
        except ValueError:
            continue
    return sorted(times)


def is_morning_push(now: datetime, config: Dict) -> bool:
    """判定当前 push 是否为「早报」(触发 GH/HN/insights 三段)。

    规则:在 `schedule.push_cron` 列表里,now 离哪条 cron 最近,就归为那条;
    最近的那条若是当天最早的 cron,则视为早报。

    特例:
    - `push_cron` 为空 → 不视为早报
    - `push_cron` 只有一条 → 该条即"最早"也即"最近",任何触发都视为早报
    """
    cron_list = config.get("schedule", {}).get("push_cron", [])
    if not cron_list:
        return False
    if len(cron_list) == 1:
        return True

    base = now.replace(hour=0, minute=0, second=0, microsecond=0)
    today_fires = [croniter(c, base).get_next(datetime) for c in cron_list]
    closest = min(today_fires, key=lambda f: abs(now - f))
    return closest == min(today_fires)


MAX_FETCH_LOOKBACK_MINUTES = 1440


def effective_fetch_interval_minutes(schedule: Dict) -> int:
    """抓取任务的间隔（分钟）；按 `fetch_cron` 触发时没有固定间隔，按一天算。"""
    cron = schedule.get("fetch_cron")
    interval = schedule.get("fetch_interval_minutes")
    if (cron is None) == (interval is None):
        raise ValueError(
            "schedule.fetch_cron 与 schedule.fetch_interval_minutes 必须且只能配一个"
        )
    return MAX_FETCH_LOOKBACK_MINUTES if cron is not None else interval


async def run_fetch_job(config: Dict, now: Optional[datetime] = None):
    now_utc = now or datetime.now(timezone.utc)
    configured_lookback = config["schedule"].get("fetch_lookback_minutes", 120)
    if configured_lookback > MAX_FETCH_LOOKBACK_MINUTES:
        raise ValueError(
            f"schedule.fetch_lookback_minutes={configured_lookback} 超过上限 "
            f"{MAX_FETCH_LOOKBACK_MINUTES}：去重只读当天和前一天的抓取文件，"
            "窗口更长会让已入库的条目被重复入库、重复推送"
        )
    print(f"\n{'=' * 50}")
    print(f"🔄 Fetch Job | {now_local().strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"{'=' * 50}")

    interval = effective_fetch_interval_minutes(config["schedule"])
    lookback = max(configured_lookback, interval)
    threshold = lookback + interval
    cutoff = now_utc - timedelta(minutes=lookback)

    preferences = load_feedback_preferences(config)
    sources = merge_sources(config["sources"], preferences.data)
    print(f"📂 共 {len(sources)} 个订阅源")

    if not sources:
        print("⚠️ 没有可用的订阅源")
        return

    max_workers = config.get("fetch", {}).get("max_workers", 20)
    timeout = config.get("fetch", {}).get("timeout", 30)
    feed_results = await fetch_all_feeds(
        sources, cutoff, max_workers=max_workers, timeout=timeout
    )
    local_now = now_utc.astimezone(get_timezone(config))
    append_source_health(
        get_health_file(local_now.date()),
        local_now,
        [
            {"title": r.title, "ok": False, "error": r.error}
            if r.error
            else {"title": r.title, "ok": True, "entries": len(r.entries)}
            for r in feed_results
        ],
    )
    entries = [e for r in feed_results for e in r.entries]
    print(f"📥 抓取到 {len(entries)} 条原始消息")

    if not entries:
        return

    for entry in entries:
        entry["content"] = html_to_markdown(
            entry.get("content", ""), entry.get("link", "")
        )

    fetch_file = get_fetch_file(local_now.date())
    existing_links = load_existing_links(fetch_file, threshold, now=local_now)
    # 同一篇文章可能被多个订阅源同时带出；入库本就按链接只留第一条，评分和即时推送也只处理它
    seen_links = set(existing_links)
    new_entries = []
    for e in entries:
        if e.get("link") and e["link"] not in seen_links:
            seen_links.add(e["link"])
            new_entries.append(e)
    print(f"🆕 新消息 {len(new_entries)} 条 | 链接数：{len(existing_links)}")

    if not new_entries:
        return

    print("🤖 LLM评分中...")
    # 预处理：将所有 datetime 转换为字符串，避免 JSON 序列化错误
    for entry in new_entries:
        if isinstance(entry.get("published"), datetime):
            entry["published"] = (
                entry["published"].astimezone(get_timezone(config)).isoformat()
            )

    scored, score_errors = await score_batch(
        new_entries,
        config["llm"],
        user_preferences=render_preferences(preferences),
    )
    if score_errors:
        print(f"⚠️ [score_batch] {len(score_errors)} 个错误: {score_errors[0]}")
        await notify_llm_errors("score_batch", score_errors, config)

    is_new_file = not os.path.exists(fetch_file)
    if is_new_file:
        cleanup_old_files(days=config["filter"]["keep_days"])

    # 添加 fetched_at 时间戳
    for entry in scored:
        entry["fetched_at"] = now_local().isoformat()
        if isinstance(entry.get("published"), datetime):
            entry["published"] = (
                entry["published"].astimezone(get_timezone(config)).isoformat()
            )

    # 批量保存到 JSON 文件
    meta = {"date": local_now.date().isoformat()}
    append_entries(fetch_file, scored, meta)

    print(f"💾 已保存到 {fetch_file}")

    hot_threshold = config["filter"]["hot_threshold"]
    no_content_marker = config["filter"].get("no_content_marker", "[NO_NEW_CONTENT]")
    all_hot_entries = select_hot_entries(scored, preferences.score_rules, hot_threshold)
    max_age_minutes = config["schedule"].get("immediate_push_max_age_minutes", 120)
    immediate_push_enabled = config["schedule"].get("immediate_push_enabled", True)
    hot_entries = [
        e
        for e in all_hot_entries
        if immediate_push_enabled
        and (
            not e.get("published")
            or now_utc - datetime.fromisoformat(e["published"])
            <= timedelta(minutes=max_age_minutes)
        )
    ]
    if not immediate_push_enabled:
        if all_hot_entries:
            print(
                f"ℹ️ 即时推送已关闭，{len(all_hot_entries)} 条热点留给汇总推送"
            )
    elif len(hot_entries) < len(all_hot_entries):
        print(
            f"ℹ️ {len(all_hot_entries) - len(hot_entries)} 条热点发布已超过 "
            f"{max_age_minutes} 分钟，不触发即时推送，留给汇总推送"
        )
    if hot_entries:
        print(f"🔥 发现 {len(hot_entries)} 条热点消息，即时推送...")

        # 加载近期已推送内容（仅供 LLM 查重，避免风格趋同）
        context_days = config["filter"]["context_days"]
        recent_notify = load_recent_notify_content(context_days)
        recent_push = load_recent_push_content(context_days)
        recent_context = (
            f"=== 近期即时推送 ===\n{recent_notify}\n\n"
            f"=== 近期汇总推送 ===\n{recent_push}"
        )

        push_content, immediate_push_error = await generate_immediate_push(
            hot_entries, config["llm"], recent_push_context=recent_context
        )

        if immediate_push_error:
            print(f"⚠️ [generate_immediate_push] {immediate_push_error}")
            await notify_llm_errors(
                "generate_immediate_push", [immediate_push_error], config
            )

        if not push_content:
            print("⚠️ 即时推送内容生成失败，跳过本次热点推送")
            print(
                f"✅ Fetch Job 完成 | 新消息: {len(scored)} 条 | 热点: {len(hot_entries)} 条"
            )
            return

        # 检查是否有实际内容需要推送
        if no_content_marker in push_content:
            print(f"ℹ️ 无新内容需要推送 (LLM判定为重复内容)")
        else:
            # 提取标题并构建 metadata
            now = now_local(config)
            timestamp = now.strftime("%Y-%m-%d %H:%M")
            content_without_title, metadata = parse_immediate_push_with_metadata(
                push_content, f"🚨 AI Daily 快讯 | {timestamp}"
            )
            metadata["pushTime"] = now.isoformat()

            await send_to_platforms(
                content_without_title,
                config["push"],
                "🚨 AI Daily 快讯 | " + metadata["title"],
                metadata=metadata,
            )
            # 保存即时推送内容到notify文件
            notify_file = get_notify_file()
            save_notify_file(notify_file, content_without_title, metadata)
            print(f"💾 已保存即时推送到 {notify_file}")

    print(f"✅ Fetch Job 完成 | 新消息: {len(scored)} 条 | 热点: {len(hot_entries)} 条")


async def run_push_job(config: Dict):
    print(f"\n{'=' * 50}")
    print(f"📤 Push Job | {now_local().strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"{'=' * 50}")

    if is_morning_push(now_local(config), config):
        await _run_morning_push(config)
    else:
        await _run_default_push(config)


def with_highlights(content: str, metadata: Optional[Dict]) -> str:
    """汇总推送发出去的正文顶部加今日要点（至多 3 行）；没有要点时原样返回。

    只用于发送：保存的 push 文件头已经有 highlights，正文里不重复。
    """
    items = [h.strip() for h in (metadata or {}).get("highlights", []) if h.strip()]
    if not items:
        return content
    lines = "\n".join(f"- {h}" for h in items[:3])
    return f"**今日要点**\n{lines}\n\n{content}"


async def _run_default_push(config: Dict):
    """晚报或非早报时段:沿用原有纯 RSS digest 流程,委托给 run_rss_section"""
    now = now_local(config)
    rss_md, metadata, rss_err = await run_rss_section(config, now)

    if rss_err and not rss_md:
        print(f"⚠️ [compose_digest] {rss_err}")
        await notify_llm_errors("compose_digest", [rss_err], config)
        raise RuntimeError(f"RSS section failed: {rss_err}")

    if not rss_md:
        # run_rss_section 在无新消息时已打印 "ℹ️ RSS: 无新消息"
        return

    # metadata 缺失兜底:parse_digest_with_metadata 失败 / LLM 输出无 frontmatter 时可能返回 None
    if not metadata:
        date_str = now.strftime("%Y-%m-%d")
        metadata = {
            "title": f"🌙 AI Daily 晚报 | {date_str}",
            "lead": "",
            "highlights": [],
            "profile": "default",
            "date": date_str,
        }
    metadata.setdefault("pushTime", now.isoformat())

    await send_to_platforms(
        with_highlights(rss_md, metadata),
        config["push"],
        title="📰 AI Daily 每日精选 | " + metadata["title"],
        metadata=metadata,
    )
    push_file = get_push_file()
    rss_count = count_events(rss_md)
    save_push_file(
        push_file,
        rss_md,
        rss_count,
        rss_count,
        profile="default",
        metadata=metadata,
    )
    print(f"💾 已保存到 {push_file}")
    print(f"✅ Push Job 完成 | 推送条目: {rss_count}")


async def _run_morning_push(config: Dict):
    """早报四模块编排:RSS/GH/HN 并发 → insights 串行 → sentinel 拼装 → 推送 → 落盘。

    失败语义:
    - RSS 失败 → 整体抛 RuntimeError (核心承诺不变)
    - GH/HN/insights 失败 → 该段省略 + 告警,其他段照推
    """
    now = now_local(config)

    rss_result, gh_result, hn_result = await asyncio.gather(
        run_rss_section(config, now),
        run_github_section(config, now),
        run_hackernews_section(config, now),
    )

    # 早报场景:digest 的 metadata 通常会被 insights 段覆盖,
    # 但保留以便在 insights 失败时作为兜底来源(title 关键词 / lead / highlights)
    rss_md, digest_meta, rss_err = rss_result
    gh_md, gh_err = gh_result
    hn_md, hn_err, hn_stories = hn_result

    if gh_err:
        print(f"⚠️ [section_github] {gh_err}")
        await notify_llm_errors("section_github", [gh_err], config)
    if hn_err:
        print(f"⚠️ [section_hackernews] {hn_err}")
        await notify_llm_errors("section_hackernews", [hn_err], config)

    if rss_err and not rss_md:
        print(f"⚠️ [compose_digest] {rss_err}")
        await notify_llm_errors("compose_digest", [rss_err], config)
        raise RuntimeError(f"RSS section failed: {rss_err}")

    insights_md, metadata, insights_err = await run_insights_section(
        rss_md, gh_md, hn_md, config, now
    )
    if insights_err:
        print(f"⚠️ [insights] {insights_err}")
        await notify_llm_errors("insights", [insights_err], config)

    # 如果 insights 失败,优先用 digest metadata 兜底;两者都缺再走默认
    if not metadata:
        date_str = now.strftime("%Y-%m-%d")
        fallback = digest_meta or {}
        digest_title = fallback.get("title", "")

        title = digest_title if digest_title else f"📰 AI Daily 每日精选 | {date_str}"
        metadata = {
            "date": date_str,
            "pushTime": now.isoformat(),
            "title": title,
            "excerpt": "",
            "seotitle": "",
            "seodescription": "",
            "lead": fallback.get("lead", ""),
            "highlights": fallback.get("highlights", []),
            "profile": "morning",
        }
    else:
        metadata.setdefault("pushTime", now.isoformat())

    sections = {
        "rss": rss_md,
        "github": gh_md,
        "hackernews": hn_md,
        "insights": insights_md,
    }
    final = assemble_with_sentinels(sections)

    if not final.strip():
        print("ℹ️ 早报无任何段输出,跳过推送")
        return

    await send_to_platforms(
        with_highlights(final, metadata),
        config["push"],
        title="📰 AI Daily 每日精选 | " + metadata["title"],
        metadata=metadata,
    )
    push_file = get_push_file()
    rss_count = count_events(rss_md) if rss_md else 0
    save_push_file(
        push_file, final, rss_count, rss_count, profile="morning", metadata=metadata
    )
    print(f"💾 已保存早报到 {push_file}")

    # 发送和保存之后才写公开版；任何失败都不影响早报本身
    try:
        publish_morning_report(config, sections, hn_stories, now)
    except Exception as e:
        # 只打 ⚠️：log-watch 按 ❌ / Traceback 建公开的故障 issue
        error = " ".join(f"{type(e).__name__}: {e}".split())
        print(f"⚠️ 公开版发布失败: {error}")
        await notify_llm_errors("public_report", [error], config, heading="公开版异常")


async def fetch_loop(config: Dict):
    """Fetch循环 - 修复时间漂移并支持优雅退出"""
    import time

    interval_seconds = config["schedule"]["fetch_interval_minutes"] * 60
    print(f"🔄 Fetch循环已启动 | 严格间隔: {interval_seconds / 60}分钟")

    while True:
        start_time = time.monotonic()  # 使用 monotonic 避免系统时间修改影响

        try:
            await run_fetch_job(config)
        except asyncio.CancelledError:
            print("⚠️ Fetch循环被外部取消，正在安全退出...")
            break  # 允许外部取消任务
        except Exception as e:
            print(f"❌ Fetch Job 失败: {e}")

        # 计算任务耗时
        elapsed = time.monotonic() - start_time
        # 计算还需要睡多久（如果任务耗时超过间隔，则不睡，立刻进入下一次）
        sleep_time = max(0.0, interval_seconds - elapsed)

        if sleep_time > 0:
            print(f"⏰ 下次抓取: {sleep_time / 60:.1f}分钟后")

        try:
            await asyncio.sleep(sleep_time)
        except asyncio.CancelledError:
            print("⚠️ 睡眠被中断，Fetch循环安全退出...")
            break


async def push_loop(config: Dict):
    """Push循环 - 无状态 croniter + 原生异步睡眠"""
    cron_list = config["schedule"]["push_cron"]
    tz = get_timezone(config)

    # 1. 启动前预校验 cron 表达式，过滤掉无效配置
    valid_crons = []
    for cron in cron_list:
        if croniter.is_valid(cron):
            valid_crons.append(cron)
        else:
            print(f"⚠️ 忽略无效的 cron 表达式: '{cron}'")

    if not valid_crons:
        print("❌ 没有有效的推送时间配置，Push循环退出")
        return

    print(f"📤 Push循环已启动 | 定时: {', '.join(valid_crons)} | 时区: {tz}")

    # 2. 主循环
    while True:
        try:
            now = datetime.now(tz)

            # 💡 核心优化：无状态计算。
            # 每次都基于此刻的真实时间，动态计算所有有效 cron 的下一次时间，取最近的一个。
            # 这样无论 run_push_job 执行多久，或者系统休眠过，永远都不会算错。
            next_push = min(
                croniter(cron, now).get_next(datetime) for cron in valid_crons
            )

            wait_seconds = (next_push - datetime.now(tz)).total_seconds()

            if wait_seconds > 0:
                print(
                    f"⏰ 下次推送: {next_push.strftime('%Y-%m-%d %H:%M:%S')} (等待 {wait_seconds / 60:.1f} 分钟)"
                )

                # 💡 核心优化：直接 Sleep。asyncio 天生支持被 CancelledError 瞬间打断
                await asyncio.sleep(wait_seconds)

            # 到达推送时间，执行推送
            print(f"📤 执行推送: {datetime.now(tz).strftime('%Y-%m-%d %H:%M:%S')}")
            await run_push_job(config)

            # 增加 1 秒缓冲：防止 run_push_job 执行过快（不到 1 秒），
            # 导致下一个循环的 now 仍停留在当前秒，croniter 算出重复的时间点。
            await asyncio.sleep(1)

        except asyncio.CancelledError:
            print("⚠️ Push循环收到取消信号，安全退出...")
            break  # 直接 break 退出循环即可
        except Exception as e:
            print(f"❌ Push 循环异常: {e}")
            # 遇到未知异常时休眠 60 秒，防止死循环疯狂报错打满日志
            await asyncio.sleep(60)


async def cmd_check(config: Dict) -> int:
    """校验 LLM 接口可达性（部署期使用，运行期不再校验）"""
    print("🔍 校验 LLM 接口...")
    try:
        await check_llm_available(config["llm"])
    except Exception as e:
        print(f"❌ LLM 接口不可用: {e}")
        return 1
    print("✅ LLM 接口可用")
    return 0


async def cmd_fetch(config: Dict) -> int:
    """单次抓取（systemd timer 调用）"""
    try:
        await run_fetch_job(config)
        return 0
    except Exception as e:
        traceback.print_exc()
        print(f"❌ Fetch 任务失败: {e}")
        return 1


async def cmd_push(config: Dict) -> int:
    """单次推送（systemd timer 调用）"""
    try:
        await run_push_job(config)
        return 0
    except Exception as e:
        traceback.print_exc()
        print(f"❌ Push 任务失败: {e}")
        return 1


async def cmd_feedback(config: Dict) -> int:
    """常驻监听 Discord 频道里的回复，调整订阅源与评分偏好（systemd service 调用）"""
    from src.feedback.bot import run_feedback

    try:
        await run_feedback(config)
        return 0
    except Exception as e:
        print(f"❌ Feedback 服务退出: {e}")
        return 1


async def cmd_silent_sources(
    config: Dict, days: int = 3, now: Optional[datetime] = None
) -> int:
    """读健康记录，打印最近 N 天每轮都没产出条目的订阅源（只读，不推送不通知）"""
    today = (now or now_local(config)).astimezone(get_timezone(config)).date()
    print(build_report(load_source_health(), today, days))
    return 0


async def cmd_loop(config: Dict) -> int:
    """长跑模式（本地开发/调试用）"""
    if config["schedule"].get("fetch_cron") is not None:
        print(
            "❌ loop 模式不支持 schedule.fetch_cron，"
            "请改配 schedule.fetch_interval_minutes，或分别运行 fetch / push 子命令"
        )
        return 1
    print("🔍 检查 LLM 接口可用性...")
    try:
        await check_llm_available(config["llm"])
        print("✅ LLM 接口可用")
    except Exception as e:
        print(f"❌ LLM 接口不可用: {e}")
        return 1
    await asyncio.gather(fetch_loop(config), push_loop(config))
    return 0


async def cmd_rss(config: Dict) -> int:
    """单独跑一次 RSS digest 板块,打印结果不推送"""
    print("📰 RSS Digest 单板块运行")
    try:
        md, meta, err = await run_rss_section(config, now=now_local(config))
    except Exception as e:
        print(f"❌ RSS 板块失败: {e}")
        return 1
    if err:
        print(f"❌ {err}")
        return 1
    if not md:
        print("ℹ️ 本次无内容")
        return 0
    print("\n" + "=" * 60)
    print("📑 metadata:")
    if meta:
        import json as _json

        print(_json.dumps(meta, ensure_ascii=False, indent=2))
    else:
        print("(none)")
    print("=" * 60)
    print(md)
    print("=" * 60)
    return 0


async def cmd_github(config: Dict) -> int:
    """单独跑一次 GitHub trending 板块,打印结果不推送"""
    print("⭐ GitHub Trending 单板块运行")
    try:
        md, err = await run_github_section(config, now=now_local(config))
    except Exception as e:
        print(f"❌ GitHub 板块失败: {e}")
        return 1
    if err:
        print(f"❌ {err}")
        return 1
    if not md:
        print("ℹ️ 本次无内容")
        return 0
    print("\n" + "=" * 60)
    print(md)
    print("=" * 60)
    return 0


async def cmd_hackernews(config: Dict) -> int:
    """单独跑一次 Hacker News 板块,打印结果不推送"""
    print("🟧 Hacker News 单板块运行")
    try:
        md, err, _ = await run_hackernews_section(config, now=now_local(config))
    except Exception as e:
        print(f"❌ Hacker News 板块失败: {e}")
        return 1
    if err:
        print(f"❌ {err}")
        return 1
    if not md:
        print("ℹ️ 本次无内容")
        return 0
    print("\n" + "=" * 60)
    print(md)
    print("=" * 60)
    return 0


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="daily-news",
        description="AI 每日资讯推送系统",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check", help="校验 LLM 接口可达性")
    sub.add_parser("fetch", help="单次抓取并退出")
    sub.add_parser("push", help="单次推送并退出")
    sub.add_parser("loop", help="长跑模式（开发/调试用）")
    sub.add_parser("rss", help="单独跑一次 RSS Digest 板块（仅打印,不推送）")
    sub.add_parser("github", help="单独跑一次 GitHub Trending 板块（仅打印,不推送）")
    sub.add_parser("hackernews", help="单独跑一次 Hacker News 板块（仅打印,不推送）")
    sub.add_parser("feedback", help="常驻监听 Discord 回复，调整订阅源与评分偏好")
    silent = sub.add_parser(
        "silent-sources", help="读健康记录，列出沉默订阅源（只读，仅打印）"
    )
    silent.add_argument(
        "--days", type=_positive_int, default=3, help="看最近几天，默认 3"
    )
    return parser.parse_args()


def _positive_int(value: str) -> int:
    n = int(value)
    if n < 1:
        raise argparse.ArgumentTypeError("天数必须是正整数")
    return n


def main() -> int:
    print("🚀 AI每日资讯推送系统")
    args = _parse_args()

    try:
        config = load_config()
        print("✅ 配置加载成功")
    except Exception as e:
        print(f"❌ 加载配置失败: {e}")
        return 1

    handlers = {
        "check": cmd_check,
        "fetch": cmd_fetch,
        "push": cmd_push,
        "loop": cmd_loop,
        "rss": cmd_rss,
        "github": cmd_github,
        "hackernews": cmd_hackernews,
        "feedback": cmd_feedback,
        "silent-sources": lambda cfg: cmd_silent_sources(cfg, args.days),
    }
    return asyncio.run(handlers[args.command](config))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\n👋 程序已退出")
        sys.exit(0)
