#!/usr/bin/env python3
"""从 Secrets Manager 拉取部署配置，写成 config.json 与 .env（权限 600）。

ai-daily/config 的内容原样写成 config.json（先校验是 JSON 对象）；
ai-daily/env 是 JSON 对象，逐键写成 KEY="value"（systemd EnvironmentFile 与 python-dotenv 都认）。
两个文件都校验通过后才写入，任何一个有问题都不留下半成品。
"""
import argparse
import json
import os
import re
import sys
from pathlib import Path

ENV_KEY = re.compile(r"^[A-Z_][A-Z0-9_]*$")


def parse_env_secret(text: str) -> str:
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise ValueError("env 密钥不是合法 JSON") from exc
    if not isinstance(data, dict) or not data:
        raise ValueError("env 密钥必须是非空 JSON 对象")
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


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config-secret", required=True)
    parser.add_argument("--env-secret", required=True)
    parser.add_argument("--project-dir", required=True)
    parser.add_argument("--region", default=None)
    args = parser.parse_args(argv)

    config_text = fetch_secret(args.config_secret, args.region)
    if not isinstance(json.loads(config_text), dict):
        raise ValueError(f"{args.config_secret} 必须是 JSON 对象（config.json）")
    env_text = parse_env_secret(fetch_secret(args.env_secret, args.region))

    project_dir = Path(args.project_dir)
    write_private_file(project_dir / "config.json", config_text)
    write_private_file(project_dir / ".env", env_text)
    print(f"✅ 已写入 {project_dir / 'config.json'} 与 {project_dir / '.env'}（权限 600）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
