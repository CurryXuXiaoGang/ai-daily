# Fargate + Lightsail 部署手册

设计见 [`docs/superpowers/specs/2026-12-11-fargate-deployment-design.md`](../../docs/superpowers/specs/2026-12-11-fargate-deployment-design.md)。

| 部分 | 位置 |
|---|---|
| fetch / push | ECS Fargate（复用集群与网络），EventBridge Scheduler 定时触发一次性任务 |
| 反馈服务 | Lightsail 实例 `curry`，systemd 常驻，运行用户 `aidaily` |
| 状态 | S3 桶 `ai-daily-<账号ID>-<区域>`：`news-data/`（8 天过期）、`feedback/cursor.json`、`config/config.json` |
| 配置与密钥 | config.json 放私有 S3（`config/config.json`）；凭据放已有的 `common_secret`（键 `deepseekapikey`、`aidaily_discord_webhook_url`、`aidaily_discord_bot_token`） |

> 下面的命令会修改共享的 AWS / GitHub 设置，逐条执行并核对输出。`<...>` 是需要你替换的值，不要把真实值提交进仓库。

## 一、一次性准备（管理员）

### 1. 部署管理员栈 `ai-daily-ci`

创建 S3 状态桶、ECR 仓库 `ai-daily`、GitHub 部署角色 `ai-daily-github-deploy`、CloudFormation 服务角色 `ai-daily-cfn-service`。前提：账号里已有 GitHub 的 OIDC 提供方 `token.actions.githubusercontent.com`。

部署角色只信任 `main` 分支，信任条件里的 `sub` 前缀由参数 `GitHubSubjectPrefix` 给出。**该 GitHub 账号启用了 immutable subject，令牌里的 `sub` 带 owner 和仓库的数字 ID**（形如 `repo:<owner>@<owner_id>/<repo>@<repo_id>:ref:refs/heads/main`），只写名字的旧格式会被 AWS 拒绝（报 `Not authorized to perform sts:AssumeRoleWithWebIdentity`）。参数默认值已按本仓库填好；换仓库或账号时，用 `gh api repos/<owner>/<repo>/actions/oidc/customization/sub` 查看 `sub_claim_prefix`，再用 `--parameter-overrides GitHubSubjectPrefix=<值>` 覆盖。

本部署把 LLM key 存放在已有的 JSON 密钥 `common_secret` 中（键 `deepseekapikey`）。如需使用其他密钥，用 `--parameter-overrides CommonSecretName=<名字>` 覆盖默认值 `common_secret`。

```bash
aws cloudformation deploy \
  --stack-name ai-daily-ci \
  --template-file deploy/fargate/ci.yaml \
  --capabilities CAPABILITY_NAMED_IAM
aws cloudformation describe-stacks --stack-name ai-daily-ci \
  --query 'Stacks[0].Outputs' --output table
```

记下输出里的 `DeployRoleArn`、`CfnServiceRoleArn` 以及 **`StateBucketName`**（桶名格式 `ai-daily-<账号ID>-<区域>`）。

### 2. 在 `common_secret` 里加两个 Discord 键

LLM key 存放在已有的 JSON 密钥 `common_secret` 里（键 `deepseekapikey`），不需要另建密钥。

在 AWS 控制台找到 `common_secret`，点击"编辑"，在已有键的基础上**添加**（不要整体覆盖）两个键：

- `aidaily_discord_webhook_url`：Discord 推送 Webhook URL
- `aidaily_discord_bot_token`：Discord 机器人 token

> **安全说明**：IAM 只能授权到整个密钥，无法限制到某个键。因此 Fargate 任务角色和 Lightsail 的 `aidaily` 用户都能读到 `common_secret` 里的所有键（不只是 `deepseekapikey`）。如需收紧权限，改用专用密钥并去掉 `secretKey`（此时 `SecretString` 应为纯文本 key）。

### 3. 准备并上传 `config.json` 到 S3

从本机 `config.json` 复制成 `config.aws.json`（已被 `.gitignore`），修改以下字段：

