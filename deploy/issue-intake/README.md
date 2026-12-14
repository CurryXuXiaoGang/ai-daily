# issue-intake Lambda

把请求落成 GitHub issue，目标仓库由栈参数 `IssueRepo` 指定（ai-daily 当前用本仓库 `CurryXuXiaoGang/ai-daily`，公开）。接口与项目无关：ai-daily 的反馈服务以 `project=ai-daily`、`source=discord` 调用；CloudWatch 日志告警（故障 issue，见 `docs/specs/001-cloudwatch-fault-issues.md`）以 `source=cloudwatch` 调用同一个函数，正文的渲染不同（见下面"正文渲染"）。

## 契约

请求（`lambda.invoke`，`RequestResponse`）：

| 字段 | 约束 |
|---|---|
| `v` | 固定为 `1` |
| `project`、`source` | 匹配 `^[a-z0-9][a-z0-9-]{0,30}$` |
| `dedupe_key` | 匹配 `^[A-Za-z0-9._:/-]{1,200}$`，同一个 key 只会建一次 issue |
| `title` | 必填，≤80 字 |
| `summary` | 可选，≤300 字 |
| `text` | 必填，≤4000 字（Discord 是用户原话，cloudwatch 是日志片段） |
| `context` | 对象，序列化后 ≤8 KB |

响应：成功 `{"ok": true, "issue_number": 12, "issue_url": "...", "duplicate": false}`；失败 `{"ok": false, "error": "..."}`。

issue 标题是 `[<project>] <title>`，标签是 `project:<project>` 和 `source:<source>`，正文末尾有一行 `dedupe-key: <key>` 和一段机器可读注释 `<!-- curry-issue:v1 {...} -->`，agent 从中读取结构化上下文。

### 正文渲染

正文里 `summary`（有就写 `**摘要**：…`）、`dedupe-key:` 行和机器可读注释对所有 `source` 一样，只有 `text` 的渲染按 `source` 区分：

| `source` | `text` 的渲染 |
|---|---|
| `cloudwatch` | 小标题 `**日志片段**：`，`text` 原样放进代码围栏。围栏的反引号数比 `text` 里最长的连续反引号串多一个（至少 3 个），所以日志里自带 ` ``` ` 也截不断围栏 |
| 其他（如 `discord`） | 小标题 `**原话**：`，`text` 每行加 `> ` 渲染成引用块；回复所涉订阅源、链接（`context.reply`）接在后面 |

其他 `source` 的正文与加入 cloudwatch 渲染之前逐字节一致（有测试守着）。

## 权限

- Lambda 执行角色只能读取一个 Secrets Manager 密钥，里面是 GitHub token（只需要 `IssueRepo` 所指仓库的 Issues 读写权限；fine-grained token 只勾这一个仓库）。
- 调用方只需要对函数 ARN 授予 `lambda:InvokeFunction`。

## 部署（手动，部署脚本将来由仓库统一提供）

改了 `handler.py`（例如加了 cloudwatch 渲染）之后要重新跑下面两条命令，参数同首次部署；`deploy-fargate.yml` 不会部署这个栈。

```bash
aws cloudformation package \
  --template-file deploy/issue-intake/template.yaml \
  --s3-bucket <你的构建桶> \
  --output-template-file /tmp/issue-intake-packaged.yaml

aws cloudformation deploy \
  --template-file /tmp/issue-intake-packaged.yaml \
  --stack-name curry-issue-intake \
  --capabilities CAPABILITY_IAM CAPABILITY_AUTO_EXPAND \
  --parameter-overrides \
      IssueRepo=<owner>/ai-daily \
      GitHubTokenSecretArn=<密钥 ARN>
```

### 切换目标仓库

已有的栈改 `IssueRepo`（例如从旧的 `curry-issue` 改到 `ai-daily`）。代码没变，所以不需要重新打包，也不需要构建桶：

1. 目标仓库先开启 Issues（`ai-daily` 默认是关闭的）：`gh repo edit <owner>/<repo> --enable-issues`。
2. 查当前栈参数，记下 `GitHubTokenSecretArn`：

   ```bash
   aws cloudformation describe-stacks --stack-name curry-issue-intake \
     --query 'Stacks[0].Parameters' --output table
   ```

3. **先**换 token：对目标仓库有 Issues 读写权限的 fine-grained token，只勾这一个仓库；密钥值就是 token 本身（纯文本）。在自己的终端里运行，别让 token 进聊天记录或命令历史：

   ```zsh
   read -rs "TOKEN?GitHub token: "
   aws secretsmanager put-secret-value --secret-id <GitHubTokenSecretArn> --secret-string "$TOKEN"
   unset TOKEN
   ```

4. **再**改 `IssueRepo`。函数会缓存 token，改配置会让它重启并读到新 token，所以顺序不能反：

   ```bash
   aws cloudformation update-stack --stack-name curry-issue-intake \
     --use-previous-template \
     --capabilities CAPABILITY_IAM CAPABILITY_AUTO_EXPAND \
     --parameters \
       ParameterKey=IssueRepo,ParameterValue=<owner>/<repo> \
       ParameterKey=FunctionName,UsePreviousValue=true \
       ParameterKey=GitHubTokenSecretArn,UsePreviousValue=true
   aws cloudformation wait stack-update-complete --stack-name curry-issue-intake
   ```

5. 去重只在目标仓库内搜索：旧仓库里已有的 issue 不参与去重，也不会自动迁移。
6. 发一条真实请求，确认 issue 带上了 `project:ai-daily`、`source:discord` 标签；没带上就在目标仓库手动建这两个标签。

`config.json` 的 `feedback.intake.function_name` 填函数名（默认 `ai-daily-create-github-issue`）。
