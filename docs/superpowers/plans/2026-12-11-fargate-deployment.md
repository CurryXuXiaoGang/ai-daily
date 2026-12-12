# Fargate 部署 Implementation Plan

> **状态：已完成并归档（2026-12-12）。** 复选框执行时没有逐项勾选，实际进度与验收结果见 [`docs/plan.md`](../../plan.md) 的 2026-12-12 开发进度；此文档只作实施过程的记录，不再更新。

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把 fetch / push 部署成 Fargate 上的定时一次性任务（状态放 S3），反馈服务常驻在 Lightsail 实例 `curry` 上（可被擦掉重建），合并到 `main` 后自动构建并部署。

**Architecture:** 应用新增 `src/state_sync.py`（S3 同步 + 游标镜像，未设置 `STATE_BUCKET` 时是 no-op）；Fargate 镜像用入口脚本"拉状态 → 跑任务 → 回传状态"；EventBridge Scheduler 的调度由 `scripts/_gen_schedule.py` 从 `config.json` 渲染进 CloudFormation 模板；Lightsail 由幂等的 bootstrap 脚本从 Secrets Manager 拉配置并安装 systemd 单元；GitHub Actions 通过 OIDC 构建镜像并用 CloudFormation 服务角色部署。

**Tech Stack:** Python 3.12、boto3、pytest、PyYAML（仅测试）、Docker（ARM64）、CloudFormation、EventBridge Scheduler、ECS Fargate、S3、Secrets Manager、systemd、GitHub Actions。

**Spec:** `docs/superpowers/specs/2026-12-11-fargate-deployment-design.md`

## Global Constraints

- Python `>=3.12`；**不新增任何 Python 依赖**（boto3、PyYAML 已在 `requirements.txt` / `pyproject.toml`）。
- 新代码用 `from src.xxx import ...`；新测试放 `tests/pytest/test_*.py`，辅助模块放 `tests/pytest/` 下并用 `from tests.pytest.xxx import ...`；测试全程无网络、无真实 AWS / Discord / GitHub / docker。
- 在仓库根目录运行测试：`.venv/bin/python3 -m pytest tests/pytest -q`。
- `STATE_BUCKET` 环境变量未设置时，`state_sync` 的所有入口都是 no-op（打印一行跳过信息、返回成功），应用保持现有纯本地行为。
- S3 布局：`news-data/`（`fetch-*.json`、`push-*.md`、`notify-*.md`，桶生命周期 8 天过期）、`feedback/cursor.json`（不过期）。同步**只增不删**，按内容 MD5 与 ETag 比较。
- 名称（逐字使用）：CloudFormation 栈 `ai-daily-app`（应用）与 `ai-daily-ci`（管理员一次性）；ECR 仓库 `ai-daily`；日志组 `/ecs/ai-daily`（保留 30 天）；桶 `ai-daily-<account-id>-<region>`；密钥 `ai-daily/config`、`ai-daily/env`、`ai-daily/llm-key`；IAM 用户与 Linux 用户 `aidaily`；部署角色 `ai-daily-github-deploy`；CloudFormation 服务角色 `ai-daily-cfn-service`；容器名 `app`；Lightsail 目录 `/opt/ai-daily`；systemd 单元名与 journald 命名空间沿用 `dnews`。
- Fargate 任务：ARM64、0.5 vCPU / 1 GB、`AssignPublicIp: ENABLED`、复用集群与任务安全组；集群名、安全组 ID、子网 ID 全部作为栈参数传入（不用 `ImportValue`）。
- `push_cron` 只支持 minute / hour 字段；时区沿用 `scripts/_gen_units.py` 的 `timezone_name`（`Etc/GMT-N` / `UTC`）；`timezone_hours` 省略时 Scheduler 用 `UTC`（容器系统时区即 UTC）。
- 仓库里不得出现：账号 ID、子网 / 安全组 ID、密钥值、公司内部网关或 SSO 信息。真实值只放 Secrets Manager 与 GitHub Actions 变量。
- 项目规则：代码或配置变更必须同步 `docs/`；产品决策与进度写入 `docs/plan.md` 的"技术决策记录"和"开发进度"。
- **基础设施操作（Task 11）会修改共享的 AWS / GitHub 设置：每一步执行前必须向用户确认，不得自行批量执行。**

## Preflight（开始前执行一次）

- [ ] **Step 1: 建实施分支**

Run: `git switch -c feat/fargate-deployment`（从当前含 spec 与本计划的分支切出；若文档已合并到 `main`，则从最新 `origin/main` 切出）

- [ ] **Step 2: 记录基线**

Run: `.venv/bin/python3 -m pytest tests/pytest -q 2>&1 | tail -4`
Expected: `2 failed, <N> passed`，失败的是 `test_main.py::TestMainStartup` 两个既有用例。之后每个 Task 只要求"不新增失败"。

## File Structure

| 文件 | 动作 | 职责 |
|---|---|---|
| `src/state_sync.py` | 新建 | S3 同步（pull / push）、游标镜像与恢复、命令行入口 |
| `src/feedback/cursor.py` | 修改 | `save_cursor` 写成功后异步镜像到 S3 |
| `scripts/_gen_schedule.py` | 新建 | 从 `config.json` 的 `schedule` 渲染 Scheduler 资源进 CFN 模板 |
| `Dockerfile`、`.dockerignore`、`docker/entrypoint.sh` | 新建 | Fargate 镜像与入口 |
| `deploy/fargate/template.yaml` | 新建 | 应用栈 `ai-daily-app` |
| `deploy/fargate/ci.yaml` | 新建 | 管理员栈 `ai-daily-ci`：ECR、部署角色、服务角色 |
| `deploy/fargate/README.md` | 新建 | 上线与运维手册 |
| `systemd/dnews-feedback-sync.{service,timer}.tmpl` | 新建 | Lightsail 同步单元 |
| `systemd/dnews-feedback.service.tmpl` | 修改 | 启动前恢复游标 |
| `scripts/_gen_units.py` | 修改 | 增加 `--only-feedback` |
| `scripts/feedback_sync.py` | 新建 | 周期同步：S3 fetch 文件 + git pull + 重启标记 |
| `scripts/pull_config.py` | 新建 | 从 Secrets Manager 写 `config.json` 与 `.env` |
| `scripts/bootstrap-feedback.sh` | 新建 | Lightsail 幂等部署 |
| `.github/workflows/deploy-fargate.yml`、`docker-build.yml` | 新建 | 合并后部署 / PR 上构建检查 |
| `tests/pytest/s3_fake.py`、`cfn_helpers.py` | 新建 | 测试辅助：内存 S3、CFN YAML 加载器 |
| `docs/tech-spec.md`、`docs/plan.md`、`README.md`、`docs/agent-playbook.md`、`.gitignore` | 修改 | 文档与忽略规则同步 |

---

### Task 1: S3 状态同步（`src/state_sync.py`）

**Files:**
- Create: `tests/pytest/s3_fake.py`
- Create: `tests/pytest/test_state_sync.py`
- Create: `src/state_sync.py`

**Interfaces:**
- Consumes: 无。
- Produces（后续任务依赖这些精确签名）：
  - 常量 `NEWS_PREFIX = "news-data/"`、`CURSOR_KEY = "feedback/cursor.json"`、`DEFAULT_NEWS_DIR = "news-data"`
  - `state_bucket() -> Optional[str]`
  - `is_fetch_file(name: str) -> bool`
  - `pull(bucket, prefix, local_dir, *, client=None, only=None) -> int`
  - `push(bucket, prefix, local_dir, *, client=None) -> int`
  - `upload_cursor(path, *, client=None) -> None`
  - `restore_cursor(path, *, client=None) -> bool`
  - `upload_cursor_async(path) -> None`、`flush_cursor_uploads() -> None`
  - `main(argv=None) -> int`，子命令 `pull [--dir D] [--only-fetch]`、`push [--dir D]`、`restore-cursor [--cursor-file F]`
  - `_client(*, fast: bool = False)`（测试通过 `monkeypatch.setattr(state_sync, "_client", lambda **kw: fake)` 替换）

- [ ] **Step 1: 写内存 S3 桩**

Create `tests/pytest/s3_fake.py`:

```python
"""内存版 S3 客户端桩：只实现 state_sync 用到的三个方法，分页大小为 2 以覆盖翻页。"""

import hashlib
import io

from botocore.exceptions import ClientError


class FakeS3:
    PAGE = 2

    def __init__(self, objects=None):
        self.objects = dict(objects or {})
        self.get_calls = []
        self.put_calls = []

    @staticmethod
    def etag(body: bytes) -> str:
        return hashlib.md5(body).hexdigest()

    def list_objects_v2(self, Bucket, Prefix="", ContinuationToken=None):
        keys = sorted(k for k in self.objects if k.startswith(Prefix))
        start = int(ContinuationToken or 0)
        page = keys[start : start + self.PAGE]
        truncated = start + self.PAGE < len(keys)
        response = {"IsTruncated": truncated}
        if page:
            response["Contents"] = [
                {"Key": k, "ETag": f'"{self.etag(self.objects[k])}"'} for k in page
            ]
        if truncated:
            response["NextContinuationToken"] = str(start + self.PAGE)
        return response

    def get_object(self, Bucket, Key):
        self.get_calls.append(Key)
        if Key not in self.objects:
            raise ClientError(
                {"Error": {"Code": "NoSuchKey", "Message": "missing"}}, "GetObject"
            )
        return {"Body": io.BytesIO(self.objects[Key])}

    def put_object(self, Bucket, Key, Body):
        self.put_calls.append(Key)
        self.objects[Key] = Body
```

- [ ] **Step 2: 写失败的测试**

Create `tests/pytest/test_state_sync.py`:

```python
"""S3 状态同步测试：全部用内存桩，无网络、无真实 AWS"""

import json

import pytest

from src import state_sync
from tests.pytest.s3_fake import FakeS3

BUCKET = "bkt"
CURSOR = "feedback/cursor.json"


class TestStateBucket:
    def test_unset_is_none(self, monkeypatch):
        monkeypatch.delenv("STATE_BUCKET", raising=False)
        assert state_sync.state_bucket() is None

    def test_blank_is_none(self, monkeypatch):
        monkeypatch.setenv("STATE_BUCKET", "   ")
        assert state_sync.state_bucket() is None

    def test_value_is_stripped(self, monkeypatch):
        monkeypatch.setenv("STATE_BUCKET", " my-bucket ")
        assert state_sync.state_bucket() == "my-bucket"


class TestIsFetchFile:
    def test_matches_only_fetch_json(self):
        assert state_sync.is_fetch_file("fetch-2026-12-10.json")
        assert not state_sync.is_fetch_file("push-2026-12-10.md")
        assert not state_sync.is_fetch_file("fetch-2026-12-10.json.tmp")


class TestPull:
    def test_downloads_missing_files(self, tmp_path):
        s3 = FakeS3({"news-data/fetch-a.json": b"[1]", "news-data/push-a.md": b"x"})
        assert state_sync.pull(BUCKET, "news-data/", tmp_path, client=s3) == 2
        assert (tmp_path / "fetch-a.json").read_bytes() == b"[1]"
        assert (tmp_path / "push-a.md").read_bytes() == b"x"

    def test_creates_target_directory(self, tmp_path):
        s3 = FakeS3({"news-data/a.json": b"1"})
        target = tmp_path / "deep" / "news-data"
        state_sync.pull(BUCKET, "news-data/", target, client=s3)
        assert (target / "a.json").read_bytes() == b"1"

    def test_skips_identical_files(self, tmp_path):
        s3 = FakeS3({"news-data/a.json": b"same"})
        (tmp_path / "a.json").write_bytes(b"same")
        assert state_sync.pull(BUCKET, "news-data/", tmp_path, client=s3) == 0
        assert s3.get_calls == []

    def test_overwrites_changed_files(self, tmp_path):
        s3 = FakeS3({"news-data/a.json": b"remote"})
        (tmp_path / "a.json").write_bytes(b"local")
        assert state_sync.pull(BUCKET, "news-data/", tmp_path, client=s3) == 1
        assert (tmp_path / "a.json").read_bytes() == b"remote"

    def test_never_deletes_local_files(self, tmp_path):
        s3 = FakeS3({"news-data/a.json": b"1"})
        (tmp_path / "local-only.md").write_bytes(b"keep")
        state_sync.pull(BUCKET, "news-data/", tmp_path, client=s3)
        assert (tmp_path / "local-only.md").read_bytes() == b"keep"

    def test_ignores_nested_keys_and_folder_marker(self, tmp_path):
        s3 = FakeS3(
            {
                "news-data/": b"",
                "news-data/sub/x.json": b"1",
                "news-data/ok.json": b"2",
            }
        )
        assert state_sync.pull(BUCKET, "news-data/", tmp_path, client=s3) == 1
        assert sorted(p.name for p in tmp_path.iterdir()) == ["ok.json"]

    def test_only_filter(self, tmp_path):
        s3 = FakeS3({"news-data/fetch-a.json": b"1", "news-data/push-a.md": b"2"})
        count = state_sync.pull(
            BUCKET, "news-data/", tmp_path, client=s3, only=state_sync.is_fetch_file
        )
        assert count == 1
        assert [p.name for p in tmp_path.iterdir()] == ["fetch-a.json"]

    def test_paginates(self, tmp_path):
        s3 = FakeS3({f"news-data/f{i}.json": str(i).encode() for i in range(5)})
        assert state_sync.pull(BUCKET, "news-data/", tmp_path, client=s3) == 5


class TestPush:
    def test_uploads_new_and_changed_files_only(self, tmp_path):
        s3 = FakeS3({"news-data/same.json": b"s", "news-data/old.json": b"old"})
        (tmp_path / "same.json").write_bytes(b"s")
        (tmp_path / "old.json").write_bytes(b"new")
        (tmp_path / "fresh.md").write_bytes(b"f")
        assert state_sync.push(BUCKET, "news-data/", tmp_path, client=s3) == 2
        assert sorted(s3.put_calls) == ["news-data/fresh.md", "news-data/old.json"]
        assert s3.objects["news-data/old.json"] == b"new"

    def test_ignores_tmp_files_and_directories(self, tmp_path):
        s3 = FakeS3()
        (tmp_path / "a.json.tmp").write_bytes(b"partial")
        (tmp_path / "sub").mkdir()
        (tmp_path / "ok.json").write_bytes(b"1")
        assert state_sync.push(BUCKET, "news-data/", tmp_path, client=s3) == 1
        assert s3.put_calls == ["news-data/ok.json"]

    def test_never_deletes_remote_objects(self, tmp_path):
        s3 = FakeS3({"news-data/remote-only.json": b"keep"})
        (tmp_path / "a.json").write_bytes(b"1")
        state_sync.push(BUCKET, "news-data/", tmp_path, client=s3)
        assert s3.objects["news-data/remote-only.json"] == b"keep"

    def test_missing_directory_uploads_nothing(self, tmp_path):
        s3 = FakeS3()
        assert state_sync.push(BUCKET, "news-data/", tmp_path / "nope", client=s3) == 0

    def test_pull_then_push_uploads_nothing(self, tmp_path):
        s3 = FakeS3({"news-data/a.json": b"1", "news-data/b.md": b"2"})
        state_sync.pull(BUCKET, "news-data/", tmp_path, client=s3)
        assert state_sync.push(BUCKET, "news-data/", tmp_path, client=s3) == 0
        assert s3.put_calls == []


class TestCursor:
    def test_upload_is_noop_without_bucket(self, tmp_path, monkeypatch):
        monkeypatch.delenv("STATE_BUCKET", raising=False)
        path = tmp_path / "c.json"
        path.write_text("{}")
        s3 = FakeS3()
        state_sync.upload_cursor(path, client=s3)
        assert s3.put_calls == []

    def test_upload_puts_file_content(self, tmp_path, monkeypatch):
        monkeypatch.setenv("STATE_BUCKET", BUCKET)
        path = tmp_path / "c.json"
        path.write_bytes(b'{"last_msg_id": "5"}')
        s3 = FakeS3()
        state_sync.upload_cursor(path, client=s3)
        assert s3.objects[CURSOR] == b'{"last_msg_id": "5"}'

    def test_restore_writes_when_local_missing(self, tmp_path, monkeypatch):
        monkeypatch.setenv("STATE_BUCKET", BUCKET)
        s3 = FakeS3({CURSOR: b'{"last_msg_id": "9"}'})
        path = tmp_path / "sub" / "c.json"
        assert state_sync.restore_cursor(path, client=s3) is True
        assert path.read_bytes() == b'{"last_msg_id": "9"}'

    def test_restore_keeps_existing_local_file(self, tmp_path, monkeypatch):
        monkeypatch.setenv("STATE_BUCKET", BUCKET)
        s3 = FakeS3({CURSOR: b"remote"})
        path = tmp_path / "c.json"
        path.write_bytes(b"local")
        assert state_sync.restore_cursor(path, client=s3) is False
        assert path.read_bytes() == b"local"
        assert s3.get_calls == []

    def test_restore_returns_false_when_remote_missing(self, tmp_path, monkeypatch):
        monkeypatch.setenv("STATE_BUCKET", BUCKET)
        path = tmp_path / "c.json"
        assert state_sync.restore_cursor(path, client=FakeS3()) is False
        assert not path.exists()

    def test_restore_is_noop_without_bucket(self, tmp_path, monkeypatch):
        monkeypatch.delenv("STATE_BUCKET", raising=False)
        s3 = FakeS3({CURSOR: b"x"})
        assert state_sync.restore_cursor(tmp_path / "c.json", client=s3) is False
        assert s3.get_calls == []


class TestCli:
    def test_unset_bucket_skips_without_touching_aws(self, monkeypatch, capsys):
        monkeypatch.delenv("STATE_BUCKET", raising=False)
        monkeypatch.setattr(
            state_sync, "_client", lambda **kw: pytest.fail("不应创建 S3 客户端")
        )
        assert state_sync.main(["pull"]) == 0
        assert "STATE_BUCKET" in capsys.readouterr().out

    def test_pull_then_push(self, tmp_path, monkeypatch):
        s3 = FakeS3({"news-data/fetch-2026-12-10.json": b"[]", "news-data/push-x.md": b"p"})
        monkeypatch.setenv("STATE_BUCKET", BUCKET)
        monkeypatch.setattr(state_sync, "_client", lambda **kw: s3)
        assert state_sync.main(["pull", "--dir", str(tmp_path)]) == 0
        assert (tmp_path / "push-x.md").read_bytes() == b"p"
        (tmp_path / "notify-1.md").write_text("n")
        assert state_sync.main(["push", "--dir", str(tmp_path)]) == 0
        assert s3.objects["news-data/notify-1.md"] == b"n"

    def test_only_fetch_flag(self, tmp_path, monkeypatch):
        s3 = FakeS3({"news-data/fetch-a.json": b"1", "news-data/push-a.md": b"2"})
        monkeypatch.setenv("STATE_BUCKET", BUCKET)
        monkeypatch.setattr(state_sync, "_client", lambda **kw: s3)
        assert state_sync.main(["pull", "--dir", str(tmp_path), "--only-fetch"]) == 0
        assert [p.name for p in tmp_path.iterdir()] == ["fetch-a.json"]

    def test_failure_returns_one_and_reports_on_stderr(self, tmp_path, monkeypatch, capsys):
        class Boom(FakeS3):
            def list_objects_v2(self, **kwargs):
                raise RuntimeError("s3 down")

        monkeypatch.setenv("STATE_BUCKET", BUCKET)
        monkeypatch.setattr(state_sync, "_client", lambda **kw: Boom())
        assert state_sync.main(["pull", "--dir", str(tmp_path)]) == 1
        assert "s3 down" in capsys.readouterr().err

    def test_restore_cursor_uses_configured_path(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        (tmp_path / "config.json").write_text(
            json.dumps({"feedback": {"cursor_file": "state/cur.json"}})
        )
        s3 = FakeS3({CURSOR: b'{"last_msg_id": "9"}'})
        monkeypatch.setenv("STATE_BUCKET", BUCKET)
        monkeypatch.setattr(state_sync, "_client", lambda **kw: s3)
        assert state_sync.main(["restore-cursor"]) == 0
        assert (tmp_path / "state" / "cur.json").read_bytes() == b'{"last_msg_id": "9"}'
```

