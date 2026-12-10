"""执行解析后的 op：改状态、加源验证、来源反查、生成回执文本。"""

from dataclasses import dataclass
from datetime import datetime
from typing import Dict, List, Optional

from src.config import merge_sources
from src.feedback.sources import (
    classify_input,
    discover_feed,
    extract_links,
    fetch_feed_text,
    find_sources,
    lookup_sources_by_links,
    parse_feed,
    resolve_candidates,
    to_xcancel_url,
)
from src.feedback.state import State, StateLimitError, format_delta

MAX_CANDIDATES = 8


@dataclass
class ExecContext:
    config: Dict
    quoted_text: str
    msg_id: str
    now: datetime
    data_dir: str = "news-data"


@dataclass
class OpOutcome:
    kind: str  # "ok" | "fail" | "clarify"
    text: str
    changed: bool = False
    pending_context: Optional[str] = None


def _ok(text: str, changed: bool = True) -> OpOutcome:
    return OpOutcome("ok", text, changed)


def _fail(text: str) -> OpOutcome:
    return OpOutcome("fail", text)


def _has_url(ctx: ExecContext, state: State, xml_url: str) -> bool:
    merged = merge_sources(ctx.config["sources"], state.data)
    return any(s["xmlUrl"] == xml_url for s in merged)


async def _add_rule(state: State, op: Dict, ctx: ExecContext) -> OpOutcome:
    item = state.insert(
        "score_rules",
        {
            "keywords": op["keywords"],
            "delta": op["delta"],
            "source": op.get("source"),
            "note": op.get("note", ""),
        },
    )
    state.record(
        "add_rule",
        item["id"],
        [{"action": "remove", "list": "score_rules", "id": item["id"]}],
        ctx.msg_id,
        ctx.now,
    )
    label = item["note"] or "、".join(item["keywords"][:3])
    text = (
        f"✅ 已添加规则 {item['id']}：{label}"
        f"（关键词：{'、'.join(item['keywords'])}）{format_delta(item['delta'])}"
    )
    if item.get("source"):
        text += f"，仅限来源含「{item['source']}」"
    if item["delta"] != "block" and item["delta"] > 0:
        text += f"，加分封顶 {ctx.config['filter']['hot_threshold'] - 1}"
    return _ok(text)


async def _add_preference(state: State, op: Dict, ctx: ExecContext) -> OpOutcome:
    item = state.insert("preferences", {"text": op["text"]})
    state.record(
        "add_preference",
        item["id"],
        [{"action": "remove", "list": "preferences", "id": item["id"]}],
        ctx.msg_id,
        ctx.now,
    )
    return _ok(f"✅ 已添加偏好 {item['id']}：{item['text']}")


async def _add_source(state: State, op: Dict, ctx: ExecContext) -> OpOutcome:
    try:
        kind, value = classify_input(op["input"])
    except ValueError as e:
        return _fail(f"⚠️ {e}")

    if kind == "handle":
        xml_url = to_xcancel_url(value)
        content = await fetch_feed_text(xml_url)
        title = parse_feed(content) if content is not None else None
        if title is None:
            return _fail(
                f"⚠️ 没能从 xcancel 取到 @{value} 的 RSS（账号不存在或实例暂时不可用），"
                "请稍后重试或直接给 RSS 链接"
            )
        title = title or f"@{value}"
        category = op.get("category") or "X"
    else:
        found = await discover_feed(value)
        if found is None:
            return _fail(f"⚠️ 没能从 {value} 找到可用的 RSS，请直接给 RSS 链接")
        xml_url, title = found
        title = title or xml_url
        category = op.get("category") or "用户添加"

    if _has_url(ctx, state, xml_url):
        return _ok(f"ℹ️ 已经在订阅里：{title}", changed=False)

    inverse: List[Dict] = []
    unblocked = [b for b in state.sources_block if b["xmlUrl"] == xml_url]
    for blocked in unblocked:
        state.remove("sources_block", blocked["id"])
        inverse.append({"action": "insert", "list": "sources_block", "item": blocked})

    if unblocked and _has_url(ctx, state, xml_url):
        state.record("add_source", unblocked[0]["id"], inverse, ctx.msg_id, ctx.now)
        return _ok(f"✅ 已重新启用源：{title}（{xml_url}）")

    item = state.insert(
        "sources_add", {"title": title, "xmlUrl": xml_url, "category": category}
    )
    if not _has_url(ctx, state, xml_url):
        state.remove("sources_add", item["id"])
        for step in inverse:
            state.insert("sources_block", step["item"])
        return _fail("⚠️ 这个源被 config.json 的 block / block_domains 屏蔽了，需要先手动调整配置")

    inverse.insert(0, {"action": "remove", "list": "sources_add", "id": item["id"]})
    state.record("add_source", item["id"], inverse, ctx.msg_id, ctx.now)
    return _ok(f"✅ 已添加源 {item['id']}：{title}（{xml_url}）")


