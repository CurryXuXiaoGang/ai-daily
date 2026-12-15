# log-watch Lambda

监控日志组 `/ecs/ai-daily`：fetch / push 任务失败时，整理失败前后的日志，脱敏后调用 [issue-intake](../issue-intake/README.md) 建**故障 issue**（`project=ai-daily`、`source=cloudwatch`）。设计、验收与已接受的风险见 [`docs/specs/001-cloudwatch-fault-issues.md`](../../docs/specs/001-cloudwatch-fault-issues.md)，术语见 [`GLOSSARY.md`](../../GLOSSARY.md)。

**这个栈是手动部署的，不进 `deploy-fargate.yml`**（CI 的两个角色没有建 Lambda 与 `logs:PutSubscriptionFilter` 的权限）。部署就是开，删栈就是关。

## 工作方式

```
/ecs/ai-daily 里出现含 ❌ 或 Traceback 的行
  → 订阅过滤器把命中行（gzip + base64）异步推给 watcher
  → watcher 取该日志流 [T-120s, T+15s] 内最新的 50 行（T = 本批命中行里最早的时间戳）
  → 脱敏、选指纹行、算 dedupe_key
  → 同步调用 issue-intake；返回 ok:false 或调用抛异常时 watcher 报错，由 Lambda 异步调用自带的 2 次重试兜底
```

- **触发**：过滤模式 `?"❌" ?"Traceback"`。`❌` 表示整个任务失败，`Traceback` 覆盖未捕获异常；`⚠️`（单个订阅源失败、评分与板块的降级）不触发。
- **一次调用最多一个 issue**：订阅事件只属于一个日志流，同一批里的多个命中行（例如 `Traceback` 与 `❌`）只调用一次 intake。
- **指纹行**：窗口里最先出现的 `❌` 行；没有就取最后一个 traceback 的异常行，再没有取窗口最后一行。`job` 由窗口里的 `Fetch 任务失败` / `Push 任务失败` 判断，判断不出为 `unknown`。
- **去重**：`dedupe_key = <job>:<指纹>:<UTC 日期>`，日期取命中行的时间。intake 的去重不限定 `is:open`，所以同一天同一个错最多一个 issue，隔天没修好会再来一个，修好后复发也能再建。指纹把 URL、UUID、十六进制串、ISO 时间和数字换成占位符后取 SHA-1 前 12 位。
- **脱敏**（公开仓库）：Discord / 飞书 Webhook URL、带凭证的 URL、`Bearer …`、`sk-…`、`AKIA…` / `ASIA…`、12 位账号 ID、`arn:aws:…`、`token=…` 这类赋值、私网 IP 与 `.internal` / `.local` 主机名都会换成占位符。`text`、`summary`、`title`、指纹都从脱敏后的日志算出；`context` 里只有 `job`、`log_group`、`log_stream`、`window_start`、`window_end`、`fingerprint`。
- **长度**：`text` ≤ 4000 字符，超长时从头部截、保留靠近失败的尾部；`summary` ≤ 300，`title` ≤ 80（intake 的契约，超了 intake 会拒收，重试也不会成功）。

## SAM 参数

| 参数 | 默认值 | 说明 |
|---|---|---|
| `IntakeFunctionName` | `ai-daily-create-github-issue` | issue-intake 的函数名 |
| `LogGroupName` | `/ecs/ai-daily` | 要监控的日志组，必须已存在（由 `ai-daily-app` 栈创建） |
| `Project` | `ai-daily` | 写进 issue 的 `project` 标签（环境变量 `PROJECT`）。端到端测试时临时设为 `ai-daily-test`，测完改回 |

函数名固定为 `ai-daily-log-watch`。

## 权限

- watcher 的执行角色：对 `IntakeFunctionName` 指向的函数 `lambda:InvokeFunction`；对 `LogGroupName` 的日志流 `logs:GetLogEvents`。
- `AWS::Lambda::Permission`：只允许 `logs.amazonaws.com` 以该日志组（同账号）为来源调用 watcher。订阅过滤器依赖它，创建顺序已在模板里声明。

## 部署（手动）

先决条件：

1. `ai-daily-app` 栈已部署，日志组 `/ecs/ai-daily` 存在。
2. `curry-issue-intake` 已按 [issue-intake 的 README](../issue-intake/README.md) 重新部署过，带上 `source=cloudwatch` 的"日志片段"渲染。
3. [`docs/agent-playbook.md`](../../docs/agent-playbook.md) 里的故障 issue 流程已合并，EC2 上的 agent 已按手册改好。**这个栈要放在上线顺序的最后一步**：agent 没改好就开始建 issue，agent 只会回复"需要人工处理"。

```bash
aws cloudformation package \
  --template-file deploy/log-watch/template.yaml \
  --s3-bucket <你的构建桶> \
  --output-template-file /tmp/log-watch-packaged.yaml

aws cloudformation deploy \
  --template-file /tmp/log-watch-packaged.yaml \
  --stack-name ai-daily-log-watch \
  --capabilities CAPABILITY_IAM CAPABILITY_AUTO_EXPAND
```

改了 `handler.py` 之后重新跑这两条命令。要改参数加 `--parameter-overrides Project=ai-daily-test`。

