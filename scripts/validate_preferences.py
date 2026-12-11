#!/usr/bin/env python3
"""校验 preferences/ 目录（仅标准库）。

用法：python scripts/validate_preferences.py [目录]
退出码：0 通过，1 有问题。
"""

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from src.feedback.preferences import DEFAULT_PREFERENCES_DIR, scan_preferences  # noqa: E402


def main(argv=None) -> int:
    args = sys.argv[1:] if argv is None else list(argv)
    root = args[0] if args else str(REPO_ROOT / DEFAULT_PREFERENCES_DIR)
    items, errors = scan_preferences(root)
    for message in errors:
        print(f"❌ {message}")
    if errors:
        print(f"校验失败：{len(errors)} 个问题")
        return 1
    print(
        "✅ 偏好校验通过：规则 {} / 偏好 {} / 新增源 {} / 屏蔽源 {}".format(
            len(items["rule"]),
            len(items["pref"]),
            len(items["source_add"]),
            len(items["source_block"]),
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