async def _block_source(state: State, op: Dict, ctx: ExecContext) -> OpOutcome:
    target = op["target"]
    merged = merge_sources(ctx.config["sources"], state.data)

    if target.get("from_reply"):
        links = extract_links(ctx.quoted_text)
        if not links:
            return _fail("⚠️ 被回复的消息里没有找到文章链接，请回复具体某条推送，或直接告诉我源的名称/链接")
        found = lookup_sources_by_links(
            links, ctx.config["filter"]["keep_days"], ctx.data_dir, ctx.now.date()
        )
        candidates = resolve_candidates(found, merged)
        if not candidates:
            return _fail("⚠️ 没能从这条消息定位到 RSS 源（可能是 GitHub/HN 板块内容，或条目已过期），请直接告诉我源的名称/链接")
    else:
        query = target.get("url") or target.get("name")
        candidates = find_sources(query, merged)
        if not candidates:
            return _fail(f"⚠️ 没找到匹配「{query}」的订阅源")

    if len(candidates) > 1:
        shown = candidates[:MAX_CANDIDATES]
        numbered = [f"{i}. {s['title']}（{s['xmlUrl']}）" for i, s in enumerate(shown, 1)]
        context_lines = [f"{i}. {s['title']} | {s['xmlUrl']}" for i, s in enumerate(shown, 1)]
        return OpOutcome(
            "clarify",
            "❓ 找到多个可能的源，要屏蔽哪一个？回复编号或名称：\n" + "\n".join(numbered),
            pending_context="候选源（用户会用编号或名称回答，请据此输出 block_source 并带上选中源的 url）：\n"
            + "\n".join(context_lines),
        )

    source = candidates[0]
    added = [a for a in state.sources_add if a["xmlUrl"] == source["xmlUrl"]]
    if added:
        item = state.remove("sources_add", added[0]["id"])
        inverse = [{"action": "insert", "list": "sources_add", "item": item}]
    else:
        item = state.insert(
            "sources_block", {"title": source["title"], "xmlUrl": source["xmlUrl"]}
        )
        inverse = [{"action": "remove", "list": "sources_block", "id": item["id"]}]
    state.record("block_source", item["id"], inverse, ctx.msg_id, ctx.now)
    return _ok(f"✅ 已屏蔽源：{source['title']}（{source['xmlUrl']}）")


async def _remove(state: State, op: Dict, ctx: ExecContext) -> OpOutcome:
    found = state.find(op["id"])
    if found is None:
        return _fail(f"⚠️ 找不到 {op['id']}，回复「列表」可查看当前内容")
    list_name, _ = found
    item = state.remove(list_name, op["id"])
    state.record(
        "remove",
        op["id"],
        [{"action": "insert", "list": list_name, "item": item}],
        ctx.msg_id,
        ctx.now,
    )
    return _ok(f"✅ 已删除 {op['id']}")


async def _undo(state: State, op: Dict, ctx: ExecContext) -> OpOutcome:
    entry = state.undo_last()
    if entry is None:
        return _fail("⚠️ 没有可撤销的变更")
    return _ok(f"✅ 已撤销：{entry['op']} {entry['target']}", changed=False)


async def _list(state: State, op: Dict, ctx: ExecContext) -> OpOutcome:
    summary = state.summarize()
    if not summary:
        return _ok("📋 目前没有任何反馈规则、偏好或自定义源", changed=False)
    return _ok("📋 当前反馈配置：\n" + summary, changed=False)


_EXECUTORS = {
    "add_rule": _add_rule,
    "add_preference": _add_preference,
    "add_source": _add_source,
    "block_source": _block_source,
    "remove": _remove,
    "undo": _undo,
    "list": _list,
}


async def execute_ops(
    state: State, ops: List[Dict], ctx: ExecContext
) -> List[OpOutcome]:
    outcomes: List[OpOutcome] = []
    for op in ops:
        try:
            outcomes.append(await _EXECUTORS[op["type"]](state, op, ctx))
        except StateLimitError as e:
            outcomes.append(_fail(f"⚠️ {e}"))
        except Exception as e:
            print(f"⚠️ 执行 {op['type']} 失败: {e}")
            outcomes.append(_fail(f"⚠️ 执行 {op['type']} 出错：{e}"))
    return outcomes
