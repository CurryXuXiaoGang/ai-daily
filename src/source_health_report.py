"""沉默订阅源报告：从健康记录里找出最近 N 天每一轮都没产出条目的订阅源"""

from datetime import date, timedelta
from typing import Dict, List


def build_report(rounds_by_day: Dict[date, List[Dict]], today: date, days: int) -> str:
    window = {today - timedelta(n) for n in range(days)}
    in_window: Dict[str, List[Dict]] = {}
    last_produced: Dict[str, date] = {}
    for day, rounds in rounds_by_day.items():
        for fetch_round in rounds:
            for feed in fetch_round["feeds"]:
                title = feed["title"]
                if day in window:
                    in_window.setdefault(title, []).append(feed)
                if feed.get("entries") and day > last_produced.get(title, date.min):
                    last_produced[title] = day

    silent = {
        title: feeds
        for title, feeds in in_window.items()
        if not any(f.get("entries") for f in feeds)
    }
    always_failing = sorted(t for t, fs in silent.items() if not any(f["ok"] for f in fs))
    empty = sorted(t for t in silent if t not in always_failing)

    def line(title: str) -> str:
        last = last_produced.get(title)
        return f"  - {title}：" + (
            f"最后一次产出 {last.isoformat()}" if last else "记录范围内没有产出过"
        )

    start = today - timedelta(days=days - 1)
    covered = sum(1 for day in window if rounds_by_day.get(day))
    lines = [f"🔇 沉默订阅源报告：最近 {days} 天（{start} ~ {today}）"]
    if covered == 0:
        return "\n".join(lines + ["⚠️ 这个时间范围内没有任何健康记录，无法判断"])
    if covered < days:
        lines += [f"⚠️ 记录只有 {covered} 天，不足 {days} 天，下面只覆盖这 {covered} 天"]
    if not silent:
        lines += [f"✅ 没有沉默订阅源：记录覆盖的 {covered} 天里所有订阅源都有过产出"]
    if always_failing:
        lines += [f"❌ 每轮都失败（{len(always_failing)}）"]
        lines += [line(t) for t in always_failing]
    if empty:
        lines += [f"⚠️ 成功但没产出（{len(empty)}）"]
        lines += [line(t) for t in empty]
    return "\n".join(lines)
