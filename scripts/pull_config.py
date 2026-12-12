#!/usr/bin/env python3
"""从 S3 拉取 config.json，从 common_secret 取 Discord bot token，写 config.json 与 .env（权限 600）。

config/config.json 从状态桶读出，原样写成 config.json（先校验是 JSON 对象）；
从 common_secret 取 aidaily_discord_bot_token 键，连同 STATE_BUCKET、AWS_DEFAULT_REGION
一起写成 KEY="value" 格式的 .env（systemd EnvironmentFile 与 python-dotenv 都认）。
两个文件都校验通过后才写入，任何一个有问题都不留下半成品。
"""
import argparse
import json
import os
import re
import sys
from pathlib import Path

ENV_KEY = re.compile(r"^[A-Z_][A-Z0-9_]*$")
CONFIG_S3_KEY = "config/config.json"


def render_env_dict(data: dict) -> str:
    """把 dict 渲染成 KEY="value"\n 格式（\\ 与 " 转义，键名校验）。"""
    if not isinstance(data, dict) or not data:
        raise ValueError("env 数据必须是非空 dict")
    lines = []
    for key, value in data.items():
        if not ENV_KEY.match(key):
            raise ValueError(f"非法环境变量名: {key!r}")
        if not isinstance(value, str) or "\n" in value or "\r" in value:
            raise ValueError(f"{key} 的值必须是单行字符串")
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        lines.append(f'{key}="{escaped}"')
    return "\n".join(lines) + "\n"


def write_private_file(path, text: str) -> None:
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def fetch_secret(secret_id: str, region) -> str:
    import boto3

    client = boto3.client("secretsmanager", region_name=region)
    value = client.get_secret_value(SecretId=secret_id).get("SecretString")
    if not value or not value.strip():
        raise RuntimeError(f"{secret_id} 没有纯文本内容")
    return value


def fetch_s3_text(bucket: str, key: str, region) -> str:
    import boto3

    client = boto3.client("s3", region_name=region)
    body = client.get_object(Bucket=bucket, Key=key)["Body"].read()
    return body.decode("utf-8")


def account_id(region) -> str:
    import boto3

    client = boto3.client("sts", region_name=region)
    return client.get_caller_identity()["Account"]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--secret-id", required=True, help="common_secret 密钥名")
    parser.add_argument("--project-dir", required=True, help="写入 config.json 和 .env 的目录")
    parser.add_argument("--region", default=None, help="AWS 区域（可选）")
    parser.add_argument("--bucket", default=None, help="状态桶名（可选，缺省时自动计算）")
    args = parser.parse_args(argv)

    # 确定桶名
    bucket = args.bucket
    if not bucket:
        if not args.region:
            print(
                "❌ 缺少 --bucket，自动计算需要 --region；请提供其中一个",
                file=sys.stderr,
            )
            sys.exit(1)
        acct = account_id(args.region)
        bucket = f"ai-daily-{acct}-{args.region}"

    # 从 S3 拉取 config.json
    config_text = fetch_s3_text(bucket, CONFIG_S3_KEY, args.region)
    try:
        config_obj = json.loads(config_text)
    except ValueError as exc:
        raise RuntimeError(f"s3://{bucket}/{CONFIG_S3_KEY} 不是合法 JSON: {exc}") from exc
    if not isinstance(config_obj, dict):
        raise RuntimeError(f"s3://{bucket}/{CONFIG_S3_KEY} 必须是 JSON 对象")

    # 从密钥取 Discord bot token
    secret_text = fetch_secret(args.secret_id, args.region)
    try:
        secret_data = json.loads(secret_text)
    except ValueError as exc:
        raise RuntimeError(f"{args.secret_id} 不是合法 JSON: {exc}") from exc
    if not isinstance(secret_data, dict):
        raise RuntimeError(f"{args.secret_id} 必须是 JSON 对象")

    bot_token = secret_data.get("aidaily_discord_bot_token")
    if not bot_token or not isinstance(bot_token, str) or "\n" in bot_token or "\r" in bot_token:
        raise RuntimeError(
            f"{args.secret_id} 里缺少有效的 aidaily_discord_bot_token 键（非空单行字符串）"
        )

    # 构建 .env 内容
    env_dict: dict = {}
    env_dict["DISCORD_BOT_TOKEN"] = bot_token
    env_dict["STATE_BUCKET"] = bucket
    if args.region:
        env_dict["AWS_DEFAULT_REGION"] = args.region
    env_text = render_env_dict(env_dict)

    # 两者都校验通过才写入
    project_dir = Path(args.project_dir)
    write_private_file(project_dir / "config.json", config_text)
    write_private_file(project_dir / ".env", env_text)
    print(f"✅ 已写入 {project_dir / 'config.json'} 与 {project_dir / '.env'}（权限 600）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
