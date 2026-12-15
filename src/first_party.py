"""一手来源白名单：加载名单，给条目打上 first_party 标记"""

from pathlib import Path
from typing import Dict, List, Set

DEFAULT_FIRST_PARTY_FILE = "resources/first_party_sources.txt"


def get_first_party_file(config: Dict) -> str:
    """白名单路径：sources.first_party_file，缺省用仓库自带的名单"""
    return config.get("sources", {}).get("first_party_file", DEFAULT_FIRST_PARTY_FILE)


def load_first_party_sources(path: str = DEFAULT_FIRST_PARTY_FILE) -> Set[str]:
    """读取白名单：一行一个订阅源名称，# 开头是注释。

    文件不存在或读不了时返回空集合（所有条目按二手处理），只打印警告，不中断推送。
    """
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        print(f"⚠️ 一手来源白名单读取失败（{path}: {e}），所有条目按二手处理")
        return set()

    names = set()
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            names.add(line)
    return names


def mark_first_party(entries: List[Dict], names: Set[str]) -> List[Dict]:
    """返回带 first_party 布尔字段的条目副本；订阅源名称在名单里为真"""
    return [
        {**entry, "first_party": (entry.get("source") or "").strip() in names}
        for entry in entries
    ]
