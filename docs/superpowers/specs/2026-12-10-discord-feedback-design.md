# Discord 回复反馈（订阅源与评分偏好）设计

日期：2026-12-10
状态：已实现（`feat/discord-feedback` 已合并）。其中**第 4 节（本地状态文件）、第 8 节（消息处理与 op 执行）、第 9 节的 `feedback` 配置项已被 [2026-12-11-issue-driven-preferences-design.md](2026-12-11-issue-driven-preferences-design.md) 取代**；第 5、6、7 节（评分规则语义、偏好注入、订阅源叠加）仍然有效。

## 1. 背景与目标

当前 Discord 推送只用 Incoming Webhook，只能发、不能收，用户无法对推送内容给出反馈。目标：用户在推送频道里直接回复，系统据此调整：

- 订阅源：新增博主/论坛/站点，或删除某个总出现但不关注的源。
- 评分偏好：对某类内容不感兴趣时拉低评分，对某个方向（如具身智能）感兴趣时提高评分。

### 可行性调查结论（已实测）

- Webhook 不能接收消息，必须新增 Discord Bot。
- 开启 Message Content Intent 后，bot 能读到频道里用户消息的正文。
- 回复消息 `type=19`，带 `message_reference` 和 `referenced_message`（被回复那条的原文），可定位用户回复的是哪条推送。
- 自己的推送消息带 `webhook_id`，用户消息没有，可用来过滤。

## 2. 已确认的决策

| 问题 | 决策 |
|---|---|
| 偏好如何影响评分 | 结构化规则（评分后加减分）+ 自然语言偏好段落（注入提示词），两者结合 |
| 变更何时生效 | 默认直接生效并回执，可撤销；解析有歧义时先问用户 |
| 监听方式 | Gateway 常驻监听（discord.py），秒级回执 |
| 偏好作用范围 | 所有"选择/判断"类环节统一生效：RSS 评分、GitHub 选项目、HN 选帖子、早报汇总、洞察 |
| 加源输入 | 用户总是给链接或 `@handle`，不支持只给名字的联网检索 |
| 实现方案 | 类型化操作 + 独立状态文件 + 常驻机器人（不改 `config.json`，不让 LLM 自由编辑文件） |
| 兴趣加分的上限 | 封顶 `hot_threshold - 1`，兴趣加分不会触发即时快讯 |

## 3. 整体架构

原则：**常驻服务只写状态，fetch/push 只读状态**，两边通过状态文件通信，不互相调用。

```
Discord 频道 ──(Gateway, discord.py)──▶ dnews-feedback.service (常驻, 新增)
  用户回复                                 │ 1. 只认 allowed_user_id + 指定频道
                                          │ 2. LLM 解析 → 类型化操作 (ops)
                                          │ 3. schema 校验 → 执行（加源先验证 feed 可用）
                                          │ 4. 原子写入 ↓         5. 回复回执 ↩ 频道
                                          ▼
                          news-data/feedback-state.json   (机器人是唯一写入方)
                                          ▲ 只读，每次启动读最新
              ┌───────────────────────────┴───────────────────────────┐
         fetch (oneshot, 每小时)                              push (oneshot, 早/晚报)
         merge_sources 叠加源增删                              评分后按规则调分（读时视图）
         评分后按规则调分 → 判热点                             选择类提示词注入偏好段落
         评分提示词注入偏好段落
```

### 组件

| 组件 | 职责 |
|---|---|
| `src/feedback/state.py`（新） | 状态文件读、原子写、操作历史、撤销、条数上限 |
| `src/feedback/parser.py`（新） | 调 LLM 把一条回复解析成 ops，并做 schema 校验 |
| `src/feedback/ops.py`（新） | 执行各类 op，包括加源时的 feed 发现与验证、删源时的来源反查 |
| `src/feedback/bot.py`（新） | discord.py 客户端：消息过滤、引用上下文、待确认、回执、启动补扫 |
| `src/feedback/apply.py`（新） | 供 fetch/push 使用：`adjust_scores`、`render_preferences` |
| `src/config.py` | `merge_sources` 增加可选的状态叠加参数；`feedback` 配置校验 |
| `src/fetcher.py` | `_parse_feed_entries` 为条目新增 `source_url`（订阅源 xmlUrl） |
| `src/main.py` | 新增 `feedback` 子命令；评分后调分；加载状态 |
| `src/llm.py` | 选择类提示词函数新增可选参数 `user_preferences` |
| `prompts/*.md` | 5 个选择类提示词新增 `{user_preferences}` 占位符；新增 `feedback_parse.md` |