- [ ] **Step 3: 运行测试确认失败**

Run: `.venv/bin/python3 -m pytest tests/pytest/test_state_sync.py -q 2>&1 | tail -5`
Expected: FAIL，`ImportError: cannot import name 'state_sync' from 'src'`（或 `ModuleNotFoundError`）。

- [ ] **Step 4: 实现 `src/state_sync.py`**

Create `src/state_sync.py`:

```python
"""S3 状态同步：news-data 与反馈游标。

仅当环境变量 STATE_BUCKET 存在时启用；未设置时所有入口都是 no-op，保持纯本地行为。
同步只增不删：每类文件只有一个写入方（fetch 写 fetch-/notify-，push 写 push-），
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
        if args.command == "pull":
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
```

- [ ] **Step 5: 运行测试确认通过**

Run: `.venv/bin/python3 -m pytest tests/pytest/test_state_sync.py -q 2>&1 | tail -3`
Expected: 全部通过（约 27 个）。

- [ ] **Step 6: Commit**

```bash
git add tests/pytest/s3_fake.py tests/pytest/test_state_sync.py src/state_sync.py
git commit -m "feat(deploy): S3 状态同步与游标镜像（STATE_BUCKET 未设置时为 no-op）"
```

---

### Task 2: 游标写入后镜像到 S3（`src/feedback/cursor.py`）

**Files:**
- Modify: `src/feedback/cursor.py`
- Modify (append): `tests/pytest/test_feedback_cursor.py`

**Interfaces:**
- Consumes: Task 1 的 `upload_cursor_async(path)`、`flush_cursor_uploads()`、`_client`。
- Produces: `save_cursor(path, msg_id)` 行为扩展——写本地成功后（且仅当游标前进时）调用 `upload_cursor_async(file)`；对外签名不变。

- [ ] **Step 1: 写失败的测试**

Append to `tests/pytest/test_feedback_cursor.py`（文件顶部已有 `import json`，在文件最前面的 import 区追加 `import pytest`、`from src import state_sync`、`from tests.pytest.s3_fake import FakeS3`；把下面的内容追加到文件末尾）：

```python
@pytest.fixture
def fake_s3(monkeypatch):
    s3 = FakeS3()
    monkeypatch.setenv("STATE_BUCKET", "bkt")
    monkeypatch.setattr(state_sync, "_client", lambda **kw: s3)
    return s3


def test_save_mirrors_cursor_to_s3(fake_s3, tmp_path):
    path = tmp_path / "cursor.json"
    save_cursor(path, "1234")
    state_sync.flush_cursor_uploads()
    assert fake_s3.objects["feedback/cursor.json"] == path.read_bytes()


def test_backwards_save_is_not_mirrored(fake_s3, tmp_path):
    path = tmp_path / "cursor.json"
    save_cursor(path, "100")
    save_cursor(path, "50")
    state_sync.flush_cursor_uploads()
    assert fake_s3.put_calls == ["feedback/cursor.json"]


def test_without_bucket_s3_is_never_touched(monkeypatch, tmp_path):
    monkeypatch.delenv("STATE_BUCKET", raising=False)
    monkeypatch.setattr(
        state_sync, "_client", lambda **kw: pytest.fail("不应创建 S3 客户端")
    )
    path = tmp_path / "cursor.json"
    save_cursor(path, "7")
    state_sync.flush_cursor_uploads()
    assert load_cursor(path) == 7


def test_upload_failure_is_only_a_warning(fake_s3, tmp_path, capsys):
    def boom(**kwargs):
        raise RuntimeError("s3 down")

    fake_s3.put_object = boom
    path = tmp_path / "cursor.json"
    save_cursor(path, "7")
    state_sync.flush_cursor_uploads()
    assert load_cursor(path) == 7
    assert "游标上传 S3 失败" in capsys.readouterr().out
```

- [ ] **Step 2: 运行测试确认失败**

Run: `.venv/bin/python3 -m pytest tests/pytest/test_feedback_cursor.py -q 2>&1 | tail -6`
Expected: `test_save_mirrors_cursor_to_s3` 失败（`KeyError: 'feedback/cursor.json'`），其余新增用例中凡依赖镜像的也失败。

- [ ] **Step 3: 实现**

Modify `src/feedback/cursor.py`：在 import 区加入一行，并把 `save_cursor` 改成下面的完整版本（`load_cursor` 与常量不动）：

```python
from src.state_sync import upload_cursor_async
```

```python
def save_cursor(path, msg_id) -> None:
    """只前进不后退：新值不大于现有游标时不写。写成功后异步镜像到 S3（仅设置了 STATE_BUCKET 时）。"""
    current = load_cursor(path)
    if current is not None and int(msg_id) <= current:
        return
    file = Path(path)
    file.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=file.parent, prefix=file.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"last_msg_id": str(msg_id)}, f)
        os.replace(tmp, file)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    upload_cursor_async(file)
```

- [ ] **Step 4: 运行测试确认通过**

Run: `.venv/bin/python3 -m pytest tests/pytest/test_feedback_cursor.py tests/pytest/test_state_sync.py tests/pytest/test_feedback_handler.py tests/pytest/test_feedback_bot.py -q 2>&1 | tail -3`
Expected: 全部通过（既有游标与 handler 测试不受影响）。

- [ ] **Step 5: Commit**

```bash
git add src/feedback/cursor.py tests/pytest/test_feedback_cursor.py
git commit -m "feat(feedback): 游标写入后异步镜像到 S3，失败只警告"
```

---

### Task 3: 调度渲染（`scripts/_gen_schedule.py`）

**Files:**
- Create: `tests/pytest/cfn_helpers.py`
- Create: `tests/pytest/test_gen_schedule.py`
- Create: `scripts/_gen_schedule.py`

**Interfaces:**
- Consumes: `scripts/_gen_units.py` 的 `timezone_name(hours)`（`0 → "UTC"`，`8 → "Etc/GMT-8"`，非法值抛 `ValueError`，错误信息含 `timezone_hours`）。
- Produces（Task 5、Task 9 依赖）：
  - `SCHEDULES_MARKER = "  # {{SCHEDULES}}"`（模板里必须恰有一行这样的标记，位于 `Resources:` 下，缩进 2 空格）
  - `fetch_rate(minutes) -> str`、`push_cron_expression(expr) -> str`、`schedule_timezone(hours) -> str`
  - `render_schedules(schedule: dict) -> str`：返回 `FetchSchedule`、`PushSchedule1..N` 的 YAML 资源块（缩进 2 空格）
  - `render_template(template_text: str, schedule: dict) -> str`
  - `main(argv=None) -> int`，参数 `--config`、`--template`、`--output`
  - 渲染出的资源引用模板里必须存在的名字：条件 `SchedulesOn`、参数 `ClusterName` / `SubnetIds` / `TaskSecurityGroupId`、资源 `SchedulerRole`、`TaskDefinition`
  - 测试辅助 `tests.pytest.cfn_helpers.load_template(text) -> dict`：把 `!Ref x` 读成 `{"Ref": "x"}`，`!GetAtt A.B` 读成 `{"Fn::GetAtt": ["A", "B"]}`，其他 `!Tag v` 读成 `{"Fn::Tag": v}`

- [ ] **Step 1: 写 CFN YAML 加载辅助**

Create `tests/pytest/cfn_helpers.py`:

```python
"""测试辅助：把带 CloudFormation 短标签（!Ref、!Sub ...）的 YAML 读成普通字典。"""

import yaml


class CfnLoader(yaml.SafeLoader):
    pass


def _construct(loader, suffix, node):
    if isinstance(node, yaml.ScalarNode):
        value = loader.construct_scalar(node)
    elif isinstance(node, yaml.SequenceNode):
        value = loader.construct_sequence(node, deep=True)
    else:
        value = loader.construct_mapping(node, deep=True)
    if suffix == "Ref":
        return {"Ref": value}
    if suffix == "Condition":
        return {"Condition": value}
    if suffix == "GetAtt" and isinstance(value, str):
        value = value.split(".", 1)
    return {f"Fn::{suffix}": value}


CfnLoader.add_multi_constructor("!", _construct)


def load_template(text: str) -> dict:
    return yaml.load(text, Loader=CfnLoader)
```

- [ ] **Step 2: 写失败的测试**

Create `tests/pytest/test_gen_schedule.py`:

```python
"""_gen_schedule 测试：调度必须来自 config.json（push 靠 push_cron 判早晚报）"""

import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).parent.parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import _gen_schedule  # noqa: E402
from tests.pytest.cfn_helpers import load_template  # noqa: E402

CFG = {
    "fetch_interval_minutes": 60,
    "push_cron": ["0 8 * * *", "0 17 * * *"],
    "timezone_hours": 8,
}


class TestFetchRate:
    def test_plural(self):
        assert _gen_schedule.fetch_rate(60) == "rate(60 minutes)"

    def test_singular_for_one_minute(self):
        assert _gen_schedule.fetch_rate(1) == "rate(1 minute)"

    @pytest.mark.parametrize("value", [0, -5, "60", True, 5.5, None])
    def test_invalid_values_rejected(self, value):
        with pytest.raises(ValueError, match="fetch_interval_minutes"):
            _gen_schedule.fetch_rate(value)


class TestPushCronExpression:
    def test_converts_to_scheduler_cron(self):
        assert _gen_schedule.push_cron_expression("0 8 * * *") == "cron(0 8 * * ? *)"
        assert _gen_schedule.push_cron_expression("30 17 * * *") == "cron(30 17 * * ? *)"

    @pytest.mark.parametrize(
        "expr", ["0 8 * *", "0 8 1 * *", "0 8 * 1 *", "0 8 * * 1", "x 8 * * *", "60 8 * * *", "0 24 * * *"]
    )
    def test_unsupported_expressions_rejected(self, expr):
        with pytest.raises(ValueError):
            _gen_schedule.push_cron_expression(expr)


class TestScheduleTimezone:
    @pytest.mark.parametrize(
        "hours, expected", [(8, "Etc/GMT-8"), (0, "UTC"), (-5, "Etc/GMT+5"), (None, "UTC")]
    )
    def test_mapping(self, hours, expected):
        assert _gen_schedule.schedule_timezone(hours) == expected

    def test_invalid_hours_rejected(self):
        with pytest.raises(ValueError, match="timezone_hours"):
            _gen_schedule.schedule_timezone(5.5)


class TestRenderSchedules:
    def _resources(self, schedule=CFG):
        text = "Resources:\n" + _gen_schedule.render_schedules(schedule)
        return load_template(text)["Resources"]

    def test_one_fetch_and_one_push_per_cron_entry(self):
        assert list(self._resources()) == ["FetchSchedule", "PushSchedule1", "PushSchedule2"]

    def test_fetch_schedule(self):
        props = self._resources()["FetchSchedule"]["Properties"]
        assert props["ScheduleExpression"] == "rate(60 minutes)"
        assert "ScheduleExpressionTimezone" not in props
        assert props["State"] == {"Fn::If": ["SchedulesOn", "ENABLED", "DISABLED"]}
        assert props["FlexibleTimeWindow"] == {"Mode": "OFF"}
        override = json.loads(props["Target"]["Input"])
        assert override == {"containerOverrides": [{"name": "app", "command": ["fetch"]}]}

    def test_push_schedules_carry_cron_and_timezone(self):
        resources = self._resources()
        first = resources["PushSchedule1"]["Properties"]
        second = resources["PushSchedule2"]["Properties"]
        assert first["ScheduleExpression"] == "cron(0 8 * * ? *)"
        assert second["ScheduleExpression"] == "cron(0 17 * * ? *)"
        assert first["ScheduleExpressionTimezone"] == "Etc/GMT-8"
        assert json.loads(first["Target"]["Input"])["containerOverrides"][0]["command"] == ["push"]

    def test_target_wiring(self):
        target = self._resources()["FetchSchedule"]["Properties"]["Target"]
        assert target["RoleArn"] == {"Fn::GetAtt": ["SchedulerRole", "Arn"]}
        ecs = target["EcsParameters"]
        assert ecs["TaskDefinitionArn"] == {"Ref": "TaskDefinition"}
        assert ecs["LaunchType"] == "FARGATE"
        vpc = ecs["NetworkConfiguration"]["AwsvpcConfiguration"]
        assert vpc["AssignPublicIp"] == "ENABLED"
        assert vpc["Subnets"] == {"Ref": "SubnetIds"}
        assert vpc["SecurityGroups"] == [{"Ref": "TaskSecurityGroupId"}]

    def test_missing_timezone_means_utc(self):
        schedule = {"fetch_interval_minutes": 30, "push_cron": ["0 8 * * *"]}
        push = self._resources(schedule)["PushSchedule1"]["Properties"]
        assert push["ScheduleExpressionTimezone"] == "UTC"

    def test_empty_push_cron_rejected(self):
        with pytest.raises(ValueError, match="push_cron"):
            _gen_schedule.render_schedules({"fetch_interval_minutes": 60, "push_cron": []})


class TestRenderTemplate:
    TEMPLATE = "Resources:\n  Foo:\n    Type: AWS::SNS::Topic\n" + _gen_schedule.SCHEDULES_MARKER + "\nOutputs: {}\n"

    def test_marker_is_replaced(self):
        rendered = _gen_schedule.render_template(self.TEMPLATE, CFG)
        assert _gen_schedule.SCHEDULES_MARKER not in rendered
        resources = load_template(rendered)["Resources"]
        assert set(resources) == {"Foo", "FetchSchedule", "PushSchedule1", "PushSchedule2"}

    def test_missing_marker_is_an_error(self):
        with pytest.raises(ValueError, match="标记"):
            _gen_schedule.render_template("Resources: {}\n", CFG)

    def test_duplicate_marker_is_an_error(self):
        text = self.TEMPLATE + _gen_schedule.SCHEDULES_MARKER + "\n"
        with pytest.raises(ValueError, match="标记"):
            _gen_schedule.render_template(text, CFG)


def test_main_writes_rendered_template(tmp_path, capsys):
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"schedule": CFG}))
    template = tmp_path / "template.yaml"
    template.write_text(TestRenderTemplate.TEMPLATE)
    output = tmp_path / "out.yaml"
    code = _gen_schedule.main(
        ["--config", str(config), "--template", str(template), "--output", str(output)]
    )
    assert code == 0
    assert "PushSchedule2" in output.read_text()
    assert "Etc/GMT-8" in capsys.readouterr().out
```

- [ ] **Step 3: 运行测试确认失败**

Run: `.venv/bin/python3 -m pytest tests/pytest/test_gen_schedule.py -q 2>&1 | tail -4`
Expected: FAIL，`ModuleNotFoundError: No module named '_gen_schedule'`。

- [ ] **Step 4: 实现 `scripts/_gen_schedule.py`**

Create `scripts/_gen_schedule.py`:

```python
#!/usr/bin/env python3
"""根据 config.json 的 schedule 渲染 CloudFormation 模板里的 EventBridge Scheduler 调度。

与 _gen_units.py 同一思路：config.json 是调度的唯一来源。push 靠 push_cron 判断早/晚报，
调度时间与它错位会让早晚报互换。被 .github/workflows/deploy-fargate.yml 调用。
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _gen_units import timezone_name  # noqa: E402

SCHEDULES_MARKER = "  # {{SCHEDULES}}"

_BLOCK = """\
  {logical_id}:
    Type: AWS::Scheduler::Schedule
    Properties:
      Name: {name}
      Description: {description}
      State: !If [SchedulesOn, ENABLED, DISABLED]
      FlexibleTimeWindow:
        Mode: "OFF"
      ScheduleExpression: "{expression}"
{timezone_line}      Target:
        Arn: !Sub arn:aws:ecs:${{AWS::Region}}:${{AWS::AccountId}}:cluster/${{ClusterName}}
        RoleArn: !GetAtt SchedulerRole.Arn
        Input: '{input_json}'
        EcsParameters:
          TaskDefinitionArn: !Ref TaskDefinition
          TaskCount: 1
          LaunchType: FARGATE
          PlatformVersion: LATEST
          NetworkConfiguration:
            AwsvpcConfiguration:
              AssignPublicIp: ENABLED
              Subnets: !Ref SubnetIds
              SecurityGroups:
                - !Ref TaskSecurityGroupId
"""


def fetch_rate(minutes) -> str:
    if isinstance(minutes, bool) or not isinstance(minutes, int) or minutes <= 0:
        raise ValueError(f"fetch_interval_minutes 必须是正整数: {minutes!r}")
    unit = "minute" if minutes == 1 else "minutes"
    return f"rate({minutes} {unit})"


def push_cron_expression(expr: str) -> str:
    """5 段 cron → Scheduler 的 6 段 cron；只支持 minute/hour，其余位必须为 *。"""
    parts = expr.split()
    if len(parts) != 5:
        raise ValueError(f"无效 cron 表达式（必须 5 段）: {expr}")
    minute, hour, dom, mon, dow = parts
    for label, value in [("day-of-month", dom), ("month", mon), ("day-of-week", dow)]:
        if value != "*":
            raise ValueError(f"暂不支持非 * 的 {label} 字段: {expr}")
    try:
        m, h = int(minute), int(hour)
    except ValueError as exc:
        raise ValueError(f"minute/hour 必须是整数: {expr}") from exc
    if not (0 <= m <= 59 and 0 <= h <= 23):
        raise ValueError(f"minute/hour 越界: {expr}")
    return f"cron({m} {h} * * ? *)"


def schedule_timezone(hours) -> str:
    """timezone_hours 省略时按 UTC（容器系统时区即 UTC，应用同样按 UTC 解释 push_cron）。"""
    if hours is None:
        return "UTC"
    return timezone_name(hours)


def _block(logical_id, name, description, expression, command, timezone=None) -> str:
    timezone_line = (
        f'      ScheduleExpressionTimezone: "{timezone}"\n' if timezone else ""
    )
    override = {"containerOverrides": [{"name": "app", "command": [command]}]}
    return _BLOCK.format(
        logical_id=logical_id,
        name=name,
        description=description,
        expression=expression,
        timezone_line=timezone_line,
        input_json=json.dumps(override, separators=(",", ":")),
    )


def render_schedules(schedule: dict) -> str:
    push_crons = schedule.get("push_cron") or []
    if not push_crons:
        raise ValueError("config.schedule.push_cron 不能为空")
    timezone = schedule_timezone(schedule.get("timezone_hours"))
    blocks = [
        _block(
            "FetchSchedule",
            "ai-daily-fetch",
            "ai-daily fetch",
            fetch_rate(schedule.get("fetch_interval_minutes")),
            "fetch",
        )
    ]
    for index, expr in enumerate(push_crons, 1):
        blocks.append(
            _block(
                f"PushSchedule{index}",
                f"ai-daily-push-{index}",
                f"ai-daily push {expr}",
                push_cron_expression(expr),
                "push",
                timezone,
            )
        )
    return "".join(blocks)


def render_template(template_text: str, schedule: dict) -> str:
    if template_text.count(SCHEDULES_MARKER + "\n") != 1 or template_text.count(SCHEDULES_MARKER) != 1:
        raise ValueError(f"模板里必须恰有一行调度标记: {SCHEDULES_MARKER!r}")
    return template_text.replace(SCHEDULES_MARKER + "\n", render_schedules(schedule))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True)
    parser.add_argument("--template", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args(argv)

    config = json.loads(Path(args.config).read_text(encoding="utf-8"))
    schedule = config["schedule"]
    rendered = render_template(Path(args.template).read_text(encoding="utf-8"), schedule)
    Path(args.output).write_text(rendered, encoding="utf-8")

    print(f"fetch → {fetch_rate(schedule.get('fetch_interval_minutes'))}")
    timezone = schedule_timezone(schedule.get("timezone_hours"))
    for expr in schedule["push_cron"]:
        print(f"push '{expr}' → {push_cron_expression(expr)} ({timezone})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Step 5: 运行测试确认通过**

Run: `.venv/bin/python3 -m pytest tests/pytest/test_gen_schedule.py tests/pytest/test_gen_units.py -q 2>&1 | tail -3`
Expected: 全部通过。

- [ ] **Step 6: Commit**

```bash
git add tests/pytest/cfn_helpers.py tests/pytest/test_gen_schedule.py scripts/_gen_schedule.py
git commit -m "feat(deploy): 从 config.json 渲染 EventBridge Scheduler 调度"
```

---

### Task 4: Docker 镜像与入口脚本

**Files:**
- Create: `Dockerfile`
- Create: `.dockerignore`
- Create: `docker/entrypoint.sh`
- Create: `tests/pytest/test_docker_entrypoint.py`
- Modify: `.gitignore`

**Interfaces:**
- Consumes: Task 1 的命令行 `python -m src.state_sync pull|push`。
- Produces: 镜像的 `ENTRYPOINT ["/app/docker/entrypoint.sh"]`、`CMD ["fetch"]`；入口脚本把参数原样交给 `python -m src.main`，读取环境变量 `APP_CONFIG_JSON`（写成 `$APP_DIR/config.json`，权限 600）、`APP_DIR`（默认 `/app`）、`PYTHON`（默认 `python`，测试用）。容器名由 Task 5 的任务定义固定为 `app`。

- [ ] **Step 1: 写失败的测试**

Create `tests/pytest/test_docker_entrypoint.py`:

```python
"""Fargate 入口脚本与镜像文件测试：用假 python 记录调用顺序，不依赖 docker 与 AWS"""

