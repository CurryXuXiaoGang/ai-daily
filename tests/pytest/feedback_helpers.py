"""偏好文件测试辅助：按 preferences/ 约定布局写文件。"""

import json
from pathlib import Path


def rule(keywords, delta, source=None, note=""):
    return {"keywords": list(keywords), "delta": delta, "source": source, "note": note}


def _write(root: Path, rel: str, name: str, data: dict) -> None:
    directory = root / rel
    directory.mkdir(parents=True, exist_ok=True)
    (directory / f"{name}.json").write_text(
        json.dumps(data, ensure_ascii=False), encoding="utf-8"
    )


def write_preferences(root, *, rules=(), prefs=(), add=(), block=()) -> str:
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    for index, data in enumerate(rules, 1):
        _write(root, "rules", f"r-test-{index}", data)
    for index, data in enumerate(prefs, 1):
        _write(root, "prefs", f"p-test-{index}", data)
    for index, data in enumerate(add, 1):
        _write(root, "sources/add", f"s-test-{index}", data)
    for index, data in enumerate(block, 1):
        _write(root, "sources/block", f"b-test-{index}", data)
    return str(root)
