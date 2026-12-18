#!/usr/bin/env python3
"""上传线上 config.json 之前先校验：python scripts/check_config.py <路径>，在仓库根目录运行。

用任务启动时同一套加载与合并规则检查，通过打印订阅源数量并返回 0，否则打印原因并返回 1。
"""
import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from _gen_schedule import render_schedules  # noqa: E402
from src.config import load_config, merge_sources  # noqa: E402
from src.main import MAX_FETCH_LOOKBACK_MINUTES  # noqa: E402


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("path", help="要校验的 config.json")
    args = parser.parse_args(argv)

    try:
        config = load_config(args.path)
        lookback = config["schedule"].get("fetch_lookback_minutes", 120)
        if lookback > MAX_FETCH_LOOKBACK_MINUTES:
            raise ValueError(
                f"schedule.fetch_lookback_minutes={lookback} 超过上限 {MAX_FETCH_LOOKBACK_MINUTES}"
            )
        base_opml = config["sources"].get("base_opml", "")
        if not Path(base_opml).is_file():
            raise ValueError(f"sources.base_opml 找不到: {base_opml!r}（要在仓库根目录运行）")
        render_schedules(config["schedule"])
        sources = merge_sources(config["sources"])
    except (ValueError, OSError) as e:
        print(f"❌ {e}")
        return 1
    except KeyError as e:
        print(f"❌ 配置里缺少 {e.args[0]!r}")
        return 1
    print(f"✅ 配置通过：合并后 {len(sources)} 个订阅源")
    return 0


if __name__ == "__main__":
    sys.exit(main())