- `llm.provider`：改为 `deepseek`
- `llm.secretId`：设为 `common_secret`（`StateBucketName` 计算时读此字段）
- `llm.secretKey`：设为 `deepseekapikey`
- `llm.awsRegion`：设为 `<区域>`
- 删掉 `llm.sso`、`llm.apiKeyCommand` 以及任何网关地址
- `push.discord.enabled`：设为 `true`
- `push.log.enabled`：设为 `false`
- 保留 `schedule` 与 `feedback`（含 `channel_id`、`allowed_user_id`、`intake`）

然后上传到状态桶：

```bash
aws s3 cp config.aws.json s3://<StateBucketName>/config/config.json
```

### 4. 设置 GitHub Actions 变量

```bash
gh variable set AWS_REGION --body "<区域>"
gh variable set AWS_DEPLOY_ROLE_ARN --body "<DeployRoleArn>"
gh variable set CFN_SERVICE_ROLE_ARN --body "<CfnServiceRoleArn>"
gh variable set CLUSTER_NAME --body "<复用的 ECS 集群名>"
gh variable set TASK_SG_ID --body "<复用的任务安全组 ID>"
gh variable set SUBNET_IDS --body "<子网ID1>,<子网ID2>"
```

### 5. 首次部署（调度默认关闭）

合并到 `main` 会触发 `deploy-fargate` 工作流：从 S3 读取 `config/config.json`、读取 `llm.secretId` 确定 `CommonSecretArn`，构建 ARM64 镜像推到 ECR，再创建栈 `ai-daily-app`。也可以手动触发：`gh workflow run deploy-fargate`。到 GitHub 的 Actions 页确认成功。

### 6. 手动验证（调度仍关闭）

执行 `run-task` 的身份需要 `ecs:RunTask`，以及对执行角色和任务角色（栈 `ai-daily-app` 创建的两个 `ai-daily-app-*` 角色）的 `iam:PassRole`。

```bash
export CLUSTER_NAME=<集群名> SG=<任务安全组> SUBNETS=<子网ID1>,<子网ID2>
aws ecs run-task --cluster "$CLUSTER_NAME" --launch-type FARGATE --task-definition ai-daily \
  --network-configuration "awsvpcConfiguration={subnets=[$SUBNETS],securityGroups=[$SG],assignPublicIp=ENABLED}" \
  --overrides '{"containerOverrides":[{"name":"app","command":["fetch"]}]}'
aws logs tail /ecs/ai-daily --follow
aws s3 ls s3://<StateBucketName>/news-data/
```

确认日志里 fetch 正常结束、S3 出现 `fetch-*.json`；再把 `command` 换成 `["push"]` 跑一次，确认 Discord 收到推送。记录任务耗时：

```bash
aws ecs describe-tasks --cluster "$CLUSTER_NAME" --tasks <task-arn> \
  --query 'tasks[0].[startedAt,stoppedAt,stopCode,containers[0].exitCode]'
```

### 7. 打开调度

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

   脚本从 S3 下载 `config/config.json` 并从 `common_secret` 取 `aidaily_discord_bot_token`，生成 `config.json` 和 `.env`（权限 600）。它只动 `dnews-*` 单元、`/opt/ai-daily` 和用户 `aidaily`。

   - 用有 sudo 权限的登录用户（如 `ubuntu`）运行，不要切到 `aidaily`；脚本不依赖当前目录，放在 `/tmp` 里跑即可，**不要放进 `/opt/ai-daily`**（该目录非空时 `git clone` 会失败）。
   - 首次运行会让 uv 下载 Python 3.12（仓库根目录的 `.python-version` 固定了版本，与 Fargate 镜像一致）。Ubuntu 22.04 的系统 Python 是 3.10，不满足 `>=3.12`；不固定版本时 uv 可能选到还没有预编译包的新版本，`aiohttp` 就会因缺少 C 编译器（`cc`）而编译失败。
   - 跑完后仓库已克隆到 `/opt/ai-daily`，里面带着这个脚本，**以后重跑用 `sudo bash /opt/ai-daily/scripts/bootstrap-feedback.sh`**，不必再下载；`/tmp` 里的那份可以删掉。

4. 验证：

   ```bash
   systemctl status dnews-feedback.service dnews-feedback-sync.timer
   journalctl --namespace=dnews -u dnews-feedback.service -f
   ```