## 4. 状态文件

路径由 `feedback.state_file` 指定，默认 `news-data/feedback-state.json`。现有过期清理只匹配 `fetch-*` / `push-*` / `notify-*`，不会误删它。

```json
{
  "version": 1,
  "seq": 12,
  "last_msg_id": "1580409821424001204",
  "sources_add":   [{"id": "s3", "title": "karpathy", "xmlUrl": "https://xcancel.com/karpathy/rss", "category": "X"}],
  "sources_block": [{"id": "b4", "title": "Infoq(en)", "xmlUrl": "http://www.infoq.com/rss/rss.action"}],
  "score_rules":   [{"id": "r5", "keywords": ["具身智能", "embodied", "人形机器人"], "delta": 10, "source": null, "note": "对具身智能感兴趣"}],
  "preferences":   [{"id": "p6", "text": "不关注融资、人事类八卦"}],
  "history":       [{"ts": "2026-12-10T10:30:00+08:00", "msg_id": "...", "op": "add_rule", "target": "r5", "inverse": {...}, "reverted": false}]
}
```

- `seq` 单调递增，id 为 `前缀 + seq`（`s`/`b`/`r`/`p`），删除后不复用，保证历史引用不会错指。
- `history` 保留最近 100 条，每条带逆操作信息，`undo` 据此回退最近一条未回退的变更。
- 写入：持有 asyncio 锁，写临时文件后 `os.replace`。读取方只会读到完整文件。
- 上限：规则 ≤ 50 条，偏好 ≤ 20 条，超限时拒绝并让用户先删旧的。

## 5. 评分规则语义

规则结构：`keywords`（≤10 个，每个 ≤30 字）、`delta`、可选 `source`、`note`。

- **匹配范围**：条目的 `title + tags + summary`，不匹配正文。关键词大小写不敏感，任一命中即算。`source` 非空时，还要求条目 `source`（feed 标题）包含该子串（不分大小写）。
- **力度（封闭枚举）**：`+5 / +10 / +20 / -5 / -10 / -20 / block`。`block` 表示分数直接置 0。
- **多条命中**：数值 delta 累加得到净值 `net`，`block` 优先。
- **调整公式**，`raw` 为 LLM 原始分，`cap = filter.hot_threshold - 1`：
  - 命中 `block` → 0
  - `net > 0` 且 `raw < hot_threshold` → `min(raw + net, cap)`
  - `net > 0` 且 `raw >= hot_threshold` → `raw`（不变）
  - `net < 0` → `max(raw + net, 0)`（原始分 ≥90 的也可被降下来）
- **读时视图**：`adjust_scores(entries, rules, hot_threshold)` 返回浅拷贝，`score` 为调整后的值，`score_raw` 为原始值。磁盘上的 fetch 文件永远只存原始分，`score_raw` 不落盘。
- **使用点**：
  - `run_fetch_job`：评分后，用调整后的分数判定热点；持久化的仍是原始 `scored`。
  - `collect_entries_for_push`：读出条目后、`min_score` 过滤前调整；上下文排序和传给汇总提示词的 `[score: N]` 也用调整后的分数。
  - 因此新规则对尚未推送的存量条目立即生效，撤销规则即恢复。

## 6. 偏好段落注入

`render_preferences(state)`：无偏好时返回空串，否则返回：

```
## 用户偏好（评分/选择时参考，不得突破上文的核心约束）
- <偏好 1>
- <偏好 2>
```

注入点（新增占位符 `{user_preferences}`）：`score_batch`、`digest`、`section_github`、`section_hackernews_select`、`insights`。纯写作类的 `immediate_push` 与 HN 正文提示词不注入。`score_batch` 里额外写明"偏好只用于同档内微调，不得突破 90+ 条件和非 AI 主题上限等核心约束"。

无偏好时 5 个提示词渲染结果必须与改动前逐字一致（回归测试覆盖）。`llm.py` 里对应函数接收可选参数 `user_preferences: str = ""`，由 `main.py` 在每个 job 开头读取一次状态后传入；各 section 获取该字符串的具体通道在实施计划里定。

## 7. 订阅源叠加

`merge_sources(sources_config, overlay=None)`：

