# Fargate 部署设计（fetch / push 上 Fargate，反馈服务上 Lightsail）

日期：2026-12-11　状态：已上线并验证（2026-12-12：Fargate fetch/push 与 Lightsail 反馈服务均完成验收）

## 1. 目标与范围

把 ai-daily 从"只在本机跑"变成部署在 AWS 上：

- **做**：fetch / push 以定时一次性任务跑在已有的 Fargate 集群上；反馈服务（`dnews-feedback`）常驻在 Lightsail 实例 `curry` 上；状态放 S3；配置与密钥放 Secrets Manager；合并到 `main` 后自动构建并部署；Lightsail 机器可被擦掉重建。
- **不做**：Lightsail 上的 worker / agent（监控 `curry-issue`、调用 deepseek harness 改代码开 PR，单独设计）；"日志出错自动提 issue"（本次只预留独立日志组）；数据库访问；Lambda 的部署脚本。

## 2. 决策

| 决策 | 方案 | 原因 |
|---|---|---|
| fetch / push 的运行方式 | EventBridge Scheduler 触发一次性 Fargate 任务 | 只按运行时间计费；进程崩溃不影响下一次 |
| 状态存放 | S3，任务启动时下载、结束时上传，不加 `--delete`，桶上设 8 天过期 | 不引入 EFS；fetch 只写 `fetch-*`/`notify-*`、push 只写 `push-*`，单写者，整点重叠也不会互相覆盖 |
| 反馈服务位置 | Lightsail `curry`，systemd 常驻 Gateway | 约 13 秒回执；不额外付常驻费用。代价：长期 AWS 密钥放在机器上，机器须可重建 |
| 游标持久化 | 游标写本地后镜像到 S3，启动时本地缺失则从 S3 恢复 | 机器可能被擦掉，丢游标会被当成"首次启动"而跳过补扫、漏消息 |
| 配置与密钥 | `config.json`（不含凭据）放私有 S3 对象 `config/config.json`，Discord 凭据作为键加进已有的 `common_secret`；不新建任何 Secrets Manager 密钥；镜像不含它们 | 用户不想新建密钥；CI 只需读一个 S3 对象而不必读整个共用密钥；桶由管理员栈长期保有 |
| 调度来源 | 部署时由 `scripts/_gen_schedule.py` 从 `config.json` 的 `schedule` 生成 | push 靠 `push_cron` 判早晚报，调度与它不一致会让早晚报互换（同 `_gen_units.py` 的教训），`config.json` 保持唯一来源 |
| 复用 / 新建 | 复用：集群、子网、任务安全组、`common_secret`。新建：日志组、ECR 仓库、任务角色、执行角色、调度（S3 桶由管理员栈 `ai-daily-ci` 创建，应用栈引用桶名参数）| 日志组单独是为了以后接"日志出错提 issue"；角色单独是避免与 mysecretary 的栈耦合；桶挪到管理员栈以便首次部署前就能放配置 |
| 不挂负载均衡 | ai-daily 没有入站流量 | 只往外连 Discord、LLM、S3、Lambda |
| 部署触发 | 合并到 `main` 后 GitHub Actions 构建镜像并部署 | 让"合并并部署后才生效"自动成立 |
| Lightsail 更新方式 | 机器上的定时器 `git pull`，不做合并通知 | 通知需入站端口、SSH 或 SQS，收益只是少等 10 分钟；worker 将来每次干活前自己 `git pull` |

## 3. 架构

```
GitHub main ─合并─▶ GitHub Actions ─ARM64 镜像─▶ ECR(ai-daily)
                         └─ cloudformation deploy ─▶ 栈 ai-daily-app

EventBridge Scheduler ─rate(fetch_interval)─▶ Fargate 任务 fetch ─┐
                      ─push_cron─────────────▶ Fargate 任务 push  ─┼─▶ S3
                                                                   └─▶ Discord 推送
Lightsail `curry`（用户 aidaily，systemd）
  dnews-feedback：Discord Gateway ⇄ Lambda ─▶ curry-issue 的 issue
  dnews-feedback-sync.timer：每 10 分钟下载 S3 的 fetch 文件 + git pull
  游标 ⇄ S3 feedback/cursor.json

S3 桶 `ai-daily-<account-id>-<region>`（由管理员栈 `ai-daily-ci` 创建）：`config/config.json`、`news-data/`（8 天过期）、`feedback/cursor.json`
Secrets Manager：`common_secret`（已有，含 `deepseekapikey`、`aidaily_discord_webhook_url`、`aidaily_discord_bot_token`）
```

## 4. Fargate 侧