import os
import stat
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).parent.parent.parent
ENTRYPOINT = REPO_ROOT / "docker" / "entrypoint.sh"


def _run(tmp_path, *, args=("fetch",), config_json='{"k": 1}', pull=0, main=0, push=0, existing=None):
    app = tmp_path / "app"
    app.mkdir()
    if existing is not None:
        (app / "config.json").write_text(existing)
    log = tmp_path / "calls.log"
    fake = tmp_path / "fakepython"
    fake.write_text(
        "#!/bin/sh\n"
        f'echo "$*" >> "{log}"\n'
        'case "$2 $3" in\n'
        f'  "src.state_sync pull") exit {pull};;\n'
        f'  "src.state_sync push") exit {push};;\n'
        "esac\n"
        'case "$2" in\n'
        f"  src.main) exit {main};;\n"
        "esac\n"
        "exit 0\n"
    )
    fake.chmod(0o755)
    env = {"PATH": os.environ["PATH"], "PYTHON": str(fake), "APP_DIR": str(app)}
    if config_json is not None:
        env["APP_CONFIG_JSON"] = config_json
    result = subprocess.run(
        ["bash", str(ENTRYPOINT), *args], env=env, capture_output=True, text=True, timeout=20
    )
    calls = log.read_text().splitlines() if log.exists() else []
    return result, calls, app


def test_pull_then_job_then_push(tmp_path):
    result, calls, _ = _run(tmp_path)
    assert result.returncode == 0
    assert calls == [
        "-m src.state_sync pull",
        "-m src.main fetch",
        "-m src.state_sync push",
    ]


def test_arguments_are_forwarded_to_main(tmp_path):
    _, calls, _ = _run(tmp_path, args=("push",))
    assert "-m src.main push" in calls


def test_config_json_is_written_with_private_mode(tmp_path):
    _, _, app = _run(tmp_path, config_json='{"k": 1}')
    config = app / "config.json"
    assert config.read_text() == '{"k": 1}'
    assert stat.S_IMODE(config.stat().st_mode) == 0o600


def test_existing_config_is_kept_when_env_is_absent(tmp_path):
    _, _, app = _run(tmp_path, config_json=None, existing='{"local": true}')
    assert (app / "config.json").read_text() == '{"local": true}'


def test_job_failure_still_pushes_and_keeps_exit_code(tmp_path):
    result, calls, _ = _run(tmp_path, main=3)
    assert result.returncode == 3
    assert calls[-1] == "-m src.state_sync push"


def test_pull_failure_aborts_before_the_job(tmp_path):
    result, calls, _ = _run(tmp_path, pull=1)
    assert result.returncode == 1
    assert calls == ["-m src.state_sync pull"]


def test_push_failure_fails_a_successful_job(tmp_path):
    result, _, _ = _run(tmp_path, push=1)
    assert result.returncode == 1


def test_push_failure_does_not_mask_job_failure(tmp_path):
    result, _, _ = _run(tmp_path, main=3, push=1)
    assert result.returncode == 3


def test_entrypoint_has_valid_bash_syntax():
    assert subprocess.run(["bash", "-n", str(ENTRYPOINT)]).returncode == 0


def test_dockerfile_shape():
    text = (REPO_ROOT / "Dockerfile").read_text()
    assert text.startswith("FROM python:3.12-slim")
    assert 'ENTRYPOINT ["/app/docker/entrypoint.sh"]' in text
    assert 'CMD ["fetch"]' in text
    assert "USER app" in text
    assert "COPY preferences ./preferences" in text
    for forbidden in ("config.json", ".env"):
        assert f"COPY {forbidden}" not in text


def test_dockerignore_keeps_secrets_and_state_out_of_the_image():
    lines = (REPO_ROOT / ".dockerignore").read_text().splitlines()
    for required in ("config.json", ".env", "news-data", ".git"):
        assert required in lines


def test_gitignore_covers_deployment_secrets_files():
    lines = (REPO_ROOT / ".gitignore").read_text().splitlines()
    for required in ("config.aws.json", "env.aws.json", ".restart-needed"):
        assert required in lines
```

- [ ] **Step 2: 运行测试确认失败**

Run: `.venv/bin/python3 -m pytest tests/pytest/test_docker_entrypoint.py -q 2>&1 | tail -4`
Expected: FAIL（入口脚本、`Dockerfile` 不存在）。

- [ ] **Step 3: 实现入口脚本**

Create `docker/entrypoint.sh`（并 `chmod +x`）:

```bash
#!/usr/bin/env bash
# Fargate 任务入口：写配置 → 拉取状态 → 跑任务 → 回传状态，保留任务退出码。
# 用法：entrypoint.sh <fetch|push|...>（参数原样交给 python -m src.main）
set -uo pipefail

PYTHON="${PYTHON:-python}"
APP_DIR="${APP_DIR:-/app}"
cd "$APP_DIR" || exit 1

if [[ -n "${APP_CONFIG_JSON:-}" ]]; then
    ( umask 077; printf '%s' "$APP_CONFIG_JSON" > "$APP_DIR/config.json" )
fi

if ! "$PYTHON" -m src.state_sync pull; then
    echo "❌ 拉取状态失败，终止本次任务（避免在缺少历史数据时重复推送）" >&2
    exit 1
fi

"$PYTHON" -m src.main "$@"
status=$?

if ! "$PYTHON" -m src.state_sync push; then
    echo "❌ 回传状态失败" >&2
    if [[ "$status" -eq 0 ]]; then
        status=1
    fi
fi

exit "$status"
```

Run: `chmod +x docker/entrypoint.sh`

- [ ] **Step 4: 实现 Dockerfile、.dockerignore 与 .gitignore**

Create `Dockerfile`:

```dockerfile
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

COPY requirements.txt ./
# 运行时不需要测试依赖
RUN grep -v -E '^pytest' requirements.txt > /tmp/requirements.runtime.txt \
    && pip install --no-cache-dir -r /tmp/requirements.runtime.txt \
    && rm /tmp/requirements.runtime.txt

COPY src ./src
COPY prompts ./prompts
COPY resources ./resources
COPY preferences ./preferences
COPY docker ./docker

RUN chmod +x docker/entrypoint.sh \
    && useradd --create-home --shell /usr/sbin/nologin app \
    && mkdir -p /app/news-data \
    && chown -R app:app /app

USER app

ENTRYPOINT ["/app/docker/entrypoint.sh"]
CMD ["fetch"]
```

Create `.dockerignore`:

```
.git
.github
.venv
.worktrees
.claude
.pytest_cache
__pycache__
*.pyc
news-data
config.json
config.aws.json
env.aws.json
.env
tests
docs
deploy
scripts
systemd
README.md
```

Append to `.gitignore`（在"本地配置"段之后追加）:

```
# 部署用配置草稿（内容会写入 Secrets Manager，不入库）
config.aws.json
env.aws.json

# Lightsail 同步脚本的重启标记
.restart-needed
```

- [ ] **Step 5: 运行测试确认通过**

Run: `.venv/bin/python3 -m pytest tests/pytest/test_docker_entrypoint.py -q 2>&1 | tail -3`
Expected: 全部通过。

- [ ] **Step 6: Commit**

```bash
git add Dockerfile .dockerignore .gitignore docker/entrypoint.sh tests/pytest/test_docker_entrypoint.py
git commit -m "feat(deploy): Fargate 镜像与入口脚本（拉状态、跑任务、回传状态）"
```

---

### Task 5: 应用栈模板（`deploy/fargate/template.yaml`）

**Files:**
- Create: `deploy/fargate/template.yaml`
- Create: `tests/pytest/test_fargate_template.py`

**Interfaces:**
- Consumes: Task 3 的 `SCHEDULES_MARKER`、`render_template`（模板里必须恰有一行标记，且提供 `SchedulesOn` 条件、`ClusterName` / `SubnetIds` / `TaskSecurityGroupId` 参数、`SchedulerRole`、`TaskDefinition` 资源）；Task 4 的容器名 `app` 与环境变量约定；`tests.pytest.cfn_helpers.load_template`。
- Produces（Task 9 的工作流依赖这些参数名，逐字一致）：栈参数 `ImageTag`、`SchedulesEnabled`（默认 `"false"`）、`RepositoryName`（默认 `ai-daily`）、`ClusterName`、`TaskSecurityGroupId`、`SubnetIds`（`CommaDelimitedList`）、`ConfigSecretArn`、`EnvSecretArn`、`LlmSecretArn`、`LambdaFunctionName`（默认 `ai-daily-create-github-issue`）；输出 `StateBucketName`、`TaskDefinitionArn`。

- [ ] **Step 1: 写失败的测试**

Create `tests/pytest/test_fargate_template.py`:

```python
"""应用栈模板测试：只做静态断言，不连 AWS"""

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).parent.parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import _gen_schedule  # noqa: E402
from tests.pytest.cfn_helpers import load_template  # noqa: E402

TEMPLATE_PATH = REPO_ROOT / "deploy" / "fargate" / "template.yaml"
SCHEDULE = {
    "fetch_interval_minutes": 60,
    "push_cron": ["0 8 * * *", "0 17 * * *"],
    "timezone_hours": 8,
}


def _text():
    return TEMPLATE_PATH.read_text(encoding="utf-8")


def _template():
    return load_template(_text())


def _statements(resource):
    props = resource["Properties"]
    for policy in props.get("Policies", []):
        yield from policy["PolicyDocument"]["Statement"]


def _as_list(value):
    return value if isinstance(value, list) else [value]


def test_parameters_are_the_contract_with_the_workflow():
    assert set(_template()["Parameters"]) == {
        "ImageTag", "SchedulesEnabled", "RepositoryName", "ClusterName",
        "TaskSecurityGroupId", "SubnetIds", "ConfigSecretArn", "EnvSecretArn",
        "LlmSecretArn", "LambdaFunctionName",
    }
    params = _template()["Parameters"]
    assert params["SchedulesEnabled"]["Default"] == "false"
    assert params["SubnetIds"]["Type"] == "CommaDelimitedList"
    assert params["LambdaFunctionName"]["Default"] == "ai-daily-create-github-issue"


def test_schedule_marker_appears_exactly_once():
    assert _text().count(_gen_schedule.SCHEDULES_MARKER) == 1


def test_state_bucket_is_private_retained_and_expires_news_data():
    bucket = _template()["Resources"]["StateBucket"]
    assert bucket["DeletionPolicy"] == "Retain"
    assert bucket["UpdateReplacePolicy"] == "Retain"
    props = bucket["Properties"]
    assert all(props["PublicAccessBlockConfiguration"].values())
    (rule,) = props["LifecycleConfiguration"]["Rules"]
    assert rule["Prefix"] == "news-data/"
    assert rule["ExpirationInDays"] == 8 and rule["Status"] == "Enabled"


def test_log_group_is_dedicated_with_30_day_retention():
    props = _template()["Resources"]["LogGroup"]["Properties"]
    assert props["LogGroupName"] == "/ecs/ai-daily"
    assert props["RetentionInDays"] == 30


def test_task_definition_shape():
    props = _template()["Resources"]["TaskDefinition"]["Properties"]
    assert props["RuntimePlatform"]["CpuArchitecture"] == "ARM64"
    assert props["Cpu"] == "512" and props["Memory"] == "1024"
    assert props["NetworkMode"] == "awsvpc"
    assert props["RequiresCompatibilities"] == ["FARGATE"]
    (container,) = props["ContainerDefinitions"]
    assert container["Name"] == "app"
    assert container["LogConfiguration"]["Options"]["awslogs-group"] == {"Ref": "LogGroup"}


def test_only_the_secrets_fargate_needs_are_injected():
    (container,) = _template()["Resources"]["TaskDefinition"]["Properties"]["ContainerDefinitions"]
    assert {s["Name"] for s in container["Secrets"]} == {"APP_CONFIG_JSON", "DISCORD_WEBHOOK_URL"}
    assert "DISCORD_BOT_TOKEN" not in json.dumps(container)
    assert {e["Name"] for e in container["Environment"]} == {"STATE_BUCKET"}


def test_roles_are_new_and_scoped():
    resources = _template()["Resources"]
    execution = json.dumps(list(_statements(resources["ExecutionRole"])))
    assert "ConfigSecretArn" in execution and "EnvSecretArn" in execution
    assert "LlmSecretArn" not in execution
    task = json.dumps(list(_statements(resources["TaskRole"])))
    assert "LlmSecretArn" in task and "news-data/*" in task
    assert "feedback/" not in task


def test_no_inline_policy_uses_a_bare_wildcard_resource():
    for resource in _template()["Resources"].values():
        for statement in _statements(resource):
            assert "*" not in _as_list(statement["Resource"])


def test_scheduler_role_is_scoped_to_this_cluster_and_these_roles():
    role = _template()["Resources"]["SchedulerRole"]
    trust = role["Properties"]["AssumeRolePolicyDocument"]["Statement"][0]
    assert trust["Principal"]["Service"] == "scheduler.amazonaws.com"
    text = json.dumps(list(_statements(role)))
    assert "ecs:RunTask" in text and "iam:PassRole" in text
    assert "ClusterName" in text and "task-definition/ai-daily" in text


def test_aidaily_user_has_exactly_the_documented_permissions():
    user = _template()["Resources"]["AidailyUser"]
    assert user["Properties"]["UserName"] == "aidaily"
    statements = list(_statements(user))
    actions = {a for s in statements for a in _as_list(s["Action"])}
    assert actions == {
        "lambda:InvokeFunction", "s3:GetObject", "s3:PutObject",
        "s3:ListBucket", "secretsmanager:GetSecretValue",
    }
    text = json.dumps(statements)
    assert "LambdaFunctionName" in text
    assert "feedback/*" in text and "news-data/*" in text
    (listing,) = [s for s in statements if s["Action"] == "s3:ListBucket"]
    # GetObject 对不存在的 key 要返回 404 而不是 403，需要不带前缀条件的 ListBucket
    assert "Condition" not in listing
    secrets = [s for s in statements if s["Action"] == "secretsmanager:GetSecretValue"][0]
    assert len(secrets["Resource"]) == 3


def test_rendered_template_contains_the_schedules():
    rendered = _gen_schedule.render_template(_text(), SCHEDULE)
    resources = load_template(rendered)["Resources"]
    assert {"FetchSchedule", "PushSchedule1", "PushSchedule2"} <= set(resources)
    assert _gen_schedule.SCHEDULES_MARKER not in rendered
    for name in ("FetchSchedule", "PushSchedule1", "PushSchedule2"):
        assert resources[name]["Type"] == "AWS::Scheduler::Schedule"
    assert "SchedulesOn" in load_template(rendered)["Conditions"]


def test_outputs():
    assert set(_template()["Outputs"]) == {"StateBucketName", "TaskDefinitionArn"}
```

- [ ] **Step 2: 运行测试确认失败**

Run: `.venv/bin/python3 -m pytest tests/pytest/test_fargate_template.py -q 2>&1 | tail -4`
Expected: FAIL，`FileNotFoundError: .../deploy/fargate/template.yaml`。

- [ ] **Step 3: 写模板**

Create `deploy/fargate/template.yaml`:

```yaml
AWSTemplateFormatVersion: "2010-09-09"
Description: ai-daily — fetch/push 的 Fargate 定时任务、S3 状态桶、反馈服务用的 IAM 用户

Parameters:
  ImageTag:
    Type: String
    Description: ECR 镜像标签（git sha）
  SchedulesEnabled:
    Type: String
    Default: "false"
    AllowedValues: ["true", "false"]
    Description: 是否启用 EventBridge 调度（首次部署先关，手动验证后再开）
  RepositoryName:
    Type: String
    Default: ai-daily
  ClusterName:
    Type: String
    Description: 复用的 ECS 集群名
  TaskSecurityGroupId:
    Type: String
    Description: 复用的任务安全组 ID
  SubnetIds:
    Type: CommaDelimitedList
    Description: 复用的公有子网 ID（逗号分隔）
  ConfigSecretArn:
    Type: String
    Description: ai-daily/config 的完整 ARN（config.json 原文）
  EnvSecretArn:
    Type: String
    Description: ai-daily/env 的完整 ARN（JSON：DISCORD_WEBHOOK_URL 等）
  LlmSecretArn:
    Type: String
    Description: ai-daily/llm-key 的完整 ARN（纯文本 LLM key）
  LambdaFunctionName:
    Type: String
    Default: ai-daily-create-github-issue

Conditions:
  SchedulesOn: !Equals [!Ref SchedulesEnabled, "true"]