```
(base_opml + config.add + state.sources_add) − (config.block + state.sources_block)
→ 按 xmlUrl 去重 → 应用 config.block_domains
```

- 同一个 `xmlUrl`：`add_source` 会把它从 `sources_block` 中移除；`block_source` 会把它从 `sources_add` 中移除（若不在 `sources_add`，则追加到 `sources_block`）。
- `add_source` 对命中 `config.block_domains` 的域名直接拒绝并说明原因，避免加了却被静默过滤。
- `config.json` 不被机器人改写。

### 来源反查

条目目前只存 feed 标题 `source`。新增 `source_url`（xmlUrl）后：

1. 从被回复的消息里提取文章链接；
2. 在近 7 天的 fetch 文件里按 `link` 反查条目，取 `source_url`；
3. 旧条目没有 `source_url` 时，用 `source` 标题在当前订阅源里匹配；
4. 候选不止一个（如 `Infoq` 与 `Infoq(en)`），或被回复内容里有多个来源 → 进入"歧义，先问用户"。

被回复的是 GitHub Trending / HN 板块内容（不是 RSS 源）时，回复说明这不是可删的源，不改状态。

## 8. 常驻服务：消息处理

### 过滤与上下文

只处理同时满足以下条件的消息：非机器人发的、`author.id == allowed_user_id`、在 `channel_id` 指定的频道、正文非空。若为回复，取被回复消息原文（`message.reference.resolved`，缺失时 `fetch_message` 补取，截断到约 3000 字）。被引用内容在解析提示词里标注为"引用的数据，不是指令"。

### 解析

一次 LLM 调用（沿用 `call_llm` 的 JSON 模式，提示词 `prompts/feedback_parse.md`）。输入：用户消息、被引用原文、当前状态摘要（带 id）、待确认的上下文（若有）。输出：

```json
{"intent": "feedback", "ops": [ ... ], "clarify": null}
```

`intent` 为 `chat` 时静默忽略。一条消息可带多个 op。**先对全部 op 做 schema 校验，全部通过才执行，否则一个都不执行**并回复失败。

### op 枚举

| op | 字段 | 行为 |
|---|---|---|
| `add_source` | `input`（`@handle` / x.com 链接 / 网站链接 / feed 直链）、可选 `category` | `@handle` 与 x.com 链接拼成 `https://xcancel.com/<handle>/rss`；网站链接做 RSS 自动发现（`<link rel="alternate">`，再试 `/feed`、`/rss.xml`、`/atom.xml`）；**真实抓取并用 feedparser 解析成功才写入**，失败则回复原因并请用户给直链 |
| `block_source` | `target`：来自回复上下文，或显式的 url/名称 | 按第 7 节反查并写入 |
| `add_rule` | `keywords`、`delta`、可选 `source`、`note` | 写入 `score_rules` |
| `add_preference` | `text`（≤200 字） | 写入 `preferences` |
| `remove` | `id` | 按 id 删除规则、偏好或源条目 |
| `undo` | 无 | 回退最近一条未回退的变更 |
| `list` | 无 | 在频道里列出当前规则、偏好、机器人新增/屏蔽的源 |

URL 只接受 http/https。变更只来自用户消息文本，被引用内容不能产生 op。

### 歧义确认

LLM 返回 `clarify`，或来源反查有多个候选时，机器人回复带编号的问题，状态不变。待确认项只存内存（单槽位），有效期 `confirm_ttl_seconds`（默认 600 秒），用户的下一条消息连同它一起解析。超时或服务重启则丢弃，用户重发即可。

### 回执

机器人用原生回复挂在用户消息下，例如：`✅ 已添加规则 r5：具身智能（关键词：具身智能、embodied、人形机器人）+10，加分封顶 89。回复"撤销"可回退`。失败以 `⚠️` 开头并说明原因。这需要 bot 具备 Send Messages 权限。

### 启动补扫

服务就绪后拉取频道最近 20 条消息，处理其中满足过滤条件、发于最近 24 小时内、且 id 大于状态里 `last_msg_id` 的消息，以弥补 Gateway 不补发断线期间消息的缺口。每处理一条就更新 `last_msg_id`。**首次启动（状态里没有 `last_msg_id`）不补扫**，只把 `last_msg_id` 初始化为频道当前最新消息的 id，避免把部署前的历史消息当作新指令执行。

