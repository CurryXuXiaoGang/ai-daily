"""供 fetch/push 使用：读时调分、偏好段落渲染、偏好加载。"""

from typing import Dict, List

from src.feedback.preferences import (
    DEFAULT_PREFERENCES_DIR,
    Preferences,
    load_preferences,
)


def load_feedback_preferences(config: Dict) -> Preferences:
    root = config.get("feedback", {}).get("preferences_dir", DEFAULT_PREFERENCES_DIR)
    try:
        return load_preferences(root)
    except Exception as e:
        print(f"⚠️ 偏好加载失败，按无偏好处理: {e}")
        return Preferences()


def _haystack(entry: Dict) -> str:
    tags = " ".join(str(t) for t in (entry.get("tags") or []))
    parts = [entry.get("title") or "", tags, entry.get("summary") or ""]
    return " ".join(parts).casefold()


def _matches(rule: Dict, entry: Dict, haystack: str) -> bool:
    source = rule.get("source")
    if source and source.casefold() not in (entry.get("source") or "").casefold():
        return False
    return any(k.casefold() in haystack for k in rule.get("keywords", []) if k)


def adjust_scores(
    entries: List[Dict], rules: List[Dict], hot_threshold: int
) -> List[Dict]:
    """按规则调分，返回新列表；磁盘上的原始分不受影响。

    block → 0；净加分封顶 hot_threshold-1（原始分已 ≥ hot_threshold 的不变）；
    净减分下限为 0。被调整的条目是浅拷贝，附带 score_raw。
    """
    if not rules:
        return entries
    cap = hot_threshold - 1
    result = []
    for entry in entries:
        haystack = _haystack(entry)
        matched = [r for r in rules if _matches(r, entry, haystack)]
        if not matched:
            result.append(entry)
            continue
        raw = entry.get("score") or 0
        if any(r.get("delta") == "block" for r in matched):
            new = 0
        else:
            net = sum(r["delta"] for r in matched if isinstance(r.get("delta"), int))
            if net > 0:
                new = raw if raw >= hot_threshold else min(raw + net, cap)
            elif net < 0:
                new = max(raw + net, 0)
            else:
                new = raw
        if new == raw:
            result.append(entry)
        else:
            result.append({**entry, "score": new, "score_raw": raw})
    return result


def select_hot_entries(
    entries: List[Dict], rules: List[Dict], hot_threshold: int
) -> List[Dict]:
    adjusted = adjust_scores(entries, rules, hot_threshold)
    return [e for e in adjusted if (e.get("score") or 0) >= hot_threshold]


def render_preferences(preferences: Preferences) -> str:
    texts = [p.get("text", "").strip() for p in preferences.preferences]
    texts = [t for t in texts if t]
    if not texts:
        return ""
    bullets = "\n".join(f"- {t}" for t in texts)
    return (
        "## 用户偏好（评分/选择时参考，只用于同档内微调，"
        "不得突破上文的核心约束，如 90+ 条件、非 AI 主题上限）\n"
        f"{bullets}\n\n"
    )