**镜像**：`python:3.12-slim`，ARM64（与现有服务一致）。包含 `src/`、`prompts/`、`resources/`、`preferences/`；不含 `config.json`、`.env`。`preferences/` 的 PR 合并后镜像被重建，下一次 fetch / push 即生效。

**入口脚本 `docker/entrypoint.sh`**：

1. `python -m src.state_sync fetch-config`：从 S3 下载 `config/config.json` 写成 `/app/config.json`（权限 600，原子写）。失败则终止任务。
2. `python -m src.state_sync pull`：把 S3 的 `news-data/` 下载到本地。失败则终止任务。
3. 执行任务命令（`fetch` 或 `push`）。
4. `python -m src.state_sync push`：只上传变化的文件，不删除；无论任务成败都执行，并保留任务的退出码。

**配置注入**：任务定义的 `secrets` 只注入 `DISCORD_WEBHOOK_URL`（取 `CommonSecretArn` 的键 `aidaily_discord_webhook_url`）；`DISCORD_BOT_TOKEN` 只有 Lightsail 需要，Fargate 不注入，不出现在任务定义里。`STATE_BUCKET` 不是密钥，由任务定义的 `environment` 直接设为参数 `StateBucketName`；任务定义同时设置 `AWS_DEFAULT_REGION`（栈所在区域）。LLM 密钥沿用 `llm.secretId`，本部署指向已有的 JSON 密钥 `common_secret`，应用通过 `llm.secretKey`（`deepseekapikey`）取指定键，任务角色读取，不改代码。

**调度**（EventBridge Scheduler）：

- fetch：`rate(<fetch_interval_minutes> minutes)`。
- push：`cron(<m> <h> * * ? *)`，每个 `push_cron` 条目一条；时区由 `timezone_hours` 渲染（沿用 `_gen_units.py` 的 `Etc/GMT-N` / `UTC` 规则）。只支持 minute / hour 字段，与 systemd 版一致。
- 修改 `schedule` 后必须重新部署才生效。
- 已知限制：Scheduler 不检查上一次任务是否还在跑；fetch 通常只需几分钟，超过 60 分钟才会重叠，本次不加防护。

**资源规格**：0.5 vCPU / 1 GB，ARM64（按 mysecretary 现有规格；实测运行时长见第 8 节，内存占用未测）。公有 IP 开启（现有子网无 NAT）。

**角色（新建）**：

- 执行角色：`AmazonECSTaskExecutionRolePolicy` + 读取 `CommonSecretArn`（即 `common_secret`，含 Webhook URL）。
- 任务角色：S3 `news-data/*` 读写、S3 `config/config.json` 只读、S3 ListBucket（带 `news-data/*` 前缀条件）、读取 `CommonSecretArn`（LLM key）。
- Scheduler 角色：`ecs:RunTask` + `iam:PassRole`（仅限上面两个角色）。

**网络**：集群名、任务安全组 ID、两个子网 ID 都作为栈参数传入，值存在仓库的 GitHub Actions 变量里（不用 `ImportValue`，避免给 mysecretary 的栈增加依赖，也不把环境 ID 写进仓库）。

**日志**：新建日志组 `/ecs/ai-daily`，保留期 30 天。

## 5. Lightsail 侧

**机器上只放可重建的东西**：代码与 `preferences/`（`git clone` 到 `/opt/ai-daily`）、由 bootstrap 渲染的 `config.json` 与 `.env`。其余状态都在 S3。

**运行用户**：`aidaily`（独立用户）。systemd 单元名与 journald 命名空间沿用现有的 `dnews`。

**服务**：`dnews-feedback.service`（常驻，`Restart=always`，`Nice=10`）。只往外连 Discord、LLM、S3、Lambda，不监听端口，不需要改 Lightsail 防火墙。

**游标镜像**：`src/feedback/cursor.py` 的 `save_cursor` 写完本地后调用 `src/state_sync.py` 上传到 `s3://<桶>/feedback/cursor.json`；上传失败只打警告，不阻塞消息处理。启动前（`ExecStartPre`）若本地游标缺失则从 S3 下载。仅当环境变量 `STATE_BUCKET` 存在时启用，不设则保持现有的纯本地行为。

**同步定时器** `dnews-feedback-sync.timer`（每 10 分钟）：

1. 下载 S3 `news-data/` 中最近的 `fetch-*.json`（来源反查要读）。
2. `git pull --ff-only`。
3. 仅当 `src/`、`prompts/`、`pyproject.toml`、`requirements.txt`、`uv.lock` 变化时重启服务；`preferences/` 变化不用重启（`handler.py:93` 每条消息重新读取）。