**关掉**：删除栈 `ai-daily-log-watch`（订阅过滤器随栈删除）。**`ai-daily-app` 栈被删除重建后**，订阅过滤器要重新部署（过滤器按日志组名引用 `/ecs/ai-daily`）。

## 验证过滤模式（`aws logs test-metric-filter`）

`❌` 不是 ASCII，过滤模式是否可用要在真实格式的日志上验证。下面的命令不碰任何资源，只评估模式：

```bash
aws logs test-metric-filter --filter-pattern '?"❌" ?"Traceback"' --log-event-messages \
  "📡 开始抓取 412 个订阅源..." \
  "⚠️ [score_batch] 2 个错误: timeout" \
  "Traceback (most recent call last):" \
  "RuntimeError: boom" \
  "❌ Fetch 任务失败: boom" \
  "❌ 拉取配置失败，终止本次任务" \
  "✅ LLM 接口可用"
```

预期 `matches` 里只有 `Traceback (most recent call last):` 和两条 `❌` 行，`⚠️`、`📡`、`✅` 与只有异常名的 `RuntimeError: boom` 不命中。上面的命令用真实格式的日志验证过。如果将来某个区域或 CLI 版本不认引号里的 `❌`，把模板里的 `FilterPattern` 改成 `?"Traceback" ?"任务失败"`，并同样验证一次。

## 手动端到端验证（上线前跑一次）

需要部署栈的 AWS 凭证，不在自动测试里。用临时的 `Project=ai-daily-test`，让建出的 issue 带 `project:ai-daily-test` 而不是 `project:ai-daily`。手册规定 agent 不处理 `project:` 值不是 `ai-daily` 的 issue（见 [`docs/agent-playbook.md`](../../docs/agent-playbook.md) 总原则 6），所以只要 EC2 上的 agent 已按手册改好，它就不会接走这个测试 issue。**agent 还没改好时不要跑这一步**：测试 issue 同样带 `source:cloudwatch` 且作者是所有者，agent 会把它当真故障去修、开 PR。

1. 部署时把 `Project` 设为 `ai-daily-test`：

   ```bash
   aws cloudformation deploy \
     --template-file /tmp/log-watch-packaged.yaml \
     --stack-name ai-daily-log-watch \
     --capabilities CAPABILITY_IAM CAPABILITY_AUTO_EXPAND \
     --parameter-overrides Project=ai-daily-test
   ```

2. 挑一个真实日志流和一个**过去某天**的时间戳。key 里的日期取这个时间戳的日期，所以不会占用今天的去重名额：

   ```bash
   aws logs describe-log-streams --log-group-name /ecs/ai-daily \
     --order-by LastEventTime --descending --max-items 3 \
     --query 'logStreams[].[logStreamName,firstEventTimestamp,lastEventTimestamp]' --output text
   ```

3. 构造一个指向该日志流的合成订阅事件（`LOG_STREAM`、`TS_MS` 换成上一步选的；窗口里正好有失败日志最好，没有也行，watcher 会取窗口里最后一行当指纹行）并调用：

   ```bash
   export LOG_STREAM='<日志流名>' TS_MS='<毫秒时间戳>'
   python3 - > /tmp/log-watch-event.json <<'PY'
   import base64, gzip, json, os
   payload = {
       "messageType": "DATA_MESSAGE",
       "logGroup": "/ecs/ai-daily",
       "logStream": os.environ["LOG_STREAM"],
       "subscriptionFilters": ["manual-test"],
       "logEvents": [{"id": "1", "timestamp": int(os.environ["TS_MS"]), "message": "❌ Fetch 任务失败: 手动验证"}],
   }
   data = base64.b64encode(gzip.compress(json.dumps(payload, ensure_ascii=False).encode("utf-8"))).decode()
   print(json.dumps({"awslogs": {"data": data}}))
   PY

   aws lambda invoke --function-name ai-daily-log-watch \
     --payload fileb:///tmp/log-watch-event.json /tmp/log-watch-out.json
   cat /tmp/log-watch-out.json
   ```

   输出里有 `issue_url`、`duplicate: false`。

4. 打开建出的 issue，核对：
   - 标题是 `[ai-daily-test] [故障] <job> 任务失败: …`，标签是 `project:ai-daily-test` 与 `source:cloudwatch`（标签没带上就在仓库里手动建）
   - 正文有 `**摘要**`、`**日志片段**` 与代码围栏，围栏里的日志没有 Webhook、token、账号 ID、ARN、私网 IP 等
   - 有 `dedupe-key: <job>:<12 位指纹>:<日期>` 一行和 `<!-- curry-issue:v1 {…} -->`，其中 `context` 里没有账号 ID、没有控制台链接
5. 再调用一次第 3 步的命令，应返回同一个 issue、`duplicate: true`。
6. **手动关闭**这个测试 issue。
7. 把 `Project` 改回 `ai-daily` 重新部署（第 1 步的命令去掉 `--parameter-overrides`，或显式写 `Project=ai-daily`），确认 `aws lambda get-function-configuration --function-name ai-daily-log-watch --query 'Environment.Variables.PROJECT'` 输出 `"ai-daily"`。

## 已知限制

见 spec 的"已接受的风险"：watcher 自身失败只留在它自己的 Lambda 日志里，没有告警；`Traceback` 行与 `❌` 行被分到两批投递时可能各建一个 issue；日志片段里可能夹着订阅源标题等外部文本，agent 一律当数据处理。
