# AI 每日资讯推送系统

AI 驱动的 RSS 新闻聚合与推送系统，支持 400+ 信息源，使用 LLM 智能评分筛选，定时推送到 Discord/飞书。

当前阶段：已上线运行。支持 RSS 抓取、LLM 评分、定时推送、即时推送，早报含 GitHub / Hacker News / 洞察三个扩展板块，另有 Discord 回复反馈（经 issue + PR 调整偏好）和 Fargate 云端部署。

## 技术栈

- 语言：Python 3.12+
- 框架：asyncio
- 依赖：见 `pyproject.toml`
- 包管理：uv（`pyproject.toml` + `uv.lock`）；Docker 镜像内用 pip 安装 `requirements.txt`
- 测试：pytest

## 开发规则

1. 任何代码改动如果与 docs/ 下的文档不一致，必须同步更新对应文档
2. 产品决策变更（功能取舍、交互调整、设计修改）和任务进度 写入 docs/plan.md 的`## 技术决策记录` 和 `## 开发进度`
3. 不确定的产品问题先问用户，不要自行决定
4. 敏感信息（API Keys、Webhook URLs）通过环境变量管理，不硬编码
5. config 有更新需要即时更新对应文档 

## 文档索引

- 领域术语（订阅源、条目、早报、热点线等的统一叫法）→ [GLOSSARY.md](GLOSSARY.md)
- 技术架构 → [docs/tech-spec.md](docs/tech-spec.md)
- 开发计划 → [docs/plan.md](docs/plan.md)
- 早报扩展板块设计（GitHub / HN / 洞察）→ [docs/extra-sections-design.md](docs/extra-sections-design.md)
- agent 处理 issue 的约定 → [docs/agent-playbook.md](docs/agent-playbook.md)
- 实施计划归档 → [docs/superpowers/plans/](docs/superpowers/plans/)

## Agent skills

### Issue tracker

Issue 放在本仓库的 GitHub Issues（用 `gh` CLI），仓库公开，发出的内容人人可见。两个例外：完整 spec 按 `AGENTS.md` 写进 `docs/specs/`；`/to-tickets` 拆出的 ticket 写本地 `.scratch/`（不入库），不发 issue。见 `docs/agents/issue-tracker.md`。

### Triage labels

默认的五个角色标签：`needs-triage`、`needs-info`、`ready-for-agent`、`ready-for-human`、`wontfix`。见 `docs/agents/triage-labels.md`。

### Domain docs

单一上下文：根目录一个 `GLOSSARY.md`，ADR 放 `docs/adr/`。见 `docs/agents/domain.md`。