**bootstrap 脚本 `scripts/bootstrap-feedback.sh`**（幂等，重跑即重建）：

- 前提：用户手动把 IAM 用户 `aidaily` 的访问密钥放到 `/home/aidaily/.aws/credentials`。
- 步骤：安装 git、`uv`；创建用户与目录；克隆仓库；`uv sync`；从 S3 下载 `config/config.json`、从 `common_secret` 取 `aidaily_discord_bot_token`，写成 600 权限的 `config.json`、`.env`；安装服务与同步定时器；启动。
- 环境变量 `COMMON_SECRET`（默认 `common_secret`）控制密钥名；不再有 `CONFIG_SECRET` / `ENV_SECRET`。
- 只动 `dnews-*` 单元、`/opt/ai-daily`、用户 `aidaily`；不触碰同机的 VPN 与 deepseek harness。

**IAM 用户 `aidaily`**（由栈创建，不创建访问密钥，由用户用 CLI 生成并自行保管）：

- `lambda:InvokeFunction`：仅 `ai-daily-create-github-issue`。
- S3：`feedback/*` 读写；`news-data/*` 只读；`config/config.json` 只读；对桶 `ListBucket`（无条件）。
- Secrets Manager：读取 `CommonSecretArn`（单一资源；IAM 只能授权到整个密钥，`aidaily` 用户可读其所有键，含 LLM key 和两个 Discord 键）。

**出错时**：

- 游标上传失败：打警告，下一条消息再试。
- 机器被擦掉后 S3 游标可能落后一两条：补扫会重新处理，Lambda 的 `dedupe_key` 保证不重复建 issue，最多频道里多一条回执。
- 首次部署时 S3 没有游标：按"首次启动"处理，跳过补扫。

## 6. S3 布局

桶名 `ai-daily-<account-id>-<region>`（由管理员栈 `ai-daily-ci` 创建，`DeletionPolicy: Retain`）：

```
config/       config.json                              不过期（部署前由用户上传，包含调度、订阅源等，不含凭据）
news-data/    fetch-*.json、push-*.md、notify-*.md    生命周期 8 天过期
feedback/     cursor.json                              不过期
```

## 7. CI/CD

**`deploy-fargate.yml`**（合并到 `main` 触发；`docs/**`、`tests/**` 不触发）：

1. 通过已有的 GitHub OIDC 提供方扮演新建的 `ai-daily-github-deploy` 角色（信任范围：本仓库的 `main`；该账号启用了 immutable subject，所以信任条件里的 `sub` 用带 owner / 仓库数字 ID 的格式 `repo:<owner>@<owner_id>/<repo>@<repo_id>:ref:refs/heads/main`，由管理员栈参数 `GitHubSubjectPrefix` 提供）。
2. 在 `ubuntu-24.04-arm` runner 上构建镜像，以 git sha 为标签推送到 ECR `ai-daily`。
3. 从 S3 读取 `s3://<bucket>/config/config.json`（`aws s3 cp`），用 `_gen_schedule.py` 生成调度参数，读取 `llm.secretId` 写入环境变量 `LLM_SECRET_ID`；写 `STATE_BUCKET_NAME` 到环境变量。对这两个值做格式校验（`^[A-Za-z0-9/_+=.@-]+$`），防止换行注入。
4. `aws cloudformation deploy`（传入镜像标签、`StateBucketName`、`CommonSecretArn`）。

部署角色权限仅限：推送 `ai-daily` 仓库、部署 `ai-daily-app` 栈、`s3:GetObject` 读取状态桶的 `config/config.json` 一个对象、`secretsmanager:DescribeSecret`（查 `common_secret` 的 ARN，不读值）、`PassRole` 给 CloudFormation 服务角色 `ai-daily-cfn-service`。栈内资源（角色、IAM 用户、调度等）由该服务角色创建，部署角色本身不含 IAM 管理权限，不能读任何密钥的值。

**一次性栈 `ai-daily-ci`**（管理员手动部署）：S3 状态桶（`DeletionPolicy: Retain`）、ECR 仓库 `ai-daily`、部署角色 `ai-daily-github-deploy`、CloudFormation 服务角色 `ai-daily-cfn-service`。ECR 仓库和状态桶都放在这里，这样首次构建时两者已存在，CI 才能读到 `config/config.json`。

**GitHub Actions 变量**（一次性设置）：`AWS_REGION`、`AWS_DEPLOY_ROLE_ARN`、`CFN_SERVICE_ROLE_ARN`、`CLUSTER_NAME`、`TASK_SG_ID`、`SUBNET_IDS`。

