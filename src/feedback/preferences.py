"""偏好存储：schema 校验与只读加载器。

preferences/ 目录下每项一个 JSON 文件，文件名（去掉 .json）即 id：

    rules/<id>.json          规则
    prefs/<id>.json          偏好段落
    sources/add/<id>.json    新增订阅源
    sources/block/<id>.json  屏蔽订阅源
"""

import ipaddress
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Tuple
from urllib.parse import urlparse

DEFAULT_PREFERENCES_DIR = "preferences"
MAX_RULES = 50
MAX_PREFERENCES = 20
MAX_KEYWORDS = 10
DELTAS = {5, 10, 20, -5, -10, -20}
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{2,40}$")
LOCAL_HOST_SUFFIXES = (".localhost", ".local", ".internal")
NUMERIC_LABEL_RE = re.compile(r"^(0x[0-9a-f]+|[0-9]+)$")
IGNORED_NAMES = {".gitkeep"}
ROOT_ALLOWED = {"README.md"}

KIND_DIRS = {
    "rules": "rule",
    "prefs": "pref",
    "sources/add": "source_add",
    "sources/block": "source_block",
}
ALLOWED_KEYS = {
    "rule": {"keywords", "delta", "source", "note", "source_issue"},
    "pref": {"text", "source_issue"},
    "source_add": {"title", "xmlUrl", "category", "source_issue"},
    "source_block": {"title", "xmlUrl", "source_issue"},
}


class PreferenceError(ValueError):
    """单个偏好条目不合法"""


def _str(data: Dict, key: str, max_len: int, *, required: bool = True, default: str = "") -> str:
    value = data.get(key)
    if value is None:
        if required:
            raise PreferenceError(f"缺少字段 {key}")
        return default
    if not isinstance(value, str):
        raise PreferenceError(f"{key} 必须是字符串")
    value = value.strip()
    if required and not value:
        raise PreferenceError(f"{key} 不能为空")
    if len(value) > max_len:
        raise PreferenceError(f"{key} 超过 {max_len} 字")
    return value


def _is_public_host(host: str) -> bool:
    host = host.lower().rstrip(".")
    # 无点主机名会被 VPC 搜索域补全成内部地址；IPv6 字面量有多种嵌入 IPv4 的写法，真实订阅源不用
    if ":" in host or "." not in host or host.endswith(LOCAL_HOST_SUFFIXES):
        return False
    try:
        return ipaddress.ip_address(host).is_global
    except ValueError:
        pass
    # 2130706433、0x7f.1、127.1 这类写法 ipaddress 不认，系统解析器却当 IPv4，且各系统解释不同
    return not all(NUMERIC_LABEL_RE.match(label) for label in host.split("."))


def _url(data: Dict, key: str, *, public_only: bool = False) -> str:
    value = _str(data, key, 500)
    try:
        parsed = urlparse(value)
    except ValueError:
        raise PreferenceError(f"{key} 不是合法的链接") from None
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise PreferenceError(f"{key} 必须是 http/https 链接")
    if public_only:
        authority = parsed.netloc
        if (
            not authority.isascii()
            or " " in value
            or not value.isprintable()
            or any(char in authority for char in "\\%@")
        ):
            raise PreferenceError(
                f"{key} 的主机部分只能是纯 ASCII，不能含用户名、反斜杠、% 编码或空白"
                "（国际化域名请写 xn-- 形式）"
            )
        if not _is_public_host(parsed.hostname or ""):
            raise PreferenceError(f"{key} 不能指向本机或内网地址")
    return value


def _printable(message: str) -> str:
    # 文件名或键名里的孤立代理字符无法编码成 UTF-8，直接 print 会让加载器自己崩溃
    return message.encode("utf-8", "backslashreplace").decode("utf-8")


def _issue(data: Dict) -> Dict:
    value = data.get("source_issue")
    if value is None:
        return {}
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise PreferenceError("source_issue 必须是正整数")
    return {"source_issue": value}