Resources:
  StateBucket:
    Type: AWS::S3::Bucket
    DeletionPolicy: Retain
    UpdateReplacePolicy: Retain
    Properties:
      BucketName: !Sub ai-daily-${AWS::AccountId}-${AWS::Region}
      PublicAccessBlockConfiguration:
        BlockPublicAcls: true
        BlockPublicPolicy: true
        IgnorePublicAcls: true
        RestrictPublicBuckets: true
      BucketEncryption:
        ServerSideEncryptionConfiguration:
          - ServerSideEncryptionByDefault:
              SSEAlgorithm: AES256
      LifecycleConfiguration:
        Rules:
          - Id: expire-news-data
            Status: Enabled
            Prefix: news-data/
            ExpirationInDays: 8

  LogGroup:
    Type: AWS::Logs::LogGroup
    Properties:
      LogGroupName: /ecs/ai-daily
      RetentionInDays: 30

  ExecutionRole:
    Type: AWS::IAM::Role
    Properties:
      AssumeRolePolicyDocument:
        Version: "2012-10-17"
        Statement:
          - Effect: Allow
            Principal:
              Service: ecs-tasks.amazonaws.com
            Action: sts:AssumeRole
      ManagedPolicyArns:
        - arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy
      Policies:
        - PolicyName: read-app-secrets
          PolicyDocument:
            Version: "2012-10-17"
            Statement:
              - Effect: Allow
                Action: secretsmanager:GetSecretValue
                Resource:
                  - !Ref ConfigSecretArn
                  - !Ref EnvSecretArn

  TaskRole:
    Type: AWS::IAM::Role
    Properties:
      AssumeRolePolicyDocument:
        Version: "2012-10-17"
        Statement:
          - Effect: Allow
            Principal:
              Service: ecs-tasks.amazonaws.com
            Action: sts:AssumeRole
      Policies:
        - PolicyName: ai-daily-task
          PolicyDocument:
            Version: "2012-10-17"
            Statement:
              - Sid: NewsDataReadWrite
                Effect: Allow
                Action:
                  - s3:GetObject
                  - s3:PutObject
                Resource: !Sub ${StateBucket.Arn}/news-data/*
              - Sid: NewsDataList
                Effect: Allow
                Action: s3:ListBucket
                Resource: !GetAtt StateBucket.Arn
                Condition:
                  StringLike:
                    s3:prefix: ["news-data/*"]
              - Sid: ReadLlmKey
                Effect: Allow
                Action: secretsmanager:GetSecretValue
                Resource: !Ref LlmSecretArn

  TaskDefinition:
    Type: AWS::ECS::TaskDefinition
    Properties:
      Family: ai-daily
      RequiresCompatibilities: [FARGATE]
      NetworkMode: awsvpc
      Cpu: "512"
      Memory: "1024"
      RuntimePlatform:
        CpuArchitecture: ARM64
        OperatingSystemFamily: LINUX
      ExecutionRoleArn: !GetAtt ExecutionRole.Arn
      TaskRoleArn: !GetAtt TaskRole.Arn
      ContainerDefinitions:
        - Name: app
          Image: !Sub ${AWS::AccountId}.dkr.ecr.${AWS::Region}.amazonaws.com/${RepositoryName}:${ImageTag}
          Essential: true
          Environment:
            - Name: STATE_BUCKET
              Value: !Ref StateBucket
          Secrets:
            - Name: APP_CONFIG_JSON
              ValueFrom: !Ref ConfigSecretArn
            - Name: DISCORD_WEBHOOK_URL
              ValueFrom: !Sub "${EnvSecretArn}:DISCORD_WEBHOOK_URL::"
          LogConfiguration:
            LogDriver: awslogs
            Options:
              awslogs-group: !Ref LogGroup
              awslogs-region: !Ref AWS::Region
              awslogs-stream-prefix: app

  SchedulerRole:
    Type: AWS::IAM::Role
    Properties:
      AssumeRolePolicyDocument:
        Version: "2012-10-17"
        Statement:
          - Effect: Allow
            Principal:
              Service: scheduler.amazonaws.com
            Action: sts:AssumeRole
            Condition:
              StringEquals:
                aws:SourceAccount: !Ref AWS::AccountId
      Policies:
        - PolicyName: run-ai-daily-task
          PolicyDocument:
            Version: "2012-10-17"
            Statement:
              - Effect: Allow
                Action: ecs:RunTask
                Resource: !Sub arn:aws:ecs:${AWS::Region}:${AWS::AccountId}:task-definition/ai-daily:*
                Condition:
                  ArnEquals:
                    ecs:cluster: !Sub arn:aws:ecs:${AWS::Region}:${AWS::AccountId}:cluster/${ClusterName}
              - Effect: Allow
                Action: iam:PassRole
                Resource:
                  - !GetAtt ExecutionRole.Arn
                  - !GetAtt TaskRole.Arn

  AidailyUser:
    Type: AWS::IAM::User
    Properties:
      UserName: aidaily
      Policies:
        - PolicyName: aidaily-feedback
          PolicyDocument:
            Version: "2012-10-17"
            Statement:
              - Sid: InvokeIntakeLambda
                Effect: Allow
                Action: lambda:InvokeFunction
                Resource: !Sub arn:aws:lambda:${AWS::Region}:${AWS::AccountId}:function:${LambdaFunctionName}
              - Sid: CursorReadWrite
                Effect: Allow
                Action:
                  - s3:GetObject
                  - s3:PutObject
                Resource: !Sub ${StateBucket.Arn}/feedback/*
              - Sid: FetchFilesReadOnly
                Effect: Allow
                Action: s3:GetObject
                Resource: !Sub ${StateBucket.Arn}/news-data/*
              - Sid: ListStateBucket
                Effect: Allow
                Action: s3:ListBucket
                Resource: !GetAtt StateBucket.Arn
              - Sid: ReadDeploymentSecrets
                Effect: Allow
                Action: secretsmanager:GetSecretValue
                Resource:
                  - !Ref ConfigSecretArn
                  - !Ref EnvSecretArn
                  - !Ref LlmSecretArn

  # {{SCHEDULES}}
Outputs:
  StateBucketName:
    Value: !Ref StateBucket
  TaskDefinitionArn:
    Value: !Ref TaskDefinition
```

- [ ] **Step 4: 运行测试确认通过**

Run: `.venv/bin/python3 -m pytest tests/pytest/test_fargate_template.py tests/pytest/test_gen_schedule.py -q 2>&1 | tail -3`
Expected: 全部通过。

- [ ] **Step 5: 用 AWS 校验渲染后的模板语法（只读 API）**

Run:
```bash
.venv/bin/python3 - <<'PY'
import json, sys
sys.path.insert(0, "scripts")
import _gen_schedule
text = open("deploy/fargate/template.yaml", encoding="utf-8").read()
cfg = {"fetch_interval_minutes": 60, "push_cron": ["0 8 * * *", "0 17 * * *"], "timezone_hours": 8}
open("/tmp/ai-daily-rendered.yaml", "w", encoding="utf-8").write(_gen_schedule.render_template(text, cfg))
PY
aws cloudformation validate-template --template-body file:///tmp/ai-daily-rendered.yaml --query 'Parameters[].ParameterKey' --output text
```
Expected: 打印 10 个参数名，无报错。（需要本机 AWS 凭证；没有凭证时跳过本步并在提交信息里注明"未做 validate-template"。）

- [ ] **Step 6: Commit**

```bash
git add deploy/fargate/template.yaml tests/pytest/test_fargate_template.py
git commit -m "feat(deploy): 应用栈模板（Fargate 任务、S3 桶、角色、aidaily 用户、调度标记）"
```

---

### Task 6: 管理员栈模板（`deploy/fargate/ci.yaml`）

**Files:**
- Create: `deploy/fargate/ci.yaml`
- Create: `tests/pytest/test_fargate_ci_template.py`

**Interfaces:**
- Consumes: `tests.pytest.cfn_helpers.load_template`；Task 5 栈名 `ai-daily-app`（`AppStackName` 参数，默认值逐字一致）。
- Produces（Task 9、Task 11 依赖）：ECR 仓库 `ai-daily`；角色 `ai-daily-github-deploy`（OIDC，信任 `repo:CurryXuXiaoGang/ai-daily:ref:refs/heads/main`）；角色 `ai-daily-cfn-service`（`cloudformation.amazonaws.com` 信任，管理 `ai-daily-app` 栈内资源）；输出 `RepositoryUri`、`DeployRoleArn`、`CfnServiceRoleArn`。

- [ ] **Step 1: 写失败的测试**

Create `tests/pytest/test_fargate_ci_template.py`:

```python
"""管理员栈模板测试：部署角色只能构建、部署与传递服务角色，不含 IAM 管理权限"""

import json
from pathlib import Path

from tests.pytest.cfn_helpers import load_template

REPO_ROOT = Path(__file__).parent.parent.parent
CI_PATH = REPO_ROOT / "deploy" / "fargate" / "ci.yaml"


def _resources():
    return load_template(CI_PATH.read_text(encoding="utf-8"))["Resources"]


def _statements(role):
    for policy in role["Properties"]["Policies"]:
        yield from policy["PolicyDocument"]["Statement"]


def _as_list(value):
    return value if isinstance(value, list) else [value]


def _actions(statements):
    return {a for s in statements for a in _as_list(s["Action"])}


def _wildcard_actions(statements):
    return {a for s in statements if "*" in _as_list(s["Resource"]) for a in _as_list(s["Action"])}


def test_resources():
    assert set(_resources()) == {"Repository", "CfnServiceRole", "DeployRole"}


def test_repository_scans_on_push():
    props = _resources()["Repository"]["Properties"]
    assert props["RepositoryName"] == "ai-daily"
    assert props["ImageScanningConfiguration"]["ScanOnPush"] is True
    assert "expire" in props["LifecyclePolicy"]["LifecyclePolicyText"]


def test_deploy_role_trusts_only_main_of_this_repo():
    role = _resources()["DeployRole"]
    assert role["Properties"]["RoleName"] == "ai-daily-github-deploy"
    (trust,) = role["Properties"]["AssumeRolePolicyDocument"]["Statement"]
    assert trust["Action"] == "sts:AssumeRoleWithWebIdentity"
    assert "oidc-provider/token.actions.githubusercontent.com" in json.dumps(trust["Principal"])
    condition = trust["Condition"]["StringEquals"]
    assert condition["token.actions.githubusercontent.com:aud"] == "sts.amazonaws.com"
    assert condition["token.actions.githubusercontent.com:sub"] == {
        "Fn::Sub": "repo:${GitHubRepo}:ref:refs/heads/main"
    }


def test_deploy_role_has_no_iam_management_beyond_passing_the_service_role():
    statements = list(_statements(_resources()["DeployRole"]))
    iam_actions = {a for a in _actions(statements) if a.startswith("iam:")}
    assert iam_actions == {"iam:PassRole"}
    (passing,) = [s for s in statements if s["Action"] == "iam:PassRole"]
    assert passing["Resource"] == {"Fn::GetAtt": ["CfnServiceRole", "Arn"]}
    assert passing["Condition"]["StringEquals"]["iam:PassedToService"] == "cloudformation.amazonaws.com"


def test_deploy_role_wildcard_resources_are_limited_to_unscopable_actions():
    statements = list(_statements(_resources()["DeployRole"]))
    assert _wildcard_actions(statements) == {
        "ecr:GetAuthorizationToken",
        "cloudformation:ValidateTemplate",
        "cloudformation:GetTemplateSummary",
    }


def test_deploy_role_reads_only_the_config_secret_value():
    statements = list(_statements(_resources()["DeployRole"]))
    (reading,) = [s for s in statements if s["Action"] == "secretsmanager:GetSecretValue"]
    assert "secret:ai-daily/config-*" in json.dumps(reading["Resource"])
    (describing,) = [s for s in statements if s["Action"] == "secretsmanager:DescribeSecret"]
    assert "secret:ai-daily/*" in json.dumps(describing["Resource"])


def test_deploy_role_can_only_touch_the_app_stack():
    statements = list(_statements(_resources()["DeployRole"]))
    stack = [s for s in statements if any(a.startswith("cloudformation:Create") for a in _as_list(s["Action"]))]
    assert stack and all("stack/${AppStackName}/*" in json.dumps(s["Resource"]) for s in stack)


def test_service_role_trusts_cloudformation():
    role = _resources()["CfnServiceRole"]
    assert role["Properties"]["RoleName"] == "ai-daily-cfn-service"
    (trust,) = role["Properties"]["AssumeRolePolicyDocument"]["Statement"]
    assert trust["Principal"]["Service"] == "cloudformation.amazonaws.com"


def test_service_role_iam_permissions_are_scoped_to_this_app():
    statements = list(_statements(_resources()["CfnServiceRole"]))
    iam = [s for s in statements if any(a.startswith("iam:") for a in _as_list(s["Action"]))]
    assert iam
    for statement in iam:
        assert "*" not in _as_list(statement["Resource"])
        text = json.dumps(statement["Resource"])
        assert "${AppStackName}-*" in text or "user/aidaily" in text
    (attaching,) = [s for s in statements if "iam:AttachRolePolicy" in _as_list(s["Action"])]
    assert attaching["Condition"]["ArnEquals"]["iam:PolicyARN"] == (
        "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
    )
    (passing,) = [s for s in statements if s["Action"] == "iam:PassRole"]
    assert set(passing["Condition"]["StringEquals"]["iam:PassedToService"]) == {
        "ecs-tasks.amazonaws.com", "scheduler.amazonaws.com",
    }


def test_service_role_wildcard_resources_are_limited_to_unscopable_actions():
    statements = list(_statements(_resources()["CfnServiceRole"]))
    assert _wildcard_actions(statements) == {
        "ecs:RegisterTaskDefinition",
        "ecs:DeregisterTaskDefinition",
        "ecs:DescribeTaskDefinition",
        "logs:DescribeLogGroups",
    }


def test_outputs():
    outputs = load_template(CI_PATH.read_text(encoding="utf-8"))["Outputs"]
    assert set(outputs) == {"RepositoryUri", "DeployRoleArn", "CfnServiceRoleArn"}
```

- [ ] **Step 2: 运行测试确认失败**

Run: `.venv/bin/python3 -m pytest tests/pytest/test_fargate_ci_template.py -q 2>&1 | tail -4`
Expected: FAIL，`FileNotFoundError: .../deploy/fargate/ci.yaml`。

- [ ] **Step 3: 写模板**

Create `deploy/fargate/ci.yaml`:

```yaml
AWSTemplateFormatVersion: "2010-09-09"
Description: ai-daily-ci — ECR 仓库、GitHub Actions 部署角色、CloudFormation 服务角色（管理员一次性部署）

Parameters:
  GitHubRepo:
    Type: String
    Default: CurryXuXiaoGang/ai-daily
  AppStackName:
    Type: String
    Default: ai-daily-app

Resources:
  Repository:
    Type: AWS::ECR::Repository
    Properties:
      RepositoryName: ai-daily
      ImageScanningConfiguration:
        ScanOnPush: true
      LifecyclePolicy:
        LifecyclePolicyText: '{"rules":[{"rulePriority":1,"description":"keep last 20 images","selection":{"tagStatus":"any","countType":"imageCountMoreThan","countNumber":20},"action":{"type":"expire"}}]}'

  CfnServiceRole:
    Type: AWS::IAM::Role
    Properties:
      RoleName: ai-daily-cfn-service
      AssumeRolePolicyDocument:
        Version: "2012-10-17"
        Statement:
          - Effect: Allow
            Principal:
              Service: cloudformation.amazonaws.com
            Action: sts:AssumeRole
      Policies:
        - PolicyName: manage-ai-daily-app-stack
          PolicyDocument:
            Version: "2012-10-17"
            Statement:
              - Sid: StateBucket
                Effect: Allow
                Action: s3:*
                Resource:
                  - !Sub arn:aws:s3:::ai-daily-${AWS::AccountId}-${AWS::Region}
                  - !Sub arn:aws:s3:::ai-daily-${AWS::AccountId}-${AWS::Region}/*
              - Sid: LogGroup
                Effect: Allow
                Action:
                  - logs:CreateLogGroup
                  - logs:DeleteLogGroup
                  - logs:PutRetentionPolicy
                  - logs:DeleteRetentionPolicy
                  - logs:TagResource
                  - logs:UntagResource
                  - logs:ListTagsForResource
                Resource:
                  - !Sub arn:aws:logs:${AWS::Region}:${AWS::AccountId}:log-group:/ecs/ai-daily
                  - !Sub arn:aws:logs:${AWS::Region}:${AWS::AccountId}:log-group:/ecs/ai-daily:*
              - Sid: DescribeLogGroups
                Effect: Allow
                Action: logs:DescribeLogGroups
                Resource: "*"
              - Sid: AppRoles
                Effect: Allow
                Action:
                  - iam:CreateRole
                  - iam:DeleteRole
                  - iam:GetRole
                  - iam:UpdateAssumeRolePolicy
                  - iam:PutRolePolicy
                  - iam:DeleteRolePolicy
                  - iam:GetRolePolicy
                  - iam:ListRolePolicies
                  - iam:ListAttachedRolePolicies
                  - iam:TagRole
                  - iam:UntagRole
                Resource: !Sub arn:aws:iam::${AWS::AccountId}:role/${AppStackName}-*
              - Sid: AttachExecutionPolicyOnly
                Effect: Allow
                Action:
                  - iam:AttachRolePolicy
                  - iam:DetachRolePolicy
                Resource: !Sub arn:aws:iam::${AWS::AccountId}:role/${AppStackName}-*
                Condition:
                  ArnEquals:
                    iam:PolicyARN: arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy
              - Sid: PassAppRoles
                Effect: Allow
                Action: iam:PassRole
                Resource: !Sub arn:aws:iam::${AWS::AccountId}:role/${AppStackName}-*
                Condition:
                  StringEquals:
                    iam:PassedToService:
                      - ecs-tasks.amazonaws.com
                      - scheduler.amazonaws.com
              - Sid: AidailyUser
                Effect: Allow
                Action:
                  - iam:CreateUser
                  - iam:DeleteUser
                  - iam:GetUser
                  - iam:PutUserPolicy
                  - iam:DeleteUserPolicy
                  - iam:GetUserPolicy
                  - iam:ListUserPolicies
                  - iam:TagUser
                  - iam:UntagUser
                Resource: !Sub arn:aws:iam::${AWS::AccountId}:user/aidaily
              - Sid: TaskDefinitions
                Effect: Allow
                Action:
                  - ecs:RegisterTaskDefinition
                  - ecs:DeregisterTaskDefinition
                  - ecs:DescribeTaskDefinition
                Resource: "*"
              - Sid: Schedules
                Effect: Allow
                Action:
                  - scheduler:CreateSchedule
                  - scheduler:UpdateSchedule
                  - scheduler:DeleteSchedule
                  - scheduler:GetSchedule
                Resource: !Sub arn:aws:scheduler:${AWS::Region}:${AWS::AccountId}:schedule/default/ai-daily-*

  DeployRole:
    Type: AWS::IAM::Role
    Properties:
      RoleName: ai-daily-github-deploy
      AssumeRolePolicyDocument:
        Version: "2012-10-17"
        Statement:
          - Effect: Allow
            Principal:
              Federated: !Sub arn:aws:iam::${AWS::AccountId}:oidc-provider/token.actions.githubusercontent.com
            Action: sts:AssumeRoleWithWebIdentity
            Condition:
              StringEquals:
                token.actions.githubusercontent.com:aud: sts.amazonaws.com
                token.actions.githubusercontent.com:sub: !Sub repo:${GitHubRepo}:ref:refs/heads/main
      Policies:
        - PolicyName: build-and-deploy
          PolicyDocument:
            Version: "2012-10-17"
            Statement:
              - Sid: EcrLogin
                Effect: Allow
                Action: ecr:GetAuthorizationToken
                Resource: "*"
              - Sid: EcrPush
                Effect: Allow
                Action:
                  - ecr:BatchCheckLayerAvailability
                  - ecr:InitiateLayerUpload
                  - ecr:UploadLayerPart
                  - ecr:CompleteLayerUpload
                  - ecr:PutImage
                Resource: !GetAtt Repository.Arn
              - Sid: DeployAppStack
                Effect: Allow
                Action:
                  - cloudformation:CreateStack
                  - cloudformation:UpdateStack
                  - cloudformation:DescribeStacks
                  - cloudformation:DescribeStackEvents
                  - cloudformation:DescribeStackResources
                  - cloudformation:GetTemplate
                  - cloudformation:CreateChangeSet
                  - cloudformation:DescribeChangeSet
                  - cloudformation:ExecuteChangeSet
                  - cloudformation:DeleteChangeSet
                Resource: !Sub arn:aws:cloudformation:${AWS::Region}:${AWS::AccountId}:stack/${AppStackName}/*
              - Sid: TemplateChecks
                Effect: Allow
                Action:
                  - cloudformation:ValidateTemplate
                  - cloudformation:GetTemplateSummary
                Resource: "*"
              - Sid: PassServiceRole
                Effect: Allow
                Action: iam:PassRole
                Resource: !GetAtt CfnServiceRole.Arn
                Condition:
                  StringEquals:
                    iam:PassedToService: cloudformation.amazonaws.com
              - Sid: ReadConfigSecret
                Effect: Allow
                Action: secretsmanager:GetSecretValue
                Resource: !Sub arn:aws:secretsmanager:${AWS::Region}:${AWS::AccountId}:secret:ai-daily/config-*
              - Sid: ResolveSecretArns
                Effect: Allow
                Action: secretsmanager:DescribeSecret
                Resource: !Sub arn:aws:secretsmanager:${AWS::Region}:${AWS::AccountId}:secret:ai-daily/*

Outputs:
  RepositoryUri:
    Value: !GetAtt Repository.RepositoryUri
  DeployRoleArn:
    Value: !GetAtt DeployRole.Arn
  CfnServiceRoleArn:
    Value: !GetAtt CfnServiceRole.Arn
```

- [ ] **Step 4: 运行测试确认通过**

Run: `.venv/bin/python3 -m pytest tests/pytest/test_fargate_ci_template.py tests/pytest/test_fargate_template.py -q 2>&1 | tail -3`
Expected: 全部通过。

- [ ] **Step 5: 用 AWS 校验模板语法（只读 API）**

Run: `aws cloudformation validate-template --template-body file://deploy/fargate/ci.yaml --query 'Parameters[].ParameterKey' --output text`
Expected: 打印 `GitHubRepo AppStackName`（顺序可能不同），无报错。没有凭证时跳过并在提交信息里注明。

- [ ] **Step 6: Commit**

```bash
git add deploy/fargate/ci.yaml tests/pytest/test_fargate_ci_template.py
git commit -m "feat(deploy): 管理员栈（ECR、OIDC 部署角色、CloudFormation 服务角色）"
```

---

### Task 7: Lightsail 的 systemd 单元、周期同步脚本与 `--only-feedback`

**Files:**
- Create: `systemd/dnews-feedback-sync.service.tmpl`
- Create: `systemd/dnews-feedback-sync.timer.tmpl`
- Modify: `systemd/dnews-feedback.service.tmpl`
- Modify: `scripts/_gen_units.py`（替换 `main()`）
- Create: `scripts/feedback_sync.py`
- Create: `tests/pytest/test_gen_units_only_feedback.py`
- Create: `tests/pytest/test_feedback_sync.py`

**Interfaces:**
- Consumes: Task 1 的 `state_sync.NEWS_PREFIX`、`is_fetch_file`、`pull`、`state_bucket`、`python -m src.state_sync restore-cursor`；现有 `_gen_units.render` / `timezone_name`。
- Produces（Task 8 的 bootstrap 依赖）：
  - `python scripts/_gen_units.py --only-feedback ...` 渲染 `dnews-feedback.service`、`dnews-feedback-sync.service`、`dnews-feedback-sync.timer`、`journald-dnews.conf`；`config.feedback.enabled` 不为真时退出码 2 且不写任何文件
  - `scripts/feedback_sync.py`：`needs_restart(changed) -> bool`、`needs_dep_sync(changed) -> bool`、`sync_git(project_dir, runner=subprocess.run) -> int`、`sync_fetch_files(project_dir) -> int`、`main() -> int`、常量 `RESTART_FLAG = ".restart-needed"`

- [ ] **Step 1: 写 `--only-feedback` 的失败测试**

Create `tests/pytest/test_gen_units_only_feedback.py`:

```python
"""Lightsail 只装反馈服务：--only-feedback 的单元渲染测试"""

import json
import shutil
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).parent.parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import _gen_units  # noqa: E402

UV = "/home/aidaily/.local/bin/uv"


def _render(tmp_path, monkeypatch, config):
    project = tmp_path / "proj"
    shutil.copytree(REPO_ROOT / "systemd", project / "systemd")
    (project / "config.json").write_text(json.dumps(config))
    out = tmp_path / "out"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "_gen_units",
            "--project-dir", str(project),
            "--user", "aidaily",
            "--group", "aidaily",
            "--uv-bin", UV,
            "--output-dir", str(out),
            "--only-feedback",
        ],
    )
    return _gen_units.main(), out


def test_renders_exactly_the_feedback_units(tmp_path, monkeypatch):
    code, out = _render(tmp_path, monkeypatch, {"feedback": {"enabled": True}})
    assert code == 0
    assert sorted(p.name for p in out.iterdir()) == [
        "dnews-feedback-sync.service",
        "dnews-feedback-sync.timer",
        "dnews-feedback.service",
        "journald-dnews.conf",
    ]


def test_does_not_require_fetch_or_push_schedule(tmp_path, monkeypatch):
    code, _ = _render(tmp_path, monkeypatch, {"feedback": {"enabled": True}})
    assert code == 0


def test_feedback_service_restores_cursor_before_starting(tmp_path, monkeypatch):
    _, out = _render(tmp_path, monkeypatch, {"feedback": {"enabled": True}})
    text = (out / "dnews-feedback.service").read_text()
    # 前缀 - 让 S3 暂时不可用时服务仍能启动
    assert f"ExecStartPre=-{UV} run --project" in text
    assert "python -m src.state_sync restore-cursor" in text
    assert "User=aidaily" in text and "{{" not in text


def test_sync_service_runs_as_the_app_user_and_restarts_via_flag(tmp_path, monkeypatch):
    _, out = _render(tmp_path, monkeypatch, {"feedback": {"enabled": True}})
    text = (out / "dnews-feedback-sync.service").read_text()
    assert "Type=oneshot" in text
    assert "User=aidaily" in text and "Group=aidaily" in text
    assert f"Environment=UV_BIN={UV}" in text
    assert "EnvironmentFile=" in text and "/.env" in text
    assert "python scripts/feedback_sync.py" in text
    # + 前缀让重启以 root 身份执行，不需要给 aidaily 配 sudo
    assert "ExecStartPost=+/bin/sh -c" in text
    assert ".restart-needed" in text and "systemctl restart dnews-feedback.service" in text
    assert "LogNamespace=dnews" in text and "{{" not in text


def test_sync_timer_fires_at_start_then_every_ten_minutes(tmp_path, monkeypatch):
    _, out = _render(tmp_path, monkeypatch, {"feedback": {"enabled": True}})
    text = (out / "dnews-feedback-sync.timer").read_text()
    assert "OnActiveSec=1s" in text
    assert "OnUnitActiveSec=10min" in text
    assert "Unit=dnews-feedback-sync.service" in text
    assert "WantedBy=timers.target" in text


def test_requires_feedback_to_be_enabled(tmp_path, monkeypatch):
    code, out = _render(tmp_path, monkeypatch, {"feedback": {"enabled": False}})
    assert code == 2
    assert not out.exists()
```

- [ ] **Step 2: 运行确认失败**

Run: `.venv/bin/python3 -m pytest tests/pytest/test_gen_units_only_feedback.py -q 2>&1 | tail -4`
Expected: FAIL（`unrecognized arguments: --only-feedback` 导致 `SystemExit`）。

- [ ] **Step 3: 写单元模板**

Create `systemd/dnews-feedback-sync.service.tmpl`:

```
[Unit]
Description=Daily News - Feedback sync (S3 fetch files + git pull)
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
User={{USER}}
Group={{GROUP}}
WorkingDirectory={{PROJECT_DIR}}
Environment=UV_BIN={{UV_BIN}}
EnvironmentFile={{PROJECT_DIR}}/.env
ExecStart={{UV_BIN}} run --project {{PROJECT_DIR}} python scripts/feedback_sync.py
ExecStartPost=+/bin/sh -c 'if [ -f {{PROJECT_DIR}}/.restart-needed ]; then rm -f {{PROJECT_DIR}}/.restart-needed; /bin/systemctl restart dnews-feedback.service; fi'
LogNamespace=dnews
TimeoutStartSec=5min
Nice=10
```

Create `systemd/dnews-feedback-sync.timer.tmpl`:

```
[Unit]
Description=Daily News - Feedback sync timer

[Timer]
OnActiveSec=1s
OnUnitActiveSec=10min
AccuracySec=1s
Unit=dnews-feedback-sync.service

[Install]
WantedBy=timers.target
```

Modify `systemd/dnews-feedback.service.tmpl`：在 `EnvironmentFile=...` 之后、`ExecStart=...` 之前加一行（其余不动）:

```
ExecStartPre=-{{UV_BIN}} run --project {{PROJECT_DIR}} python -m src.state_sync restore-cursor
```

- [ ] **Step 4: 改 `scripts/_gen_units.py`**

把文件中从 `def main() -> int:` 开始到文件末尾（含 `if __name__ == "__main__":` 块）整体替换为:

```python
def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project-dir", required=True)
    parser.add_argument("--user", required=True)
    parser.add_argument("--group", required=True)
    parser.add_argument("--uv-bin", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument(
        "--only-feedback",
        action="store_true",
        help="只渲染反馈服务与同步定时器（Lightsail 部署用，不要求 fetch/push 的调度配置）",
    )
    args = parser.parse_args()

    project_dir = Path(args.project_dir).resolve()
    output_dir = Path(args.output_dir).resolve()
    template_dir = project_dir / "systemd"

    config_path = project_dir / "config.json"
    with open(config_path, "r", encoding="utf-8") as f:
        config = json.load(f)

    feedback_enabled = config.get("feedback", {}).get("enabled", False)

    log_retention = config.get("log", {}).get("retention_days", 7)
    if not isinstance(log_retention, int) or log_retention <= 0:
        raise ValueError(f"log.retention_days 必须是正整数: {log_retention}")

    common = {
        "PROJECT_DIR": str(project_dir),
        "USER": args.user,
        "GROUP": args.group,
        "UV_BIN": args.uv_bin,
    }

    summary = []
    if args.only_feedback:
        if not feedback_enabled:
            print("❌ --only-feedback 需要 config.feedback.enabled 为 true", file=sys.stderr)
            return 2
        renderings = [
            ("dnews-feedback.service.tmpl", "dnews-feedback.service", {}),
            ("dnews-feedback-sync.service.tmpl", "dnews-feedback-sync.service", {}),
            ("dnews-feedback-sync.timer.tmpl", "dnews-feedback-sync.timer", {}),
            ("journald-dnews.conf.tmpl", "journald-dnews.conf",
             {"LOG_RETENTION_DAYS": log_retention}),
        ]
        summary.append("  反馈机器人  → 常驻服务 dnews-feedback.service（Restart=always）")
        summary.append("  同步定时器  → 每 10 分钟（S3 fetch 文件 + git pull）")
        summary.append(f"  日志保留    → {log_retention} 天")
    else:
        fetch_min = config["schedule"]["fetch_interval_minutes"]
        if not isinstance(fetch_min, int) or fetch_min <= 0:
            raise ValueError(f"fetch_interval_minutes 必须是正整数: {fetch_min}")

        push_crons = config["schedule"]["push_cron"]
        if not push_crons:
            raise ValueError("config.schedule.push_cron 不能为空")
        timezone_hours = config["schedule"].get("timezone_hours")
        push_lines = "\n".join(
            f"OnCalendar={cron_to_oncalendar(c, timezone_hours)}" for c in push_crons
        )

        renderings = [
            ("dnews-fetch.service.tmpl", "dnews-fetch.service", {}),
            ("dnews-fetch.timer.tmpl",   "dnews-fetch.timer",
             {"FETCH_INTERVAL_MIN": fetch_min}),
            ("dnews-push.service.tmpl",  "dnews-push.service", {}),
            ("dnews-push.timer.tmpl",    "dnews-push.timer",
             {"PUSH_ONCALENDAR_LINES": push_lines}),
            ("journald-dnews.conf.tmpl", "journald-dnews.conf",
             {"LOG_RETENTION_DAYS": log_retention}),
        ]
        if feedback_enabled:
            renderings.append(
                ("dnews-feedback.service.tmpl", "dnews-feedback.service", {})
            )

        summary.append(f"  fetch 间隔  → 每 {fetch_min} 分钟（间隔触发，从上次完成开始计时）")
        for c, line in zip(push_crons, push_lines.split("\n")):
            summary.append(f"  push '{c}' → {line}")
        summary.append(f"  日志保留    → {log_retention} 天")
        if feedback_enabled:
            summary.append("  反馈机器人  → 常驻服务 dnews-feedback.service（Restart=always）")

    output_dir.mkdir(parents=True, exist_ok=True)

    print(f"📂 输出目录: {output_dir}")
    for tpl_name, out_name, extra in renderings:
        tpl_path = template_dir / tpl_name
        if not tpl_path.exists():
            print(f"❌ 模板不存在: {tpl_path}", file=sys.stderr)
            return 2
        rendered = render(tpl_path, {**common, **extra})
        (output_dir / out_name).write_text(rendered, encoding="utf-8")
        print(f"  ✓ {out_name}")

    print("\n生成参数:")
    for line in summary:
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Step 5: 运行确认通过（含既有渲染测试）**

Run: `.venv/bin/python3 -m pytest tests/pytest/test_gen_units_only_feedback.py tests/pytest/test_gen_units.py tests/pytest/test_gen_units_feedback.py -q 2>&1 | tail -3`
Expected: 全部通过。

- [ ] **Step 6: 写周期同步脚本的失败测试**

Create `tests/pytest/test_feedback_sync.py`:

```python
"""Lightsail 周期同步脚本测试：用桩 runner，不跑真实 git / uv / systemctl"""

import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).parent.parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import feedback_sync  # noqa: E402
from src import state_sync  # noqa: E402
from tests.pytest.s3_fake import FakeS3  # noqa: E402


class GitRunner:
    def __init__(self, heads, changed=(), pull_rc=0, sync_rc=0):
        self.heads = list(heads)
        self.changed = list(changed)
        self.pull_rc = pull_rc
        self.sync_rc = sync_rc
        self.calls = []

    def __call__(self, cmd, **kwargs):
        self.calls.append(tuple(cmd))
        done = lambda rc=0, out="": subprocess.CompletedProcess(cmd, rc, stdout=out, stderr="boom")
        if cmd[:2] == ["git", "rev-parse"]:
            return done(0, self.heads.pop(0) + "\n")
        if cmd[:2] == ["git", "pull"]:
            return done(self.pull_rc)
        if cmd[:2] == ["git", "diff"]:
            return done(0, "\n".join(self.changed) + "\n")
        if cmd[-1] == "sync":
            return done(self.sync_rc)
        return done()


@pytest.mark.parametrize(
    "path",
    ["src/feedback/handler.py", "prompts/feedback_classify.md", "pyproject.toml", "requirements.txt", "uv.lock"],
)
def test_code_and_dependency_paths_need_restart(path):
    assert feedback_sync.needs_restart([path])


@pytest.mark.parametrize(
    "path",
    ["preferences/rules/r-1.json", "docs/plan.md", "tests/pytest/test_x.py", "scripts/feedback_sync.py", "deploy/fargate/template.yaml"],
)
def test_other_paths_do_not_need_restart(path):
    assert not feedback_sync.needs_restart([path])


def test_dependency_files_need_a_sync():
    assert feedback_sync.needs_dep_sync(["uv.lock"])
    assert not feedback_sync.needs_dep_sync(["src/a.py"])


def test_unchanged_head_does_nothing(tmp_path):
    runner = GitRunner(["a", "a"])
    assert feedback_sync.sync_git(tmp_path, runner=runner) == 0
    assert not (tmp_path / ".restart-needed").exists()
    assert not any(call[:2] == ("git", "diff") for call in runner.calls)


def test_code_change_marks_restart_without_dependency_sync(tmp_path):
    runner = GitRunner(["a", "b"], changed=["src/feedback/handler.py"])
    assert feedback_sync.sync_git(tmp_path, runner=runner) == 0
    assert (tmp_path / ".restart-needed").exists()
    assert not any(call[-1] == "sync" for call in runner.calls)


def test_dependency_change_runs_uv_sync_then_marks_restart(tmp_path, monkeypatch):
    monkeypatch.setenv("UV_BIN", "/x/uv")
    runner = GitRunner(["a", "b"], changed=["uv.lock"])
    assert feedback_sync.sync_git(tmp_path, runner=runner) == 0
    assert ("/x/uv", "sync") in runner.calls
    assert (tmp_path / ".restart-needed").exists()


def test_preferences_only_change_needs_no_restart(tmp_path):
    runner = GitRunner(["a", "b"], changed=["preferences/rules/r-1.json", "docs/plan.md"])
    assert feedback_sync.sync_git(tmp_path, runner=runner) == 0
    assert not (tmp_path / ".restart-needed").exists()


def test_pull_failure_fails_and_does_not_mark_restart(tmp_path):
    runner = GitRunner(["a"], pull_rc=1)
    assert feedback_sync.sync_git(tmp_path, runner=runner) == 1
    assert not (tmp_path / ".restart-needed").exists()


def test_uv_sync_failure_fails_and_does_not_mark_restart(tmp_path, monkeypatch):
    monkeypatch.setenv("UV_BIN", "/x/uv")
    runner = GitRunner(["a", "b"], changed=["uv.lock"], sync_rc=1)
    assert feedback_sync.sync_git(tmp_path, runner=runner) == 1
    assert not (tmp_path / ".restart-needed").exists()


def test_fetch_files_skipped_without_bucket(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("STATE_BUCKET", raising=False)
    assert feedback_sync.sync_fetch_files(tmp_path) == 0
    assert "STATE_BUCKET" in capsys.readouterr().out


def test_fetch_files_downloads_only_fetch_json(tmp_path, monkeypatch):
    s3 = FakeS3({"news-data/fetch-a.json": b"[]", "news-data/push-a.md": b"p"})
    monkeypatch.setenv("STATE_BUCKET", "bkt")
    monkeypatch.setattr(state_sync, "_client", lambda **kw: s3)
    assert feedback_sync.sync_fetch_files(tmp_path) == 0
    assert [p.name for p in (tmp_path / "news-data").iterdir()] == ["fetch-a.json"]


def test_fetch_files_failure_returns_one(tmp_path, monkeypatch):
    class Boom(FakeS3):
        def list_objects_v2(self, **kwargs):
            raise RuntimeError("down")

    monkeypatch.setenv("STATE_BUCKET", "bkt")
    monkeypatch.setattr(state_sync, "_client", lambda **kw: Boom())
    assert feedback_sync.sync_fetch_files(tmp_path) == 1


def test_main_runs_both_steps_even_if_the_first_fails(monkeypatch):
    calls = []
    monkeypatch.setattr(feedback_sync, "sync_fetch_files", lambda p: calls.append("fetch") or 1)
    monkeypatch.setattr(feedback_sync, "sync_git", lambda p: calls.append("git") or 0)
    assert feedback_sync.main() == 1
    assert calls == ["fetch", "git"]
```

- [ ] **Step 7: 运行确认失败**

Run: `.venv/bin/python3 -m pytest tests/pytest/test_feedback_sync.py -q 2>&1 | tail -4`
Expected: FAIL，`ModuleNotFoundError: No module named 'feedback_sync'`。

- [ ] **Step 8: 实现 `scripts/feedback_sync.py`**

Create `scripts/feedback_sync.py`:

```python
#!/usr/bin/env python3
"""Lightsail 上反馈服务的周期同步：下载 S3 的 fetch 文件、git pull、必要时标记重启。

由 dnews-feedback-sync.timer 每 10 分钟触发。需要重启时写 .restart-needed 标记，
由 service 的 ExecStartPost=+ 以 root 身份重启 dnews-feedback.service。
preferences/ 变化不需要重启（反馈服务每条消息都会重新读取）。
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

RESTART_PATHS = ("src/", "prompts/", "pyproject.toml", "requirements.txt", "uv.lock")
DEP_FILES = ("pyproject.toml", "requirements.txt", "uv.lock")
RESTART_FLAG = ".restart-needed"


def needs_restart(changed) -> bool:
    return any(path.startswith(RESTART_PATHS) for path in changed)


def needs_dep_sync(changed) -> bool:
    return any(path in DEP_FILES for path in changed)


def _git(runner, project_dir, *args):
    return runner(["git", *args], cwd=str(project_dir), capture_output=True, text=True)


def sync_git(project_dir, runner=subprocess.run) -> int:
    project_dir = Path(project_dir)
    before = _git(runner, project_dir, "rev-parse", "HEAD")
    if before.returncode != 0:
        print(f"❌ git rev-parse 失败: {before.stderr}")
        return 1
    pull = _git(runner, project_dir, "pull", "--ff-only")
    if pull.returncode != 0:
        print(f"❌ git pull 失败: {pull.stderr}")
        return 1
    after = _git(runner, project_dir, "rev-parse", "HEAD")
    old, new = before.stdout.strip(), after.stdout.strip()
    if old == new:
        print("ℹ️ 代码无更新")
        return 0
    diff = _git(runner, project_dir, "diff", "--name-only", old, new)
    changed = diff.stdout.split()
    print(f"⬇️ 代码已更新 {old[:7]} → {new[:7]}，变更 {len(changed)} 个文件")
    if needs_dep_sync(changed):
        uv_bin = os.environ.get("UV_BIN") or shutil.which("uv") or "uv"
        result = runner([uv_bin, "sync"], cwd=str(project_dir), capture_output=True, text=True)
        if result.returncode != 0:
            print(f"❌ uv sync 失败: {result.stderr}")
            return 1
    if needs_restart(changed):
        (project_dir / RESTART_FLAG).write_text("", encoding="utf-8")
        print("🔁 已标记重启 dnews-feedback.service")
    return 0


def sync_fetch_files(project_dir) -> int:
    from src.state_sync import NEWS_PREFIX, is_fetch_file, pull, state_bucket

    bucket = state_bucket()
    if not bucket:
        print("ℹ️ 未设置 STATE_BUCKET，跳过 fetch 文件同步")
        return 0
    try:
        count = pull(bucket, NEWS_PREFIX, Path(project_dir) / "news-data", only=is_fetch_file)
    except Exception as exc:
        print(f"❌ 同步 fetch 文件失败: {exc}")
        return 1
    print(f"⬇️ 已同步 {count} 个 fetch 文件")
    return 0


def main() -> int:
    project_dir = Path(os.environ.get("PROJECT_DIR") or REPO_ROOT)
    fetch_status = sync_fetch_files(project_dir)
    git_status = sync_git(project_dir)
    return 1 if (fetch_status or git_status) else 0


if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Step 9: 运行确认通过**

Run: `.venv/bin/python3 -m pytest tests/pytest/test_feedback_sync.py tests/pytest/test_gen_units_only_feedback.py -q 2>&1 | tail -3`
Expected: 全部通过。

- [ ] **Step 10: Commit**

```bash
git add systemd/ scripts/_gen_units.py scripts/feedback_sync.py tests/pytest/test_gen_units_only_feedback.py tests/pytest/test_feedback_sync.py
git commit -m "feat(deploy): Lightsail 反馈服务的同步单元、周期同步脚本与 --only-feedback"
```

---

### Task 8: 配置拉取脚本与 Lightsail bootstrap

**Files:**
- Create: `scripts/pull_config.py`
- Create: `scripts/bootstrap-feedback.sh`
- Create: `tests/pytest/test_pull_config.py`
- Create: `tests/pytest/test_bootstrap_feedback.py`

**Interfaces:**
- Consumes: Task 7 的 `python scripts/_gen_units.py --only-feedback`；Task 5 的密钥命名（`ai-daily/config`、`ai-daily/env`）。
- Produces（Task 10、Task 11 的运维手册依赖）：
  - `scripts/pull_config.py`：`parse_env_secret(text) -> str`、`write_private_file(path, text) -> None`、`fetch_secret(secret_id, region) -> str`、`main(argv=None) -> int`，参数 `--config-secret`、`--env-secret`、`--project-dir`、`--region`（可选）
  - `scripts/bootstrap-feedback.sh [--dry-run]`，可由环境变量覆盖 `APP_USER`（默认 `aidaily`）、`APP_DIR`（默认 `/opt/ai-daily`）、`REPO_URL`、`CONFIG_SECRET`、`ENV_SECRET`、`AWS_DEFAULT_REGION`（默认 `ap-southeast-1`）

- [ ] **Step 1: 写 `pull_config` 的失败测试**

Create `tests/pytest/test_pull_config.py`:

```python
"""pull_config 测试：把 Secrets Manager 的内容写成 config.json 与 .env"""

import json
import stat
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).parent.parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import pull_config  # noqa: E402


class TestParseEnvSecret:
    def test_renders_quoted_lines_in_order(self):
        text = pull_config.parse_env_secret(
            json.dumps({"DISCORD_BOT_TOKEN": "abc", "STATE_BUCKET": "b-1"})
        )
        assert text == 'DISCORD_BOT_TOKEN="abc"\nSTATE_BUCKET="b-1"\n'

    def test_quotes_and_backslashes_are_escaped(self):
        text = pull_config.parse_env_secret(json.dumps({"K": 'a"b\\c'}))
        assert text == 'K="a\\"b\\\\c"\n'

    @pytest.mark.parametrize(
        "secret",
        ["not json", "[]", "{}", '{"lower": "x"}', '{"1K": "x"}', '{"K": 1}', '{"K": "a\\nb"}'],
    )
    def test_invalid_secret_is_rejected(self, secret):
        with pytest.raises(ValueError):
            pull_config.parse_env_secret(secret)


class TestWritePrivateFile:
    def test_mode_is_600(self, tmp_path):
        path = tmp_path / ".env"
        pull_config.write_private_file(path, "A=1\n")
        assert path.read_text() == "A=1\n"
        assert stat.S_IMODE(path.stat().st_mode) == 0o600

    def test_existing_world_readable_file_becomes_private(self, tmp_path):
        path = tmp_path / ".env"
        path.write_text("old")
        path.chmod(0o644)
        pull_config.write_private_file(path, "new")
        assert path.read_text() == "new"
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        assert [p.name for p in tmp_path.iterdir()] == [".env"]


class TestMain:
    def _patch(self, monkeypatch, secrets):
        monkeypatch.setattr(pull_config, "fetch_secret", lambda secret_id, region: secrets[secret_id])

    def test_writes_config_and_env(self, tmp_path, monkeypatch):
        self._patch(
            monkeypatch,
            {"cfg": '{"feedback": {"enabled": true}}', "env": '{"STATE_BUCKET": "b"}'},
        )
        code = pull_config.main(
            ["--config-secret", "cfg", "--env-secret", "env", "--project-dir", str(tmp_path)]
        )
        assert code == 0
        assert json.loads((tmp_path / "config.json").read_text()) == {"feedback": {"enabled": True}}
        assert (tmp_path / ".env").read_text() == 'STATE_BUCKET="b"\n'
        for name in ("config.json", ".env"):
            assert stat.S_IMODE((tmp_path / name).stat().st_mode) == 0o600

    def test_non_object_config_writes_nothing(self, tmp_path, monkeypatch):
        self._patch(monkeypatch, {"cfg": "[]", "env": '{"A": "1"}'})
        with pytest.raises(ValueError):
            pull_config.main(
                ["--config-secret", "cfg", "--env-secret", "env", "--project-dir", str(tmp_path)]
            )
        assert list(tmp_path.iterdir()) == []

    def test_bad_env_secret_writes_nothing(self, tmp_path, monkeypatch):
        self._patch(monkeypatch, {"cfg": "{}", "env": "not json"})
        with pytest.raises(ValueError):
            pull_config.main(
                ["--config-secret", "cfg", "--env-secret", "env", "--project-dir", str(tmp_path)]
            )
        assert list(tmp_path.iterdir()) == []
```

- [ ] **Step 2: 运行确认失败**

Run: `.venv/bin/python3 -m pytest tests/pytest/test_pull_config.py -q 2>&1 | tail -4`
Expected: FAIL，`ModuleNotFoundError: No module named 'pull_config'`。

- [ ] **Step 3: 实现 `scripts/pull_config.py`**

Create `scripts/pull_config.py`:

```python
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
```

- [ ] **Step 4: 运行确认通过**

Run: `.venv/bin/python3 -m pytest tests/pytest/test_pull_config.py -q 2>&1 | tail -3`
Expected: 全部通过。

- [ ] **Step 5: 写 bootstrap 的失败测试**

Create `tests/pytest/test_bootstrap_feedback.py`:

```python
"""Lightsail bootstrap 测试：只测语法与 --dry-run，绝不真正改动系统"""

import os
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).parent.parent.parent
SCRIPT = REPO_ROOT / "scripts" / "bootstrap-feedback.sh"


def _dry_run(**env):
    base = {
        "PATH": os.environ["PATH"],
        "APP_USER": "aidaily-test-nouser",
        "APP_DIR": "/tmp/aidaily-bootstrap-test-should-not-exist",
    }
    return subprocess.run(
        ["bash", str(SCRIPT), "--dry-run"],
        capture_output=True,
        text=True,
        env={**base, **env},
        timeout=30,
    )


def test_script_has_valid_bash_syntax():
    assert subprocess.run(["bash", "-n", str(SCRIPT)]).returncode == 0


def test_dry_run_prints_every_step_and_changes_nothing(tmp_path):
    app_dir = tmp_path / "app"
    result = _dry_run(APP_DIR=str(app_dir))
    assert result.returncode == 0, result.stderr
    for fragment in [
        "useradd",
        "git clone",
        "pull_config.py",
        "_gen_units.py",
        "--only-feedback",
        "systemctl enable dnews-feedback.service dnews-feedback-sync.timer",
        "systemctl restart dnews-feedback.service",
    ]:
        assert fragment in result.stdout, fragment
    assert not app_dir.exists()


def test_dry_run_honours_overrides():
    result = _dry_run(
        APP_USER="someone-else-nouser",
        CONFIG_SECRET="x/config",
        ENV_SECRET="x/env",
        AWS_DEFAULT_REGION="eu-west-1",
    )
    assert "someone-else-nouser" in result.stdout
    assert "x/config" in result.stdout and "x/env" in result.stdout
    assert "eu-west-1" in result.stdout


def test_script_never_touches_other_services_or_the_network():
    text = SCRIPT.read_text()
    forbidden = [
        "ufw", "iptables", "nftables", "openvpn", "wireguard", "wg-quick", "sshd",
        "netplan", "resolv.conf", "systemctl stop", "systemctl disable",
        "systemctl mask", "apt-get remove", "apt-get purge", "reboot", "shutdown",
    ]
    assert [word for word in forbidden if word in text] == []
```

- [ ] **Step 6: 运行确认失败**

Run: `.venv/bin/python3 -m pytest tests/pytest/test_bootstrap_feedback.py -q 2>&1 | tail -4`
Expected: FAIL（脚本不存在，`bash -n` 返回非 0）。

- [ ] **Step 7: 实现 `scripts/bootstrap-feedback.sh`**

Create `scripts/bootstrap-feedback.sh`（并 `chmod +x`）:

```bash
#!/usr/bin/env bash
# Lightsail 上部署反馈服务：只安装 dnews-feedback 与同步定时器，幂等，重跑即重建。
# 前提：已把 IAM 用户 aidaily 的访问密钥放到 /home/aidaily/.aws/credentials（权限 600，属主 aidaily）。
# 用法：sudo bash scripts/bootstrap-feedback.sh [--dry-run]
#   --dry-run  只打印将要执行的步骤，不做任何改动
# 环境变量（均有默认值）：APP_USER APP_DIR REPO_URL CONFIG_SECRET ENV_SECRET AWS_DEFAULT_REGION
# 全新机器上还没有仓库时，先单独下载本脚本再运行：
#   curl -fsSL https://raw.githubusercontent.com/CurryXuXiaoGang/ai-daily/main/scripts/bootstrap-feedback.sh -o bootstrap-feedback.sh
set -euo pipefail

APP_USER="${APP_USER:-aidaily}"
APP_DIR="${APP_DIR:-/opt/ai-daily}"
REPO_URL="${REPO_URL:-https://github.com/CurryXuXiaoGang/ai-daily.git}"
CONFIG_SECRET="${CONFIG_SECRET:-ai-daily/config}"
ENV_SECRET="${ENV_SECRET:-ai-daily/env}"
REGION="${AWS_DEFAULT_REGION:-ap-southeast-1}"

DRY_RUN=0
if [[ "${1:-}" == "--dry-run" ]]; then
    DRY_RUN=1
fi

APP_HOME="/home/$APP_USER"
UV_BIN="$APP_HOME/.local/bin/uv"
STAGE="${TMPDIR:-/tmp}/aidaily-units.$$"

run() {
    if [[ "$DRY_RUN" -eq 1 ]]; then
        echo "[dry-run] $*"
    else
        "$@"
    fi
}
run_as() { run sudo -u "$APP_USER" -H "$@"; }
step() { echo; echo "▶ $*"; }

if [[ "$DRY_RUN" -eq 0 && "$(id -u)" -ne 0 ]]; then
    echo "❌ 需要 root 权限，请用 sudo 运行" >&2
    exit 1
fi

step "[1/8] 安装基础依赖（git curl ca-certificates）"
run apt-get update -y
run apt-get install -y git curl ca-certificates

step "[2/8] 创建用户 $APP_USER"
if id "$APP_USER" >/dev/null 2>&1; then
    echo "  用户已存在，跳过"
else
    run useradd --create-home --shell /bin/bash "$APP_USER"
fi

step "[3/8] 检查 AWS 凭证"
CRED="$APP_HOME/.aws/credentials"
if [[ "$DRY_RUN" -eq 1 ]]; then
    echo "[dry-run] 检查 $CRED 是否存在"
elif [[ ! -f "$CRED" ]]; then
    echo "❌ 缺少 $CRED：请先放入 IAM 用户 aidaily 的访问密钥（权限 600，属主 $APP_USER）" >&2
    exit 1
fi

step "[4/8] 安装 uv"
run_as sh -c 'command -v "$HOME/.local/bin/uv" >/dev/null 2>&1 || curl -LsSf https://astral.sh/uv/install.sh | sh'

step "[5/8] 获取代码到 $APP_DIR"
run mkdir -p "$APP_DIR"
run chown "$APP_USER:$APP_USER" "$APP_DIR"
if [[ -d "$APP_DIR/.git" ]]; then
    run_as git -C "$APP_DIR" pull --ff-only
else
    run_as git clone "$REPO_URL" "$APP_DIR"
fi

step "[6/8] 安装依赖并从 Secrets Manager 拉取配置"
run_as env "AWS_DEFAULT_REGION=$REGION" "$UV_BIN" sync --project "$APP_DIR"
run_as env "AWS_DEFAULT_REGION=$REGION" "$UV_BIN" run --project "$APP_DIR" \
    python "$APP_DIR/scripts/pull_config.py" \
    --config-secret "$CONFIG_SECRET" --env-secret "$ENV_SECRET" \
    --project-dir "$APP_DIR" --region "$REGION"

step "[7/8] 渲染并安装 systemd 单元（只含反馈服务与同步定时器）"
run mkdir -p "$STAGE"
run chown "$APP_USER:$APP_USER" "$STAGE"
run_as "$UV_BIN" run --project "$APP_DIR" python "$APP_DIR/scripts/_gen_units.py" --only-feedback \
    --project-dir "$APP_DIR" --user "$APP_USER" --group "$APP_USER" \
    --uv-bin "$UV_BIN" --output-dir "$STAGE"
run install -m 644 "$STAGE/dnews-feedback.service" /etc/systemd/system/
run install -m 644 "$STAGE/dnews-feedback-sync.service" /etc/systemd/system/
run install -m 644 "$STAGE/dnews-feedback-sync.timer" /etc/systemd/system/
run mkdir -p /etc/systemd/journald@dnews.conf.d
run install -m 644 "$STAGE/journald-dnews.conf" /etc/systemd/journald@dnews.conf.d/retention.conf
run rm -r "$STAGE"
run systemctl daemon-reload
run systemctl restart systemd-journald@dnews.service || true

step "[8/8] 启用并启动"
run systemctl enable dnews-feedback.service dnews-feedback-sync.timer
run systemctl restart dnews-feedback.service
run systemctl restart dnews-feedback-sync.timer

echo
echo "✅ 完成。查看状态：systemctl status dnews-feedback.service dnews-feedback-sync.timer"
echo "   查看日志：journalctl --namespace=dnews -u dnews-feedback.service -f"
```

Run: `chmod +x scripts/bootstrap-feedback.sh`

- [ ] **Step 8: 运行确认通过**

Run: `.venv/bin/python3 -m pytest tests/pytest/test_bootstrap_feedback.py tests/pytest/test_pull_config.py -q 2>&1 | tail -3`
Expected: 全部通过。再手动看一眼 dry-run 输出：`APP_USER=aidaily-test-nouser bash scripts/bootstrap-feedback.sh --dry-run | head -40`，确认每一步都以 `[dry-run]` 开头且没有真实改动。

- [ ] **Step 9: Commit**

```bash
git add scripts/pull_config.py scripts/bootstrap-feedback.sh tests/pytest/test_pull_config.py tests/pytest/test_bootstrap_feedback.py
git commit -m "feat(deploy): Lightsail bootstrap 与 Secrets Manager 配置拉取（幂等，支持 --dry-run）"
```

---

### Task 9: GitHub Actions 工作流

**Files:**
- Create: `.github/workflows/deploy-fargate.yml`
- Create: `.github/workflows/docker-build.yml`
- Create: `tests/pytest/test_fargate_workflows.py`

**Interfaces:**
- Consumes: Task 5 的栈参数名（`ImageTag`、`ClusterName`、`TaskSecurityGroupId`、`SubnetIds`、`ConfigSecretArn`、`EnvSecretArn`、`LlmSecretArn`、`SchedulesEnabled`）；Task 3 的 `scripts/_gen_schedule.py --config --template --output`；Task 6 的角色与 ECR 仓库名；GitHub Actions 变量 `AWS_REGION`、`AWS_DEPLOY_ROLE_ARN`、`CFN_SERVICE_ROLE_ARN`、`CLUSTER_NAME`、`TASK_SG_ID`、`SUBNET_IDS`（Task 11 负责设置）。
- Produces: 合并到 `main`（`docs/**`、`tests/**`、`**/*.md` 之外的改动）后自动构建、推送并部署；`workflow_dispatch` 的输入 `schedules_enabled`（`keep` / `true` / `false`，默认 `keep`）；PR 上的构建冒烟检查 `docker-build`（不是 `main` 保护的必选检查，不得改动 `scripts/protect-main.sh`）。

- [ ] **Step 1: 写失败的测试**

Create `tests/pytest/test_fargate_workflows.py`:

```python
"""工作流静态测试：只能用 OIDC、不得写死账号或资源 ID、参数名与应用栈模板一致"""