**`docker-build.yml`**（PR 上，仅在 Dockerfile、依赖或 `src/` 变化时触发）：只构建、不推送。

**首次部署顺序**：① 管理员部署 `ai-daily-ci`（创建桶、ECR、两个角色）；② 在 `common_secret` 里加两个 Discord 键（控制台手动加，不整体覆盖）；③ 准备 `config.aws.json` 并上传到 `s3://<StateBucketName>/config/config.json`；④ 设置 GitHub 变量；⑤ 合并后 CI 构建镜像并创建 `ai-daily-app`（调度关闭）；⑥ 手动 `run-task` 验证；⑦ 用 `workflow_dispatch` 传 `schedules_enabled=true` 打开调度。之后每次合并沿用栈里当前的开关值。

## 8. 费用估算（新加坡，ARM，价格取自 AWS Pricing API）

- Fargate 单价：每 vCPU 小时 $0.04045，每 GB 小时 $0.00442；公有 IPv4 每小时 $0.005（任务运行期间才计）。
- 实测（2026-12-12，0.5 vCPU / 1 GB）：一次 fetch 任务约 4 分钟、push 约 2 分钟（含启动与状态同步；fetch 的大头是抓取 372 个订阅源，其中约 10 个慢或失败）。按含镜像拉取的保守值 4.5 分钟和 2.5 分钟、每月 fetch 720 次、push 60 次估算：fetch 约 $1.3、push 约 $0.06，公有 IPv4 约 $0.3。内存占用没有测量手段（未开 Container Insights），只知道 1 GB 下两个任务都正常结束；要调小规格得先开监控。
- Secrets Manager：不新建密钥，`common_secret` 已有，不新增费用。每个密钥每月约 $0.4，本次 $0。
- Lightsail：沿用现有实例，无新增。
- 合计约每月 $1.7（Fargate 与 IPv4；S3 与日志可忽略）。

## 9. 测试与验收

**pytest（新增）**：

- `state_sync`：下载、只上传变化文件、不删除（用桩 client，无真实 AWS）；`fetch_config`：成功写 600 权限文件、不存在时报错不留文件、非 JSON 对象报错、未设桶时不碰 S3。
- 游标镜像：上传失败不阻塞；本地缺失时从 S3 恢复；未设 `STATE_BUCKET` 时保持纯本地。
- `_gen_schedule.py`：rate、cron、时区渲染（参考 `test_gen_units.py`）。
- `pull_config`：从 S3 拉 config、从密钥取 bot token、写两个文件；缺 token 时不写任何文件；config 非 JSON 对象时不写任何文件。
- `fargate/template.yaml`：参数集合（无 ConfigSecretArn/EnvSecretArn/LlmSecretArn）、容器只注入 DISCORD_WEBHOOK_URL、任务角色可读 config/config.json。
- `fargate/ci.yaml`：资源含 StateBucket、部署角色只读 S3 config 对象（不读密钥值）、服务角色无 S3 动作。

**端到端手工验收**：

1. 确认 `s3://<StateBucketName>/config/config.json` 存在，手动 `run-task` 跑 fetch，确认 S3 出现 `news-data/fetch-*.json`。
2. 跑 push，确认 Discord 收到推送，且早 / 晚报判断正确。
3. 打开调度，确认下一次整点自动触发。
4. Lightsail：停掉反馈服务，发一条消息，再启动，确认补扫处理了它。
5. 删除本地游标后重启，确认从 S3 恢复。
6. 在干净的目录里重跑 bootstrap，确认幂等。
7. 记录 fetch / push 的实际运行时长和内存，回填第 8 节。

## 10. 文档与配置同步

- `docs/tech-spec.md`：新增 Fargate 与 Lightsail 部署形态；把"EC2 上的 worker"改称 Lightsail 实例 `curry`。
- `docs/plan.md`：记录以上决策与进度。
- `README.md`：部署说明。
- 新增环境变量 `STATE_BUCKET`（及 `AWS_DEFAULT_REGION`），写入 `README.md` 与 `docs/tech-spec.md`。

## 11. 已知限制与后续

- worker / agent 不在本次范围；它将来每次干活前自己 `git pull`，与这里的定时器互不依赖。
- 日志组已独立，"日志出错自动提 issue"留待以后，可参考 mysecretary 的订阅过滤器 + Lambda 做法。
- Lightsail 上有长期 AWS 密钥，权限已收窄到上述范围；若机器出问题，应立即在 IAM 里作废该密钥。
- 任务规格与运行时长未实测，验收后可能调整。