def validate_item(kind: str, data: Any) -> Dict[str, Any]:
    if not isinstance(data, dict):
        raise PreferenceError("顶层必须是 JSON 对象")
    unknown = set(data) - ALLOWED_KEYS[kind]
    if unknown:
        raise PreferenceError(f"未知字段: {', '.join(sorted(unknown))}")
    extra = _issue(data)

    if kind == "rule":
        keywords = data.get("keywords")
        if not isinstance(keywords, list) or not 1 <= len(keywords) <= MAX_KEYWORDS:
            raise PreferenceError(f"keywords 需要 1-{MAX_KEYWORDS} 个")
        cleaned = [_str({"keyword": k}, "keyword", 30) for k in keywords]
        delta = data.get("delta")
        if delta != "block" and (
            isinstance(delta, bool) or not isinstance(delta, int) or delta not in DELTAS
        ):
            raise PreferenceError('delta 只能是 5/10/20/-5/-10/-20 或 "block"')
        return {
            "keywords": cleaned,
            "delta": delta,
            "source": _str(data, "source", 60, required=False) or None,
            "note": _str(data, "note", 60, required=False),
            **extra,
        }
    if kind == "pref":
        return {"text": _str(data, "text", 200), **extra}
    if kind == "source_add":
        return {
            "title": _str(data, "title", 200),
            "xmlUrl": _url(data, "xmlUrl", public_only=True),
            "category": _str(data, "category", 30, required=False) or "用户添加",
            **extra,
        }
    if kind == "source_block":
        return {
            "title": _str(data, "title", 200, required=False),
            "xmlUrl": _url(data, "xmlUrl"),
            **extra,
        }
    raise PreferenceError(f"未知类型 {kind}")


def _layout_errors(root: Path) -> List[str]:
    errors: List[str] = []
    for entry in sorted(root.iterdir()):
        if entry.name in ROOT_ALLOWED or entry.name in IGNORED_NAMES:
            continue
        if entry.is_dir() and entry.name in {"rules", "prefs", "sources"}:
            continue
        errors.append(f"{entry.name}: 不允许的顶层条目")
    sources_dir = root / "sources"
    if sources_dir.is_dir():
        for entry in sorted(sources_dir.iterdir()):
            if entry.name in IGNORED_NAMES:
                continue
            if entry.is_dir() and entry.name in {"add", "block"}:
                continue
            errors.append(f"sources/{entry.name}: 不允许的条目")
    return errors


def scan_preferences(root) -> Tuple[Dict[str, List[Dict]], List[str]]:
    """扫描偏好目录，返回 (按类型分组的已校验条目, 错误列表)。目录不存在视为空。"""
    root = Path(root)
    items: Dict[str, List[Dict]] = {kind: [] for kind in KIND_DIRS.values()}
    if not root.is_dir():
        return items, []
    errors = _layout_errors(root)

    for rel, kind in KIND_DIRS.items():
        directory = root / rel
        if not directory.is_dir():
            continue
        for file in sorted(directory.iterdir()):
            label = f"{rel}/{file.name}"
            if file.name in IGNORED_NAMES:
                continue
            if file.is_dir() or file.suffix != ".json":
                errors.append(f"{label}: 只允许 .json 文件")
                continue
            if not ID_RE.match(file.stem):
                errors.append(f"{label}: id 不合法（需匹配 {ID_RE.pattern}）")
                continue
            try:
                item = validate_item(kind, json.loads(file.read_text(encoding="utf-8")))
            except PreferenceError as e:
                errors.append(f"{label}: {e}")
                continue
            except (OSError, ValueError, RecursionError) as e:
                errors.append(f"{label}: 无法解析: {e}")
                continue
            items[kind].append({"id": file.stem, **item})

    added = {i["xmlUrl"]: i["id"] for i in items["source_add"]}
    for blocked in items["source_block"]:
        if blocked["xmlUrl"] in added:
            errors.append(
                f"sources/block/{blocked['id']}.json: xmlUrl 同时出现在 "
                f"sources/add/{added[blocked['xmlUrl']]}.json 和 block 中"
            )
    if len(items["rule"]) > MAX_RULES:
        errors.append(f"规则数量 {len(items['rule'])} 超过上限 {MAX_RULES}")
    if len(items["pref"]) > MAX_PREFERENCES:
        errors.append(f"偏好数量 {len(items['pref'])} 超过上限 {MAX_PREFERENCES}")
    return items, [_printable(message) for message in errors]


@dataclass
class Preferences:
    score_rules: List[Dict] = field(default_factory=list)
    preferences: List[Dict] = field(default_factory=list)
    sources_add: List[Dict] = field(default_factory=list)
    sources_block: List[Dict] = field(default_factory=list)

    @property
    def data(self) -> Dict:
        """供 merge_sources 叠加使用。"""
        return {"sources_add": self.sources_add, "sources_block": self.sources_block}


def load_preferences(root=DEFAULT_PREFERENCES_DIR) -> Preferences:
    items, errors = scan_preferences(root)
    for message in errors:
        print(f"⚠️ 偏好文件问题: {message}")
    blocked = {i["xmlUrl"] for i in items["source_block"]}

    def by_id(entries: List[Dict]) -> List[Dict]:
        return sorted(entries, key=lambda entry: entry["id"])

    return Preferences(
        score_rules=by_id(items["rule"]),
        preferences=by_id(items["pref"]),
        sources_add=by_id([i for i in items["source_add"] if i["xmlUrl"] not in blocked]),
        sources_block=by_id(items["source_block"]),
    )
