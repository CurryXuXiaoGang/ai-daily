"""S3 状态同步：news-data 与反馈游标。

仅当环境变量 STATE_BUCKET 存在时启用；未设置时所有入口都是 no-op，保持纯本地行为。
同步只增不删：每类文件只有一个写入方（fetch 写 fetch-/notify-/source-health-，push 写 push-），
旧文件由桶的生命周期规则过期。按内容 MD5 与 S3 的 ETag 比较，不依赖修改时间。
"""

import argparse
import hashlib
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable, Iterator, Optional

NEWS_PREFIX = "news-data/"
CURSOR_KEY = "feedback/cursor.json"
CONFIG_KEY = "config/config.json"
DEFAULT_NEWS_DIR = "news-data"


def state_bucket() -> Optional[str]:
    return (os.environ.get("STATE_BUCKET") or "").strip() or None


def is_fetch_file(name: str) -> bool:
    return name.startswith("fetch-") and name.endswith(".json")


def _client(*, fast: bool = False):
    """fast=True 用于游标镜像：超时短、重试少，避免拖住 Discord 事件循环。"""
    import boto3
    from botocore.config import Config

    region = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION")
    if fast:
        config = Config(
            connect_timeout=3,
            read_timeout=5,
            retries={"max_attempts": 2, "mode": "standard"},
        )
    else:
        config = Config(
            connect_timeout=5,
            read_timeout=30,
            retries={"max_attempts": 3, "mode": "standard"},
        )
    return boto3.client("s3", region_name=region, config=config)


def _md5(path: Path) -> str:
    digest = hashlib.md5(usedforsecurity=False)
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _list(client, bucket: str, prefix: str) -> Iterator[dict]:
    token = None
    while True:
        kwargs = {"Bucket": bucket, "Prefix": prefix}
        if token:
            kwargs["ContinuationToken"] = token
        response = client.list_objects_v2(**kwargs)
        yield from response.get("Contents", [])
        if not response.get("IsTruncated"):
            return
        token = response.get("NextContinuationToken")


def pull(
    bucket: str,
    prefix: str,
    local_dir,
    *,
    client=None,
    only: Optional[Callable[[str], bool]] = None,
) -> int:
    """下载 prefix 下本地缺失或内容不同的对象（只处理一层），返回下载数；不删除本地文件。"""
    client = client or _client()
    local_dir = Path(local_dir)
    count = 0
    for obj in _list(client, bucket, prefix):
        key = obj["Key"]
        name = key[len(prefix):]
        if not name or "/" in name:
            continue
        if only is not None and not only(name):
            continue
        target = local_dir / name
        if target.exists() and _md5(target) == obj["ETag"].strip('"'):
            continue
        body = client.get_object(Bucket=bucket, Key=key)["Body"].read()
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_bytes(body)
        os.replace(tmp, target)
        count += 1
    return count


def push(bucket: str, prefix: str, local_dir, *, client=None) -> int:
    """上传本地新增或内容变化的文件，返回上传数；不删除远端对象，忽略子目录与 *.tmp。"""
    client = client or _client()
    local_dir = Path(local_dir)
    if not local_dir.is_dir():
        return 0
    remote = {o["Key"]: o["ETag"].strip('"') for o in _list(client, bucket, prefix)}
    count = 0
    for path in sorted(local_dir.iterdir()):
        if not path.is_file() or path.name.endswith(".tmp"):
            continue
        key = prefix + path.name
        if remote.get(key) == _md5(path):
            continue
        client.put_object(Bucket=bucket, Key=key, Body=path.read_bytes())
        count += 1
    return count


def fetch_config(dest="config.json", *, client=None) -> bool:
    """从 S3 下载 config/config.json 写到本地（权限 600，原子写）。

    未设置 STATE_BUCKET 时返回 False（不创建 S3 客户端）；
    对象不存在时抛 RuntimeError；内容不是 JSON 对象时抛 RuntimeError。
    """
    bucket = state_bucket()
    if not bucket:
        return False
    from botocore.exceptions import ClientError

    client = client or _client()
    try:
        body = client.get_object(Bucket=bucket, Key=CONFIG_KEY)["Body"].read()
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") in ("NoSuchKey", "404"):
            raise RuntimeError(
                f"s3://{bucket}/{CONFIG_KEY} 不存在，请先上传部署用的 config.json：\n"
                f"  aws s3 cp config.aws.json s3://{bucket}/{CONFIG_KEY}"
            ) from exc
        raise
    try:
        parsed = json.loads(body)
    except (ValueError, UnicodeDecodeError) as exc:
        raise RuntimeError(f"s3://{bucket}/{CONFIG_KEY} 内容不是合法 JSON: {exc}") from exc
    if not isinstance(parsed, dict):
        raise RuntimeError(
            f"s3://{bucket}/{CONFIG_KEY} 必须是 JSON 对象，实际是 {type(parsed).__name__}"
        )
    target = Path(dest)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(body)
    os.chmod(tmp, 0o600)
    os.replace(tmp, target)
    return True