**重跑 bootstrap**（改了 config 之外的东西、想重建单元时）：`sudo bash /opt/ai-daily/scripts/bootstrap-feedback.sh`，幂等。

**机器被擦掉或换新机器**：重复第 2、3 步即可（全新机器上还没有 `/opt/ai-daily`，要先用 `curl` 下载脚本）。旧机器上的密钥作废：`aws iam delete-access-key --user-name aidaily --access-key-id <旧 ID>`。

## 三、日常运维

- **上传任何线上配置之前先校验并留备份**：S3 桶没开版本控制，覆盖后找不回旧版本；传上去的配置有错，之后每一轮 fetch、push 都会失败。在仓库根目录（`base_opml` 是相对路径）：

  ```bash
  aws s3 cp s3://<StateBucketName>/config/config.json /tmp/config.before.json   # 备份，回滚就是传回去
  # 改 config.aws.json 后
  uv run --frozen python scripts/check_config.py config.aws.json
  aws s3 cp config.aws.json s3://<StateBucketName>/config/config.json
  aws s3 cp s3://<StateBucketName>/config/config.json - | cmp - config.aws.json   # 回读，无输出即一致
  ```

  `check_config.py` 查的是：文件是合法 JSON 且含 `schedule`、`sources`、`schedule.fetch_lookback_minutes` 不超过 1440、`sources.base_opml` 找得到、`schedule` 能渲染成部署用的调度、订阅源能合并。LLM 密钥、S3 权限不在检查范围内。改完确认生效，见下面的"确认最近一轮抓取"。
- **改调度**（`schedule`）：更新 `config.aws.json`，重新上传到 S3：`aws s3 cp config.aws.json s3://<StateBucketName>/config/config.json`，再 `gh workflow run deploy-fargate`（调度由部署时渲染，改了必须重新部署）。
- **改成每天抓一次再推送**（spec 004）：`schedule` 里删掉 `fetch_interval_minutes`，加 `"fetch_cron": ["30 7 * * *"]`（按 `timezone_hours` 解释），`push_cron` 留 `["0 8 * * *"]`，需要时加 `"immediate_push_enabled": false` 关掉即时推送。**先合并并部署带 `fetch_cron` 的代码，再上传配置、重新部署调度**，反过来旧代码读不到 `fetch_interval_minutes` 会 `KeyError`。抓取要在推送前跑完（早报不等抓取），用上面的 `last_fetch_round.py` 看那一轮的耗时再调 `fetch_cron`。当天那一轮抓取失败，前一天的条目拿不回来（次日窗口只回看 24 小时），要当天手动补跑一次抓取任务。
- **改其他配置**：同上更新 S3 对象；Fargate 下一次任务自动拉取生效；Lightsail 上重新拉取并重启：

  ```bash
  sudo -u aidaily -H /home/aidaily/.local/bin/uv run --project /opt/ai-daily \
    python /opt/ai-daily/scripts/pull_config.py --secret-id common_secret \
    --project-dir /opt/ai-daily \
    --region <区域>
  sudo systemctl restart dnews-feedback.service
  ```

- **轮换 LLM 密钥**：在 `common_secret` 中更新 `deepseekapikey` 的值，下一次任务自动用上。
- **轮换 Discord 凭据**：在 `common_secret` 中更新 `aidaily_discord_webhook_url` 或 `aidaily_discord_bot_token`，重新拉取配置并重启。
- **确认最近一轮抓取**（部署或改配置之后）：`uv run --frozen python scripts/last_fetch_round.py`（可加 `--region`、`--scan N`；需要能读 `/ecs/ai-daily` 的 AWS 凭证）。打印最近一轮 fetch 的状态（已完成 / 失败 / 还没看到结束标志）、订阅源数、抓到和新消息条数、评分批次数、热点数、获取失败的订阅源和评分警告条数。时间是 UTC（`aws s3 ls` 显示的是本机时区）；容器输出按块缓冲，几分钟没有新行不代表任务结束，以"Fetch Job 完成"为准。
- **查看 Fargate 日志**：`aws logs tail /ecs/ai-daily --follow`。
- **Lightsail 同步**：`systemctl list-timers dnews-feedback-sync.timer`；`journalctl --namespace=dnews -u dnews-feedback-sync.service -n 50`。

## 公开版早报