import re
from pathlib import Path

import yaml

from tests.pytest.cfn_helpers import load_template

REPO_ROOT = Path(__file__).parent.parent.parent
WORKFLOWS = REPO_ROOT / ".github" / "workflows"
DEPLOY = WORKFLOWS / "deploy-fargate.yml"
BUILD = WORKFLOWS / "docker-build.yml"


def _load(path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _triggers(workflow):
    # PyYAML 会把裸写的 on 解析成 True
    return workflow.get("on") or workflow.get(True)


def test_deploy_runs_only_after_merge_to_main_or_manually():
    triggers = _triggers(_load(DEPLOY))
    assert triggers["push"]["branches"] == ["main"]
    assert "pull_request" not in triggers
    assert {"docs/**", "tests/**", "**/*.md"} <= set(triggers["push"]["paths-ignore"])
    assert triggers["workflow_dispatch"]["inputs"]["schedules_enabled"]["default"] == "keep"
    assert set(triggers["workflow_dispatch"]["inputs"]["schedules_enabled"]["options"]) == {"keep", "true", "false"}


def test_deploy_uses_oidc_and_never_stored_keys():
    workflow = _load(DEPLOY)
    assert workflow["permissions"]["id-token"] == "write"
    text = DEPLOY.read_text(encoding="utf-8")
    assert "AWS_ACCESS_KEY_ID" not in text and "AWS_SECRET_ACCESS_KEY" not in text
    assert "vars.AWS_DEPLOY_ROLE_ARN" in text and "vars.AWS_REGION" in text


def test_deploy_is_serialized_and_runs_on_an_arm_runner():
    workflow = _load(DEPLOY)
    assert workflow["concurrency"]["cancel-in-progress"] is False
    assert workflow["jobs"]["deploy"]["runs-on"] == "ubuntu-24.04-arm"


def test_deploy_hands_the_stack_to_the_service_role():
    text = DEPLOY.read_text(encoding="utf-8")
    assert '--role-arn "$CFN_SERVICE_ROLE_ARN"' in text
    assert "--capabilities CAPABILITY_NAMED_IAM" in text
    assert "--no-fail-on-empty-changeset" in text
    assert "--stack-name ai-daily-app" in text


def test_deploy_overrides_match_the_template_parameters():
    template = load_template((REPO_ROOT / "deploy" / "fargate" / "template.yaml").read_text(encoding="utf-8"))
    text = DEPLOY.read_text(encoding="utf-8")
    passed = set(re.findall(r'"([A-Za-z]+)=', text))
    assert {
        "ImageTag", "ClusterName", "TaskSecurityGroupId", "SubnetIds",
        "ConfigSecretArn", "EnvSecretArn", "LlmSecretArn",
    } <= passed
    assert passed <= set(template["Parameters"])


def test_deploy_schedule_switch_is_only_overridden_when_asked():
    text = DEPLOY.read_text(encoding="utf-8")
    assert '"$SCHEDULES_INPUT" != "keep"' in text
    assert 'OVERRIDES+=("SchedulesEnabled=$SCHEDULES_INPUT")' in text


def test_deploy_renders_schedules_from_the_config_secret_and_cleans_up():
    text = DEPLOY.read_text(encoding="utf-8")
    assert "scripts/_gen_schedule.py" in text
    assert "--secret-id ai-daily/config" in text
    assert 'rm -f "$RUNNER_TEMP/config.json"' in text


def test_deploy_hardcodes_no_account_or_network_identifiers():
    text = DEPLOY.read_text(encoding="utf-8")
    assert not re.search(r"\b\d{12}\b", text)
    assert not re.search(r"\bsubnet-[0-9a-f]{8}", text)
    assert not re.search(r"\bsg-[0-9a-f]{8}", text)


def test_docker_build_checks_pull_requests_without_publishing():
    workflow = _load(BUILD)
    paths = set(_triggers(workflow)["pull_request"]["paths"])
    assert {"Dockerfile", ".dockerignore", "docker/**", "requirements.txt", "src/**"} <= paths
    text = BUILD.read_text(encoding="utf-8")
    assert "docker push" not in text and "configure-aws-credentials" not in text
    assert workflow["permissions"] == {"contents": "read"}


def test_docker_build_smoke_tests_the_image():
    text = BUILD.read_text(encoding="utf-8")
    assert "docker build -t ai-daily:pr ." in text
    assert "import src.main, src.state_sync" in text
    assert "-m src.state_sync pull" in text
```

- [ ] **Step 2: 运行确认失败**

Run: `.venv/bin/python3 -m pytest tests/pytest/test_fargate_workflows.py -q 2>&1 | tail -4`
Expected: FAIL，`FileNotFoundError: .../deploy-fargate.yml`。

- [ ] **Step 3: 写部署工作流**

Create `.github/workflows/deploy-fargate.yml`:

```yaml
name: deploy-fargate

# 合并到 main 后构建镜像并部署应用栈。
# 首次上线前必须先完成 deploy/fargate/README.md 里的一次性准备（管理员栈、三个密钥、GitHub 变量）。
on:
  push:
    branches: [main]
    paths-ignore:
      - "docs/**"
      - "tests/**"
      - "**/*.md"
  workflow_dispatch:
    inputs:
      schedules_enabled:
        description: "调度开关（keep = 沿用栈里当前的值）"
        type: choice
        options: [keep, "true", "false"]
        default: keep

permissions:
  id-token: write
  contents: read

concurrency:
  group: deploy-fargate
  cancel-in-progress: false

jobs:
  deploy:
    runs-on: ubuntu-24.04-arm
    timeout-minutes: 30
    steps:
      - uses: actions/checkout@v4

      - uses: aws-actions/configure-aws-credentials@v4
        with:
          role-to-assume: ${{ vars.AWS_DEPLOY_ROLE_ARN }}
          aws-region: ${{ vars.AWS_REGION }}

      - id: ecr
        uses: aws-actions/amazon-ecr-login@v2

      - name: 构建并推送镜像
        env:
          REGISTRY: ${{ steps.ecr.outputs.registry }}
        run: |
          IMAGE="$REGISTRY/ai-daily:$GITHUB_SHA"
          docker build -t "$IMAGE" .
          docker push "$IMAGE"

      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"

      - name: 按 config.json 渲染调度
        run: |
          aws secretsmanager get-secret-value --secret-id ai-daily/config \
            --query SecretString --output text > "$RUNNER_TEMP/config.json"
          python scripts/_gen_schedule.py \
            --config "$RUNNER_TEMP/config.json" \
            --template deploy/fargate/template.yaml \
            --output "$RUNNER_TEMP/template.yaml"
          rm -f "$RUNNER_TEMP/config.json"

      - name: 部署应用栈
        env:
          CFN_SERVICE_ROLE_ARN: ${{ vars.CFN_SERVICE_ROLE_ARN }}
          CLUSTER_NAME: ${{ vars.CLUSTER_NAME }}
          TASK_SG_ID: ${{ vars.TASK_SG_ID }}
          SUBNET_IDS: ${{ vars.SUBNET_IDS }}
          SCHEDULES_INPUT: ${{ inputs.schedules_enabled }}
        run: |
          secret_arn() {
            aws secretsmanager describe-secret --secret-id "$1" --query ARN --output text
          }
          OVERRIDES=(
            "ImageTag=$GITHUB_SHA"
            "ClusterName=$CLUSTER_NAME"
            "TaskSecurityGroupId=$TASK_SG_ID"
            "SubnetIds=$SUBNET_IDS"
            "ConfigSecretArn=$(secret_arn ai-daily/config)"
            "EnvSecretArn=$(secret_arn ai-daily/env)"
            "LlmSecretArn=$(secret_arn ai-daily/llm-key)"
          )
          if [[ -n "$SCHEDULES_INPUT" && "$SCHEDULES_INPUT" != "keep" ]]; then
            OVERRIDES+=("SchedulesEnabled=$SCHEDULES_INPUT")
          fi
          aws cloudformation deploy \
            --stack-name ai-daily-app \
            --template-file "$RUNNER_TEMP/template.yaml" \
            --role-arn "$CFN_SERVICE_ROLE_ARN" \
            --capabilities CAPABILITY_NAMED_IAM \
            --no-fail-on-empty-changeset \
            --parameter-overrides "${OVERRIDES[@]}"
```

- [ ] **Step 4: 写 PR 构建检查工作流**

Create `.github/workflows/docker-build.yml`:

```yaml
name: docker-build

# PR 上只构建并冒烟，不推送；不是 main 保护的必选检查（它带路径过滤）。
on:
  pull_request:
    paths:
      - Dockerfile
      - .dockerignore
      - "docker/**"
      - requirements.txt
      - "src/**"
      - "prompts/**"
      - "resources/**"

permissions:
  contents: read

jobs:
  docker-build:
    runs-on: ubuntu-24.04-arm
    timeout-minutes: 20
    steps:
      - uses: actions/checkout@v4

      - name: 构建镜像
        run: docker build -t ai-daily:pr .

      - name: 冒烟：依赖齐全、入口可导入
        run: |
          docker run --rm --entrypoint python ai-daily:pr -c "import src.main, src.state_sync"
          docker run --rm --entrypoint python ai-daily:pr -m src.state_sync pull
```

- [ ] **Step 5: 运行确认通过**

Run: `.venv/bin/python3 -m pytest tests/pytest/test_fargate_workflows.py tests/pytest/test_validate_preferences.py -q 2>&1 | tail -3`
Expected: 全部通过（既有的 `validate-preferences` workflow 测试不受影响）。

- [ ] **Step 6: Commit**

```bash
git add .github/workflows/deploy-fargate.yml .github/workflows/docker-build.yml tests/pytest/test_fargate_workflows.py
git commit -m "feat(deploy): 合并后构建并部署的 GitHub Actions，以及 PR 上的镜像构建检查"
```

---

### Task 10: 文档同步与运维手册

**Files:**
- Create: `deploy/fargate/README.md`
- Create: `tests/pytest/test_deploy_docs.py`
- Modify: `docs/tech-spec.md`、`docs/plan.md`、`README.md`、`docs/agent-playbook.md`

**Interfaces:**
- Consumes: 前面所有任务产出的名称（栈、密钥、变量、脚本、环境变量）。
- Produces: `deploy/fargate/README.md`（Task 11 按它执行）；`docs/tech-spec.md` 新增章节标题 `## 云端部署形态（Fargate + Lightsail）`；`docs/plan.md` 新增 4 条决策与一条"已实现、待上线"的进度。

- [ ] **Step 1: 写失败的测试（文档与代码保持一致）**

Create `tests/pytest/test_deploy_docs.py`:

```python
"""文档一致性测试：项目规则要求代码与 docs/ 同步"""

import re
from pathlib import Path

REPO_ROOT = Path(__file__).parent.parent.parent


def _read(rel):
    return (REPO_ROOT / rel).read_text(encoding="utf-8")


def test_runbook_covers_every_github_variable_the_workflow_uses():
    used = set(re.findall(r"vars\.([A-Z_]+)", _read(".github/workflows/deploy-fargate.yml")))
    runbook = _read("deploy/fargate/README.md")
    assert used
    assert [name for name in sorted(used) if name not in runbook] == []


def test_runbook_covers_stacks_secrets_and_commands():
    runbook = _read("deploy/fargate/README.md")
    for needle in [
        "ai-daily-ci", "ai-daily-app", "ai-daily/config", "ai-daily/env", "ai-daily/llm-key",
        "bootstrap-feedback.sh", "schedules_enabled", "create-access-key", "run-task",
    ]:
        assert needle in runbook, needle


def test_runbook_contains_no_real_identifiers():
    runbook = _read("deploy/fargate/README.md")
    assert not re.search(r"\b\d{12}\b", runbook)
    assert not re.search(r"\b(subnet|sg)-[0-9a-f]{8}", runbook)


def test_tech_spec_documents_the_cloud_deployment():
    spec = _read("docs/tech-spec.md")
    for needle in ["## 云端部署形态（Fargate + Lightsail）", "STATE_BUCKET", "AWS_DEFAULT_REGION", "state_sync", "_gen_schedule"]:
        assert needle in spec, needle


def test_no_stale_ec2_worker_wording():
    for rel in ["docs/tech-spec.md", "docs/agent-playbook.md", "README.md", "docs/plan.md"]:
        text = _read(rel)
        assert "EC2 上的 worker" not in text, rel
        assert "EC2 worker" not in text, rel


def test_plan_records_the_decisions():
    plan = _read("docs/plan.md")
    for needle in ["云端部署形态", "调度来源", "部署权限边界", "Lightsail 上的长期密钥"]:
        assert needle in plan, needle
```

- [ ] **Step 2: 运行确认失败**

Run: `.venv/bin/python3 -m pytest tests/pytest/test_deploy_docs.py -q 2>&1 | tail -6`
Expected: FAIL（手册不存在，`docs/` 还没更新）。

- [ ] **Step 3: 写运维手册**

Create `deploy/fargate/README.md`:

````markdown
# Fargate + Lightsail 部署手册

设计见 [`docs/superpowers/specs/2026-12-11-fargate-deployment-design.md`](../../docs/superpowers/specs/2026-12-11-fargate-deployment-design.md)。

| 部分 | 位置 |
|---|---|
| fetch / push | ECS Fargate（复用集群与网络），EventBridge Scheduler 定时触发一次性任务 |
| 反馈服务 | Lightsail 实例 `curry`，systemd 常驻，运行用户 `aidaily` |
| 状态 | S3 桶 `ai-daily-<账号ID>-<区域>`：`news-data/`（8 天过期）、`feedback/cursor.json` |
| 配置与密钥 | Secrets Manager：`ai-daily/config`、`ai-daily/env`、`ai-daily/llm-key` |

> 下面的命令会修改共享的 AWS / GitHub 设置，逐条执行并核对输出。`<...>` 是需要你替换的值，不要把真实值提交进仓库。

## 一、一次性准备（管理员）

### 1. 部署管理员栈 `ai-daily-ci`

创建 ECR 仓库 `ai-daily`、GitHub 部署角色 `ai-daily-github-deploy`、CloudFormation 服务角色 `ai-daily-cfn-service`。前提：账号里已有 GitHub 的 OIDC 提供方 `token.actions.githubusercontent.com`。

```bash
aws cloudformation deploy \
  --stack-name ai-daily-ci \
  --template-file deploy/fargate/ci.yaml \
  --capabilities CAPABILITY_NAMED_IAM
aws cloudformation describe-stacks --stack-name ai-daily-ci \
  --query 'Stacks[0].Outputs' --output table
```

记下输出里的 `DeployRoleArn` 和 `CfnServiceRoleArn`。

### 2. 创建三个密钥

- `ai-daily/config`：部署环境用的 `config.json`。从本机 `config.json` 复制成 `config.aws.json`（已被 `.gitignore`），修改：`llm.provider` 改为 `deepseek`；删掉 `llm.sso`、`llm.apiKeyCommand` 以及任何网关地址；加上 `"secretId": "ai-daily/llm-key"` 和 `"awsRegion": "<区域>"`；`push.discord.enabled` 为 `true`、`push.log.enabled` 为 `false`；保留 `schedule` 与 `feedback`（含 `channel_id`、`allowed_user_id`、`intake`）。
- `ai-daily/env`：JSON 对象 `env.aws.json`（已被 `.gitignore`）：

  ```json
  {
    "DISCORD_WEBHOOK_URL": "<webhook 地址>",
    "DISCORD_BOT_TOKEN": "<机器人 token>",
    "STATE_BUCKET": "ai-daily-<账号ID>-<区域>",
    "AWS_DEFAULT_REGION": "<区域>"
  }
  ```

  不要放 `SSL_CERT_FILE`、`REQUESTS_CA_BUNDLE`（只是本机代理用）。
- `ai-daily/llm-key`：纯文本的 LLM 密钥。

```bash
aws secretsmanager create-secret --name ai-daily/config --secret-string file://config.aws.json
aws secretsmanager create-secret --name ai-daily/env --secret-string file://env.aws.json
read -rs LLM_KEY && aws secretsmanager create-secret --name ai-daily/llm-key --secret-string "$LLM_KEY"; unset LLM_KEY
```

### 3. 设置 GitHub Actions 变量

```bash
gh variable set AWS_REGION --body "<区域>"
gh variable set AWS_DEPLOY_ROLE_ARN --body "<DeployRoleArn>"
gh variable set CFN_SERVICE_ROLE_ARN --body "<CfnServiceRoleArn>"
gh variable set CLUSTER_NAME --body "<复用的 ECS 集群名>"
gh variable set TASK_SG_ID --body "<复用的任务安全组 ID>"
gh variable set SUBNET_IDS --body "<子网ID1>,<子网ID2>"
```

### 4. 首次部署（调度默认关闭）

合并到 `main` 会触发 `deploy-fargate` 工作流：构建 ARM64 镜像推到 ECR，再创建栈 `ai-daily-app`。也可以手动触发：`gh workflow run deploy-fargate`。到 GitHub 的 Actions 页确认成功。

### 5. 手动验证（调度仍关闭）

```bash
export CLUSTER_NAME=<集群名> SG=<任务安全组> SUBNETS=<子网ID1>,<子网ID2>
aws ecs run-task --cluster "$CLUSTER_NAME" --launch-type FARGATE --task-definition ai-daily \
  --network-configuration "awsvpcConfiguration={subnets=[$SUBNETS],securityGroups=[$SG],assignPublicIp=ENABLED}" \
  --overrides '{"containerOverrides":[{"name":"app","command":["fetch"]}]}'
aws logs tail /ecs/ai-daily --follow
aws s3 ls s3://ai-daily-<账号ID>-<区域>/news-data/
```

确认日志里 fetch 正常结束、S3 出现 `fetch-*.json`；再把 `command` 换成 `["push"]` 跑一次，确认 Discord 收到推送。记录任务耗时：

```bash
aws ecs describe-tasks --cluster "$CLUSTER_NAME" --tasks <task-arn> \
  --query 'tasks[0].[startedAt,stoppedAt,stopCode,containers[0].exitCode]'
```

### 6. 打开调度

```bash
gh workflow run deploy-fargate -f schedules_enabled=true
```

之后每次合并都沿用栈里当前的开关值；要暂停：`gh workflow run deploy-fargate -f schedules_enabled=false`。

## 二、Lightsail 上线反馈服务

1. 生成 IAM 用户 `aidaily` 的访问密钥并**自己保管**（只会显示一次）：

   ```bash
   aws iam create-access-key --user-name aidaily
   ```

2. 在 Lightsail 上创建用户并放入凭证：

   ```bash
   sudo useradd --create-home --shell /bin/bash aidaily 2>/dev/null || true
   sudo -u aidaily -H sh -c 'mkdir -p ~/.aws && chmod 700 ~/.aws && umask 077 && cat > ~/.aws/credentials' <<'EOF'
   [default]
   aws_access_key_id = <AccessKeyId>
   aws_secret_access_key = <SecretAccessKey>
   EOF
   ```

3. 下载并运行 bootstrap（先 `--dry-run` 看一遍步骤）：

   ```bash
   curl -fsSL https://raw.githubusercontent.com/CurryXuXiaoGang/ai-daily/main/scripts/bootstrap-feedback.sh -o bootstrap-feedback.sh
   sudo bash bootstrap-feedback.sh --dry-run
   sudo bash bootstrap-feedback.sh
   ```

   脚本会通过 `curl | sh` 安装 `uv`。它只动 `dnews-*` 单元、`/opt/ai-daily` 和用户 `aidaily`。

4. 验证：

   ```bash
   systemctl status dnews-feedback.service dnews-feedback-sync.timer
   journalctl --namespace=dnews -u dnews-feedback.service -f
   ```

**机器被擦掉或换新机器**：重复第 2、3 步即可（bootstrap 幂等）。旧机器上的密钥作废：`aws iam delete-access-key --user-name aidaily --access-key-id <旧 ID>`。

## 三、日常运维

- **改调度**（`schedule`）：更新 `config.aws.json`，`aws secretsmanager put-secret-value --secret-id ai-daily/config --secret-string file://config.aws.json`，再 `gh workflow run deploy-fargate`（调度由部署时渲染，改了必须重新部署）。
- **改其他配置**：同上更新密钥；Fargate 下一次任务自动生效；Lightsail 上重新拉取并重启：

  ```bash
  sudo -u aidaily -H /home/aidaily/.local/bin/uv run --project /opt/ai-daily \
    python /opt/ai-daily/scripts/pull_config.py --config-secret ai-daily/config \
    --env-secret ai-daily/env --project-dir /opt/ai-daily
  sudo systemctl restart dnews-feedback.service
  ```

- **轮换 LLM 密钥**：`aws secretsmanager put-secret-value --secret-id ai-daily/llm-key --secret-string "<新 key>"`，下一次任务自动用上。
- **查看 Fargate 日志**：`aws logs tail /ecs/ai-daily --follow`。
- **Lightsail 同步**：`systemctl list-timers dnews-feedback-sync.timer`；`journalctl --namespace=dnews -u dnews-feedback-sync.service -n 50`。

## 四、排错

| 现象 | 排查 |
|---|---|
| 任务启动即失败，日志里是"拉取状态失败" | 任务角色对桶的权限、`STATE_BUCKET` 是否注入、S3 是否可达；入口脚本为避免重复推送会终止任务 |
| 早报晚报互换 | `config.json` 的 `schedule` 与已部署调度不一致：重新部署；确认 `timezone_hours` |
| 反馈服务回复"来源为空" | Lightsail 上 `news-data/fetch-*.json` 是否同步下来（看同步定时器日志） |
| 重启后漏了消息 | 检查 `s3://<桶>/feedback/cursor.json` 是否存在、`aidaily` 对 `feedback/*` 的权限 |
| 工作流在 `cloudformation deploy` 失败 | 先看栈事件：`aws cloudformation describe-stack-events --stack-name ai-daily-app --max-items 10` |
````

- [ ] **Step 4: 同步 `docs/tech-spec.md`**

4a. 在 `## systemd 部署形态` 章节之前插入新章节（读文件找到该标题的行再插入）:

```markdown
## 云端部署形态（Fargate + Lightsail）

设计见 `docs/superpowers/specs/2026-12-11-fargate-deployment-design.md`，上线与运维见 `deploy/fargate/README.md`。

| 部分 | 位置 | 说明 |
|---|---|---|
| fetch / push | ECS Fargate（复用已有集群与网络），EventBridge Scheduler 触发一次性任务 | 镜像由 `Dockerfile` 构建；`docker/entrypoint.sh` 写配置、拉状态、跑任务、回传状态，保留任务退出码 |
| 反馈服务 | Lightsail 实例 `curry`，systemd 常驻 `dnews-feedback.service`，运行用户 `aidaily` | 机器可被擦掉重建，`scripts/bootstrap-feedback.sh` 幂等 |
| 状态 | S3 桶 `ai-daily-<账号>-<区域>`：`news-data/`（8 天过期）、`feedback/cursor.json` | `src/state_sync.py`；只增不删，按内容 MD5 与 ETag 比较；每类文件单一写入方 |
| 配置与密钥 | Secrets Manager：`ai-daily/config`、`ai-daily/env`、`ai-daily/llm-key` | 镜像不含 `config.json` 与 `.env` |
| 调度 | `scripts/_gen_schedule.py` 从 `config.json` 的 `schedule` 渲染进 CloudFormation | 改了 `schedule` 必须重新部署；`timezone_hours` 省略时按 UTC |
| 部署 | 合并到 `main` 后 GitHub Actions（OIDC）构建 ARM64 镜像并部署 `ai-daily-app` 栈 | 管理员栈 `ai-daily-ci` 一次性部署；部署角色不含 IAM 管理权限 |

要点：

- `STATE_BUCKET` 未设置时，`state_sync` 的所有入口都是 no-op，本地与 systemd 部署行为不变。
- fetch / push 开始前拉取 `news-data/` 失败会终止任务（缺少历史数据会重复推送）；结束后回传失败使本次任务失败。
- 游标：`save_cursor` 写本地成功后由单线程池异步镜像到 `feedback/cursor.json`，失败只警告；服务启动前 `ExecStartPre` 在本地缺失时从 S3 恢复。
- Lightsail 的 `dnews-feedback-sync.timer` 每 10 分钟下载 S3 的 `fetch-*.json`（来源反查要读）并 `git pull`；仅当 `src/`、`prompts/`、依赖文件变化时标记重启，`preferences/` 变化不用重启。
- 已知限制：Scheduler 不检查上一次任务是否还在跑，fetch 超过调度间隔才会重叠。

```

4b. 在 `### 环境变量` 段落末尾追加:

```markdown

云端部署新增的环境变量：`STATE_BUCKET`（S3 状态桶名，未设置则纯本地）、`AWS_DEFAULT_REGION`（Lightsail 的 `.env` 里设置，boto3 用）、`APP_CONFIG_JSON`（仅 Fargate 入口脚本读取，内容写成 `config.json`）。
```

4c. 把 `## 数据边界与持久化` 里的这一行:

`- 没有数据库、没有外部缓存、没有跨机器同步；状态完全可由文件系统重建`

替换为:

`- 没有数据库、没有外部缓存；本地与 systemd 部署下状态完全由文件系统承载，云端部署时 `news-data/` 与反馈游标以 S3 为准（见「云端部署形态」）`

4d. 把"回复反馈 (feedback)"里的 `EC2 上的 worker 轮询 issue` 改为 `Lightsail 实例 `curry` 上的 worker 轮询 issue`。

- [ ] **Step 5: 同步其余文档**

- `docs/agent-playbook.md` 第 3 行：`EC2 上的 worker 与 agent` → `Lightsail 实例 `curry` 上的 worker 与 agent`。
- `README.md`：把 `EC2 上的 worker 和 agent` 改为 `Lightsail 实例 `curry` 上的 worker 和 agent`；并在 `## 系统服务管理` 之前新增:

```markdown
## 云端部署（Fargate + Lightsail）

fetch / push 可以部署成 AWS Fargate 上的定时一次性任务（状态放 S3），反馈服务常驻在 Lightsail 实例上。镜像由 `Dockerfile` 构建，合并到 `main` 后由 GitHub Actions 自动部署。新增环境变量 `STATE_BUCKET`（S3 状态桶名，未设置则纯本地运行）。完整的上线与运维步骤见 [`deploy/fargate/README.md`](deploy/fargate/README.md)，设计见 [`docs/superpowers/specs/2026-12-11-fargate-deployment-design.md`](docs/superpowers/specs/2026-12-11-fargate-deployment-design.md)。
```

- `docs/plan.md`：
  1. 先 `grep -n "EC2" docs/plan.md`，把所有 `EC2 worker/agent`、`EC2 worker`、`agent 凭据只在 EC2` 改为 `Lightsail worker/agent`、`Lightsail worker`、`agent 凭据只在 Lightsail`；
  2. 把 2026-12-11 进度里"待办(不在本次范围)"那一行中的 `Docker 化与 Fargate 调度、GitHub Actions 部署到 ECS、` 删掉（这些已在本次实现）；
  3. 在决策表最后一行（`歧义处理`）之后追加 4 行:

```markdown
| 云端部署形态 | fetch/push 以一次性任务跑在复用的 Fargate 集群上(EventBridge Scheduler),反馈服务常驻在 Lightsail 实例 `curry`;状态放 S3,配置与密钥放 Secrets Manager | Fargate 本地盘是临时的,状态必须进 S3;Lightsail 机器可能被擦掉重建,所以机器上只放可重建的东西(代码、bootstrap 渲染的配置),游标镜像到 S3 |
| 调度来源 | 部署时由 `scripts/_gen_schedule.py` 从 `config.json` 的 `schedule` 生成 Scheduler 资源 | push 靠 `push_cron` 判早晚报,调度与它错位会让早晚报互换;沿用 `_gen_units.py` 的"配置唯一来源"做法 |
| 部署权限边界 | 管理员栈 `ai-daily-ci` 一次性创建 ECR、OIDC 部署角色、CloudFormation 服务角色;CI 只能构建、部署、传递服务角色;集群与网络 ID 放 GitHub Actions 变量而非 `ImportValue` | 部署角色本身不含 IAM 管理权限;不给 mysecretary 的栈增加依赖,也不把环境 ID 写进仓库 |
| Lightsail 上的长期密钥 | IAM 用户 `aidaily` 的访问密钥放在机器上,权限收窄到调用该 Lambda、读写 S3 前缀、读三个密钥 | Lightsail 不能绑实例角色;密钥由用户自己生成保管,机器出问题时在 IAM 作废 |
```

  4. 在 `**2026-12-11**` 进度的最前面追加一条:

```markdown
- 🚧 云端部署(Fargate + Lightsail)代码与文档已实现,待上线与验收
  - fetch/push:Dockerfile + 入口脚本(拉状态、跑任务、回传状态)、`src/state_sync.py`(S3 同步,`STATE_BUCKET` 未设置时为 no-op)、`scripts/_gen_schedule.py`(调度从 `config.json` 渲染)、`deploy/fargate/template.yaml`(应用栈)与 `ci.yaml`(管理员栈)、`deploy-fargate.yml`(合并后部署)
  - 反馈服务:游标镜像到 S3、`dnews-feedback-sync.timer`(每 10 分钟同步 fetch 文件与 `git pull`)、`scripts/bootstrap-feedback.sh`(幂等,机器可擦掉重建)
  - 设计见 [`docs/superpowers/specs/2026-12-11-fargate-deployment-design.md`](superpowers/specs/2026-12-11-fargate-deployment-design.md),计划见 [`docs/superpowers/plans/2026-12-11-fargate-deployment.md`](superpowers/plans/2026-12-11-fargate-deployment.md),运维手册见 [`deploy/fargate/README.md`](../deploy/fargate/README.md)
```

- [ ] **Step 6: 运行确认通过**

Run: `.venv/bin/python3 -m pytest tests/pytest/test_deploy_docs.py -q 2>&1 | tail -3`
Expected: 全部通过。再跑全量：`.venv/bin/python3 -m pytest tests/pytest -q 2>&1 | tail -4`，Expected: 只有基线里那 2 个既有失败。

- [ ] **Step 7: Commit**

```bash
git add deploy/fargate/README.md tests/pytest/test_deploy_docs.py docs/tech-spec.md docs/plan.md docs/agent-playbook.md README.md
git commit -m "docs(deploy): Fargate + Lightsail 运维手册，同步技术文档与决策记录"
```

---

### Task 11: 上线与端到端验收（逐步向用户确认）

**Files:**
- Modify: `docs/plan.md`（把"待上线"改成实际结果）
- Modify: `docs/superpowers/specs/2026-12-11-fargate-deployment-design.md`（回填第 8 节实测数据，状态改为"已实施"）

**Interfaces:**
- Consumes: Task 1–10 的全部产出；`deploy/fargate/README.md` 的命令。
- Produces: 线上可用的 `ai-daily-ci` / `ai-daily-app` 栈、三个密钥、六个 GitHub 变量、运行中的调度与 Lightsail 反馈服务；实测的任务耗时。

**执行规则：本任务每一步都会修改共享的 AWS / GitHub 设置。每一步执行前都要向用户说明要做什么并等用户确认；密钥与 token 的值不得打印到对话或写进任何入库文件。Lightsail 上的操作由用户自己执行（助手没有 SSH 权限），助手只负责给出命令并核对结果。**

- [ ] **Step 1: 全量测试，推送分支，开 PR**

Run: `.venv/bin/python3 -m pytest tests/pytest -q 2>&1 | tail -4`
Expected: 只有基线里那 2 个既有失败。

推送要用 `gh` 当前账号的凭据（钥匙串里的账号对本仓库没有写权限）:

```bash
git -c credential.helper= -c "credential.helper=!gh auth git-credential" push -u origin feat/fargate-deployment
gh pr create --base main --head feat/fargate-deployment --title "feat(deploy): Fargate 定时任务 + Lightsail 反馈服务 + 合并后自动部署" --body-file /tmp/pr-body.md
```

PR 正文按 `pr` skill 的模板写（Summary 用文件树 / 调用图，Evidence 贴测试结果与 `docker-build` 结果，Merge Danger 写明"合并会触发 `deploy-fargate`，所以必须先完成 Step 3 到 Step 5"）。

- [ ] **Step 2: 确认 PR 上的检查**

Run: `gh pr checks <PR 号>`
Expected: `validate-preferences` 与 `docker-build` 均为 pass。`docker-build` 失败说明镜像构建或冒烟有问题，先修复再继续——本机没有 docker，这是第一次真正构建镜像。

- [ ] **Step 3: 部署管理员栈（确认后执行）**

```bash
aws cloudformation deploy --stack-name ai-daily-ci \
  --template-file deploy/fargate/ci.yaml --capabilities CAPABILITY_NAMED_IAM
aws cloudformation describe-stacks --stack-name ai-daily-ci --query 'Stacks[0].Outputs' --output table
```
Expected: 栈创建成功，输出 `RepositoryUri`、`DeployRoleArn`、`CfnServiceRoleArn`。如果报 OIDC 提供方不存在，说明账号里没有 `token.actions.githubusercontent.com`，停下来问用户。

- [ ] **Step 4: 准备并创建三个密钥（确认后执行）**

生成 `config.aws.json`（基于样例里的 deepseek 配置，避免带上本机的网关信息），只打印要给用户核对的摘要，不打印整份内容:

```bash
.venv/bin/python3 - <<'PY'
import json
local = json.load(open("config.json"))
example = json.load(open("config.json.example"))
aws = dict(local)
llm = dict(example["llm"])
llm["secretId"] = "ai-daily/llm-key"
llm["awsRegion"] = "ap-southeast-1"
aws["llm"] = llm
aws["push"] = {**local["push"], "log": {"enabled": False}}
json.dump(aws, open("config.aws.json", "w"), ensure_ascii=False, indent=2)
print("llm:", json.dumps(llm, ensure_ascii=False))
print("push 平台启用情况:", {k: v.get("enabled") for k, v in aws["push"].items()})
print("feedback.enabled:", aws.get("feedback", {}).get("enabled"), "| schedule:", json.dumps(aws["schedule"]))
PY
```

让用户核对摘要后，从本机 `.env` 取两个值生成 `env.aws.json`（不打印值）:

```bash
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
ACCOUNT="$ACCOUNT" .venv/bin/python3 - <<'PY'
import json, os
from dotenv import dotenv_values
env = dotenv_values(".env")
out = {k: env[k] for k in ("DISCORD_WEBHOOK_URL", "DISCORD_BOT_TOKEN")}
out["STATE_BUCKET"] = f"ai-daily-{os.environ['ACCOUNT']}-ap-southeast-1"
out["AWS_DEFAULT_REGION"] = "ap-southeast-1"
json.dump(out, open("env.aws.json", "w"))
print("env.aws.json 键:", sorted(out))
PY
aws secretsmanager create-secret --name ai-daily/config --secret-string file://config.aws.json
aws secretsmanager create-secret --name ai-daily/env --secret-string file://env.aws.json
```

LLM 密钥由用户在终端里自己输入（`! read -rs LLM_KEY && aws secretsmanager create-secret --name ai-daily/llm-key --secret-string "$LLM_KEY"; unset LLM_KEY`）。**本机原先用的是 Claude 网关，部署用的 DeepSeek 密钥需要用户自己提供；如果用户没有，停下来问。** 创建完后删除 `config.aws.json` 与 `env.aws.json`。

- [ ] **Step 5: 设置 GitHub Actions 变量（确认后执行）**

```bash
OUT=$(aws cloudformation describe-stacks --stack-name ai-daily-ci --query 'Stacks[0].Outputs' --output json)
gh variable set AWS_REGION --body ap-southeast-1
gh variable set AWS_DEPLOY_ROLE_ARN --body "$(echo "$OUT" | .venv/bin/python3 -c 'import json,sys; print(next(o["OutputValue"] for o in json.load(sys.stdin) if o["OutputKey"]=="DeployRoleArn"))')"
gh variable set CFN_SERVICE_ROLE_ARN --body "$(echo "$OUT" | .venv/bin/python3 -c 'import json,sys; print(next(o["OutputValue"] for o in json.load(sys.stdin) if o["OutputKey"]=="CfnServiceRoleArn"))')"
gh variable set CLUSTER_NAME --body mysecretary
gh variable set TASK_SG_ID --body "$(aws cloudformation list-exports --query "Exports[?Name=='mysecretary-base-TaskSecurityGroupId'].Value" --output text)"
gh variable set SUBNET_IDS --body "$(aws ecs describe-services --cluster mysecretary --services mysecretary-backend --query 'services[0].networkConfiguration.awsvpcConfiguration.subnets' --output text | tr '\t' ',')"
gh variable list
```
Expected: 六个变量都已设置（`gh variable list` 里能看到名字）。

- [ ] **Step 6: 合并 PR，观察首次部署（确认后执行）**

```bash
gh pr merge <PR 号> --merge
gh run watch "$(gh run list --workflow deploy-fargate --limit 1 --json databaseId --jq '.[0].databaseId')"
aws cloudformation describe-stacks --stack-name ai-daily-app --query 'Stacks[0].[StackStatus,Parameters[?ParameterKey==`SchedulesEnabled`].ParameterValue|[0]]' --output text
```
Expected: 工作流成功；栈状态 `CREATE_COMPLETE`，`SchedulesEnabled` 为 `false`。失败时先看 `aws cloudformation describe-stack-events --stack-name ai-daily-app --max-items 10`。

- [ ] **Step 7: 手动跑 fetch 与 push（调度仍关闭，确认后执行）**

按 `deploy/fargate/README.md` 第一部分第 5 节的 `run-task` 命令分别跑 `fetch` 与 `push`。

Expected: `aws logs tail /ecs/ai-daily` 里任务正常结束；`aws s3 ls s3://ai-daily-<账号ID>-ap-southeast-1/news-data/` 出现 `fetch-*.json`；push 之后 Discord 频道收到推送，早/晚报判断与当前时间一致。用 `describe-tasks` 记下两次任务的 `startedAt` / `stoppedAt`。

- [ ] **Step 8: 打开调度并观察下一次触发（确认后执行）**

```bash
gh workflow run deploy-fargate -f schedules_enabled=true
```
等下一个整点后：`aws logs tail /ecs/ai-daily --since 90m`，确认有定时触发的 fetch 任务；到 08:00 或 17:00（UTC+8）后确认 push 自动触发且早晚报正确。

- [ ] **Step 9: Lightsail 上线与反馈服务验收（用户在机器上执行，助手核对）**

1. 助手确认后生成 `aidaily` 的访问密钥（只显示一次，由用户保管，不写进对话记录之外的任何文件）：`aws iam create-access-key --user-name aidaily`。
2. 用户按 `deploy/fargate/README.md` 第二部分执行（放凭证、`--dry-run`、正式运行 bootstrap）。
3. 验收（每条都在 Discord 频道里实测）：
   - 发一条请求（如"我对具身智能感兴趣"）→ 约 13 秒内收到 `✅ 已创建 issue`；`aws s3 ls s3://<桶>/feedback/` 里有 `cursor.json`。
   - `sudo systemctl stop dnews-feedback.service` → 在频道发一条请求 → `sudo systemctl start dnews-feedback.service` → 确认补扫处理了这条消息。
   - `sudo rm /opt/ai-daily/news-data/feedback-cursor.json` → 重启服务 → 日志里出现"游标已从 S3 恢复"。
   - 重新运行一遍 bootstrap，确认幂等、服务保持运行。
   - 回复一条 RSS 推送"这个源别推了"→ issue 里的"回复所涉订阅源"非空（说明 fetch 文件同步生效）。
4. 关闭验收过程中产生的测试 issue：`gh issue close <号> --repo CurryXuXiaoGang/curry-issue --reason "not planned"`。

- [ ] **Step 10: 回填文档并提交**

把 Step 7 记录的实测耗时写进 `docs/superpowers/specs/2026-12-11-fargate-deployment-design.md` 第 8 节（替换"运行时长是假设，待实测"）并重算月费；把 spec 状态改为"已实施"；把 `docs/plan.md` 里 2026-12-11 的 `🚧 云端部署…待上线与验收` 改为 `✅`，并写上已验收的项目与未验证的项目（内存占用在没有 Container Insights 时测不到，如实记录）。

```bash
git switch main && git pull
git switch -c docs/fargate-deployment-rollout
git add docs/plan.md docs/superpowers/specs/2026-12-11-fargate-deployment-design.md
git commit -m "docs(deploy): 回填 Fargate 部署的实测耗时与验收结果"
```

`main` 受保护，需要再开一个 PR 合并（`docs/**` 改动不会触发部署工作流）。

**回滚**：暂停调度 `gh workflow run deploy-fargate -f schedules_enabled=false`；彻底下线 `aws cloudformation delete-stack --stack-name ai-daily-app`（状态桶带 `Retain`，不会被删）；Lightsail 上 `sudo systemctl disable --now dnews-feedback.service dnews-feedback-sync.timer`，并在 IAM 里作废 `aidaily` 的访问密钥。