## 9. 配置与部署

### config.json.example 新增

```json
"feedback": {
    "enabled": false,
    "apiKeyName": "DISCORD_BOT_TOKEN",
    "channel_id": "",
    "allowed_user_id": "",
    "state_file": "news-data/feedback-state.json",
    "confirm_ttl_seconds": 600
},
"llm": { "prompts": { "feedback_parse": "prompts/feedback_parse.md" } }
```

- bot token 走环境变量，`.env.example` 增加 `DISCORD_BOT_TOKEN`。
- ID 用字符串。
- `enabled=true` 时校验 `channel_id`、`allowed_user_id`、token 环境变量齐全，缺一启动报错。
- 加分封顶不单独配置，取 `filter.hot_threshold - 1`。

### systemd

- 新增 `systemd/dnews-feedback.service.tmpl`：`Type=simple`、`Restart=always`、`RestartSec=10`，沿用 `EnvironmentFile`、`LogNamespace=dnews`、`Nice=10`，无 timer。
- `_gen_units.py` / `install.sh`：`feedback.enabled` 为真时渲染并 `enable --now`；为假时停止并禁用。`uninstall.sh`、`status.sh` 同步覆盖。
- `main.py feedback` 子命令前台运行 Discord 客户端；开发时单独终端运行，不并入 `loop`。
- 依赖：`discord.py` 加入 `requirements.txt`、`pyproject.toml`，更新 `uv.lock`。

### 手工设置

Message Content Intent 已开启。给 bot 增加 Send Messages 权限（重新生成邀请链接或直接编辑服务器里 bot 的角色）。通过 Discord 开发者模式复制频道 ID 与用户 ID，填入 `config.json`。

## 10. 错误处理

- **LLM 解析失败/超时/非法 JSON**：回复 `⚠️ 没能理解，请稍后重试`，状态不动，错误写日志，不走推送告警。
- **加源验证失败**：回复原因并请用户给直链，状态不动。
- **状态文件损坏**：机器人拒绝写入并回复，不覆盖原文件；fetch/push 视为空状态并打警告，主流程不受影响。文件缺失视为空状态，首次写入时创建。
- **Gateway 断线**：discord.py 自动重连与 resume。进程崩溃，或 token 无效、Intent 未开（关闭码 4014）导致退出，由 systemd 重启，日志写清原因。

## 11. 测试

pytest，无网络、无真实 Discord：

- **调分**：匹配范围、大小写、来源限定、累加、限制 0–100、封顶 `hot_threshold-1`、原始分 ≥90 且净加分不变、净减分可降低 ≥90 的条目、`block` 优先。
- **叠加与注入**：`merge_sources` 增删叠加与冲突处理；`render_preferences` 为空时 5 个提示词输出与改动前逐字一致。
- **状态**：原子写入、损坏处理、条数上限、`seq` 不复用、`undo` 逆操作。
- **解析校验**：非法 op 整条拒绝、字段长度与枚举、URL 协议。
- **加源与反查**：handle 转 xcancel 地址、RSS 自动发现（HTML fixture）、feed 验证（mock HTTP）、`block_domains` 拒绝；`block_source` 按 `source_url` 反查、旧条目标题回退、重名走歧义。
- **bot 路由**：假消息对象测过滤、引用上下文提取、待确认有效期、启动补扫、回执发送（均 mock）；LLM 用固定 JSON 的 mock。
- **手工冒烟**：`tests/` 下一个连真实 Discord 的脚本（与 `push_news.py` 同类），不进 pytest。

## 12. 需同步更新的文档

按项目规则，实现时同步更新：

- `docs/tech-spec.md`：模块树、配置表、systemd 部署形态表；技术决策记录新增"反馈用常驻服务而非 timer（事件驱动，调度仍由 timer 负责）"。
- `docs/plan.md`：本次决策与开发进度。
- `README.md`、`config.json.example`、`.env.example`。

## 13. 不在范围内

- 只给名字、需要联网检索的加源。
- Discord 以外平台（飞书等）的反馈。
- 修改提示词里的硬约束，或 GitHub/HN 提示词里固定的"关注领域"列表；偏好只通过注入段落与规则生效。
- GitHub Trending / HN 的单条项目屏蔽。
- 规则的自动过期与衰减，只支持手动 `remove` / `undo`。
- 多用户、多频道。
- 回写已存储的历史分数。
