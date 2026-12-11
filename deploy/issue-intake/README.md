# issue-intake Lambda

把请求落成私有仓库 `curry-issue` 里的 GitHub issue。接口与项目无关：ai-daily 的反馈服务以 `project=ai-daily`、`source=discord` 调用；将来 CloudWatch 自动建 issue 可以用 `source=cloudwatch` 调用同一个函数。

## 契约

请求（`lambda.invoke`，`RequestResponse`）：

| 字段 | 约束 |
|---|---|
| `v` | 固定为 `1` |
| `project`、`source` | 匹配 `^[a-z0-9][a-z0-9-]{0,30}$` |
| `dedupe_key` | 匹配 `^[A-Za-z0-9._:/-]{1,200}$`，同一个 key 只会建一次 issue |
| `title` | 必填，≤80 字 |
| `summary` | 可选，≤300 字 |
| `text` | 必填，≤4000 字（用户原话） |
| `context` | 对象，序列化后 ≤8 KB |

响应：成功 `{"ok": true, "issue_number": 12, "issue_url": "...", "duplicate": false}`；失败 `{"ok": false, "error": "..."}`。

issue 标题是 `[<project>] <title>`，标签是 `project:<project>` 和 `source:<source>`，正文末尾有一行 `dedupe-key: <key>` 和一段机器可读注释 `<!-- curry-issue:v1 {...} -->`，worker 和 agent 从中读取结构化上下文。

## 权限

- Lambda 执行角色只能读取一个 Secrets Manager 密钥，里面是 GitHub token（只需要 `curry-issue` 仓库的 Issues 读写权限）。
- 调用方只需要对函数 ARN 授予 `lambda:InvokeFunction`。

## 部署（手动，部署脚本将来由仓库统一提供）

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
      IssueRepo=<owner>/curry-issue \
      GitHubTokenSecretArn=<密钥 ARN>
```

`config.json` 的 `feedback.intake.function_name` 填函数名（默认 `ai-daily-create-github-issue`）。