def upload_cursor(path, *, client=None) -> None:
    bucket = state_bucket()
    if not bucket:
        return
    client = client or _client(fast=True)
    client.put_object(Bucket=bucket, Key=CURSOR_KEY, Body=Path(path).read_bytes())


def restore_cursor(path, *, client=None) -> bool:
    """本地游标缺失时从 S3 下载；已存在则不动。返回是否下载了文件。"""
    bucket = state_bucket()
    if not bucket or Path(path).exists():
        return False
    from botocore.exceptions import ClientError

    client = client or _client(fast=True)
    try:
        body = client.get_object(Bucket=bucket, Key=CURSOR_KEY)["Body"].read()
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") in ("NoSuchKey", "404"):
            return False
        raise
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_bytes(body)
    os.replace(tmp, target)
    return True


# 单线程池保证同一进程内游标上传按提交顺序执行，且不阻塞 Discord 事件循环
_cursor_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="cursor-sync")


def _upload_cursor_safely(path) -> None:
    try:
        upload_cursor(path)
    except Exception as exc:
        print(f"⚠️ 游标上传 S3 失败（本地已保存）: {exc}")


def upload_cursor_async(path) -> None:
    if state_bucket():
        _cursor_pool.submit(_upload_cursor_safely, path)


def flush_cursor_uploads() -> None:
    _cursor_pool.submit(lambda: None).result()


def _configured_cursor_file() -> str:
    from src.feedback.cursor import DEFAULT_CURSOR_FILE

    try:
        with open("config.json", encoding="utf-8") as f:
            return json.load(f).get("feedback", {}).get("cursor_file") or DEFAULT_CURSOR_FILE
    except (OSError, ValueError):
        return DEFAULT_CURSOR_FILE


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m src.state_sync")
    sub = parser.add_subparsers(dest="command", required=True)
    fc_parser = sub.add_parser("fetch-config", help="从 S3 下载 config/config.json")
    fc_parser.add_argument("--out", default="config.json", help="写入路径（默认 config.json）")
    pull_parser = sub.add_parser("pull", help="从 S3 下载 news-data/")
    pull_parser.add_argument("--dir", default=DEFAULT_NEWS_DIR)
    pull_parser.add_argument("--only-fetch", action="store_true", help="只下载 fetch-*.json")
    push_parser = sub.add_parser("push", help="上传 news-data/ 中变化的文件")
    push_parser.add_argument("--dir", default=DEFAULT_NEWS_DIR)
    cursor_parser = sub.add_parser("restore-cursor", help="本地游标缺失时从 S3 恢复")
    cursor_parser.add_argument("--cursor-file", default=None)
    args = parser.parse_args(argv)

    bucket = state_bucket()
    if not bucket:
        print(f"ℹ️ 未设置 STATE_BUCKET，跳过 {args.command}")
        return 0
    try:
        if args.command == "fetch-config":
            fetched = fetch_config(args.out)
            if fetched:
                print(f"⬇️ 已从 s3://{bucket}/{CONFIG_KEY} 下载 config.json 到 {args.out}")
        elif args.command == "pull":
            only = is_fetch_file if args.only_fetch else None
            count = pull(bucket, NEWS_PREFIX, args.dir, only=only)
            print(f"⬇️ 从 s3://{bucket}/{NEWS_PREFIX} 下载 {count} 个文件")
        elif args.command == "push":
            count = push(bucket, NEWS_PREFIX, args.dir)
            print(f"⬆️ 向 s3://{bucket}/{NEWS_PREFIX} 上传 {count} 个文件")
        else:
            path = args.cursor_file or _configured_cursor_file()
            restored = restore_cursor(path)
            print(f"🔁 游标{'已从 S3 恢复' if restored else '无需恢复'}: {path}")
    except Exception as exc:
        print(f"❌ S3 同步失败 ({args.command}): {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