把删掉内部说明的早报写进状态桶 `public/daily/`，curryxu.com 经自己的 CloudFront 读取（规格 `docs/specs/005-public-morning-report.md`）。**公开前没有人审。** 开关缺省关闭。

### 上线

1. 合并代码，等应用栈自动部署（任务角色拿到 `public/daily/*` 权限）。
2. 管理员在 `ap-southeast-1` 给状态桶加读取方分发的桶策略：

   ```bash
   aws cloudformation describe-stacks --stack-name curryxu-com-edge \
     --query "Stacks[0].Outputs[?OutputKey=='DistributionId'].OutputValue" --output text
   aws cloudformation deploy --stack-name ai-daily-ci --template-file deploy/fargate/ci.yaml \
     --capabilities CAPABILITY_NAMED_IAM --parameter-overrides PublicReaderDistributionId=<分发ID>
   ```

   读取方换了分发（ID 变化）后要带新 ID 重做这一步。
3. 线上 `config.aws.json` 加 `"public_report": {"enabled": true}`，按"日常运维"校验并上传。
4. 次日核对：匿名直接访问 S3 对象返回 403；经 curryxu.com 能读到当天文件；`news-data/`、`takedown/` 下的内容读不到。

### 撤下与重新公开

在仓库根目录用管理员身份运行（两条命令都可重复执行，中途失败重跑一次）：

```bash
export AWS_DEFAULT_REGION=ap-southeast-1
uv run --frozen python scripts/public_report.py takedown <YYYY-MM-DD> --bucket <StateBucketName>
uv run --frozen python scripts/public_report.py republish <YYYY-MM-DD> --bucket <StateBucketName>
```

- `takedown` 把日文件存成记号 `takedown/daily/<日期>.json`，删日文件，重写索引。之后重跑早报、重新部署、开关开合都不会重新发布，只有 `republish` 能解除。
- 撤下对重新打开页面的读者 5 分钟内生效。
- 早报任务正在发布时撤下，日文件可能被重新写出来：避开 08:00 前后几分钟，撤下后隔一会儿核对一次，还在就再执行一遍（此时记号会换成重新写出来的那一份；要保留原件就先把记号下载下来）。
- 改了内容再公开：下载记号、改好、传回原键，再 `republish`。
- 当天还没发布就撤下会留空记号，`republish` 只解除拦截，内容等下一次早报写入。

停止全部公开：关开关并删除 `public/`，或撤掉桶策略。

## 四、排错

| 现象 | 排查 |
|---|---|
| 任务启动即失败，日志里是"拉取配置失败" | 确认 `s3://<StateBucketName>/config/config.json` 存在；任务角色对桶的 `s3:GetObject` 权限 |
| 任务启动即失败，日志里是"拉取状态失败" | 任务角色对桶的权限、`STATE_BUCKET` 是否注入、S3 是否可达；入口脚本为避免重复推送会终止任务 |
| 早报晚报互换 | `config.json` 的 `schedule` 与已部署调度不一致：重新部署；确认 `timezone_hours` |
| 反馈服务回复"来源为空" | Lightsail 上 `news-data/fetch-*.json` 是否同步下来（看同步定时器日志） |
| 重启后漏了消息 | 检查 `s3://<StateBucketName>/feedback/cursor.json` 是否存在、`aidaily` 对 `feedback/*` 的权限 |
| 工作流在 `cloudformation deploy` 失败 | 先看栈事件：`aws cloudformation describe-stack-events --stack-name ai-daily-app --max-items 10` |
| 工作流第一步 `configure-aws-credentials` 报 `Not authorized to perform sts:AssumeRoleWithWebIdentity` | 部署角色信任条件里的 `sub` 与令牌不一致。用 `gh api repos/<owner>/<repo>/actions/oidc/customization/sub` 查 `sub_claim_prefix`（启用 immutable subject 时带数字 ID），对照 `aws iam get-role --role-name ai-daily-github-deploy` 里的信任策略；不一致就用 `GitHubSubjectPrefix` 参数重新部署管理员栈 |
| 工作流在读 config.json 时失败 | 确认 `s3://<StateBucketName>/config/config.json` 存在且含 `llm.secretId`；部署角色对该对象有 `s3:GetObject` |
