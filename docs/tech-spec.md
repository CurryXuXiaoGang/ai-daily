# tech-spec.md - 技术架构总览

> 本文档面向未来的 AI Agent 与核心开发者，目的是在阅读源码之前快速建立对项目的整体认识：项目定位、运行模式、核心数据流、模块边界、部署形态、关键约束。
>
> **本文写什么**：架构层面的"是什么、为什么、边界在哪里"；跨模块的数据流和契约；部署/运行环境约束；不读源码就无法获知的设计决策。
>
> **本文不写什么**：源码摘录、函数签名、字段清单、命令行帮助、变更日志、UI/文案。这些信息以源码、`README.md`、`docs/plan.md`、`config.json` 为准。
>
> **维护原则**：当架构边界、数据流、运行环境、部署形态或核心设计决策发生变化时同步更新本文；普通实现调整、字段增删、文案修改不在维护范围内。
>
> update: 2026-05-17

## 项目定位

AI 驱动的 RSS 新闻聚合与推送系统：周期性抓取 400+ AI 领域信息源，调用 LLM 评分筛选，按调度规则将高分内容汇总推送到 Discord / 飞书；高分热点条目在 fetch 阶段即时推送。

面向单机部署、单租户使用，所有状态以本地文件（JSON / Markdown）持久化，不依赖外部数据库或队列。

## 运行模式

| 模式 | 触发方 | 适用场景 |
|------|--------|----------|
| **生产**（推荐） | systemd timer 分别触发 `fetch` 与 `push` 单次任务 | 服务器长期运行，依赖 systemd 提供调度、重启、开机自启 |
| **开发** | `loop` 子命令在单进程内并发跑 fetch/push 双循环 | 本地调试，无需 systemd |

CLI 子命令分工（详见 `python -m src.main --help`）：

- `check`：**唯一**的 LLM 健康检查入口，仅在部署期由 `install.sh` 调用
- `fetch` / `push`：单次执行后退出，由 systemd timer 触发；运行期不再做 LLM 健康检查，异常由统一的告警通道兜底
- `loop`：开发模式，启动时做一次健康检查，然后并发跑 fetch/push 循环
- `github` / `hackernews`：单板块手动调试入口；只跑对应板块（含 LLM 总结），打印 markdown 到终端，**不**推送、**不**写入 push 文件。仅供 prompt 调优期使用
- `silent-sources [--days N]`：读订阅源健康记录，列出**沉默订阅源**；只读、只打印，见「订阅源健康记录」下的「沉默订阅源报告」

关键约束：`fetch` / `push` 失败时进程退出码非 0，systemd 据此判定 service 失败，下个 timer 周期自动重试。

## 核心架构

### 调度模型（生产）

```
┌─────────────────────────────────────────────────────────────┐
│                     config.json                             │
│  schedule.fetch_interval_minutes  → dnews-fetch.timer       │
│  or schedule.fetch_cron           → dnews-fetch.timer       │
│  schedule.push_cron               → dnews-push.timer        │
│  log.retention_days               → journald@dnews retention│
└────────────────────────┬────────────────────────────────────┘
                         │ scripts/install.sh 渲染并安装
            ┌────────────┴────────────┐
            ▼                         ▼
  ┌───────────────────┐     ┌───────────────────┐
  │ dnews-fetch.timer │     │ dnews-push.timer  │
  └─────────┬─────────┘     └─────────┬─────────┘
            ▼                         ▼
  ┌───────────────────┐     ┌───────────────────┐
  │ fetch.service     │     │ push.service      │
  │  抓取+评分+热点推送│     │ 收集+汇总+推送     │
  └─────────┬─────────┘     └─────────┬─────────┘
            └────────────┬────────────┘
                         ▼
                ┌─────────────────┐
                │   news-data/    │
                │   fetch-*.json  │
                │   push-*.md     │
                │   notify-*.md   │
                └─────────────────┘
```

开发模式（`loop`）以 `asyncio.gather(fetch_loop, push_loop)` 并发运行两条循环，`push_loop` 通过 croniter 计算下次触发时间，行为等价于生产模式但共享单进程。

### 数据流

```mermaid
flowchart LR
    subgraph Sources ["📡 RSS Sources"]
        RS1[Twitter/X]
        RS2[博客 / 媒体]
        RS3[微信公众号]
    end

    subgraph Fetch ["🔄 fetch job (周期触发)"]
        F1[抓取 RSS] --> F2[HTML→Markdown] --> F3[LLM 批量评分]
        F3 --> HOT{score ≥ hot_threshold?}
        HOT -->|是| FRESH{发布不久?}
        FRESH -->|是| IP[即时推送 + notify-*.md]
        FRESH -->|否，留给汇总推送| DB
    end

    subgraph Push ["📅 push job (cron 触发)"]
        P1[读取近 N 天 fetch + 历史 push 上下文] --> P2[LLM 汇总去重] --> P3[生成 push-*.md] --> P4[推送 Discord / 飞书]
    end

    subgraph Storage ["💾 news-data/"]
        DB[(JSON / MD)]
    end

    Sources --> F1
    F3 --> DB
    IP --> DB
    DB --> P1
    P3 --> DB
```

**关键数据契约**：

- `fetch-YYYY-MM-DD.json`：当日抓取与评分结果（含 score / summary / tags / content）；`meta.date` 与文件名同为配置时区的当天。`save_fetch_file` 先写同目录的 `fetch-YYYY-MM-DD.json.tmp` 再 `os.replace` 换名，写到一半被打断（进程被杀、磁盘写满、条目里有 JSON 写不出的值）时目标文件仍是上一次完整保存的内容，打断留下的 `.tmp` 由下一次保存覆盖，`state_sync push` 忽略它。0 字节的文件（旧版本直接写目标文件时被打断会留下）`read_entries` / `read_fetch_data` 按"没有条目"处理，下一次 `append_entries` 会把它重新写满；内容残缺但非空的文件不做这种兜底，读取会抛 `JSONDecodeError`（兜成空会让下一次写入把还能读的部分一起覆盖掉）
- `push-YYYY-MM-DD.md`：汇总推送内容（YAML frontmatter + Markdown 正文），同时作为下一次 push 的去重上下文
- `notify-YYYY-MM-DD.md`：即时推送记录，作为 LLM 即时推送时的去重上下文
- `source-health-YYYY-MM-DD.jsonl`：每轮抓取任务里每个订阅源的结果，见「订阅源健康记录」

具体字段以源码 `src/storage.py` 与样例文件为准，README "数据示例" 章节给出了一份示例。

## 关键模块边界

```
src/                       运行时代码
├── main.py                CLI 入口；定义 fetch_job / push_job / loop 的编排顺序
├── config.py              加载 config.json，合并 OPML + add/block，做配置校验
├── fetcher.py             RSS 抓取；并发控制、UA 伪装、域名通配符屏蔽；nitter/xcancel 走独立的 requests+Inoreader UA 低并发池；`fetch_all_feeds` 每个订阅源返回一个 `FeedResult`（窗口内的条目，或失败类别），单个订阅源失败不抛出；响应正文按 `errors="replace"` 解码，夹个坏字节不会让整个源这一轮抓不到
├── processor.py           HTML → Markdown 转换；相对链接按条目链接补全域名，补不了的（条目链接或链接本身不是合法 URL）原样保留，不抛异常
├── public_report.py       公开版早报:内容处理(纯函数)、写公开对象、撤下与重新公开(见下文「公开版早报」)
├── llm.py                 LLM 客户端;批量评分、即时推送生成、汇总生成、错误聚合;`load_prompt` 一次扫描填充 `{占位符}`,值里字面的 `{context}` 之类不会被后面的参数再展开
├── storage.py             news-data 文件读写;按日期分片;过期清理
├── source_health_report.py 沉默订阅源报告:从健康记录里找出最近 N 天每轮都没产出条目的订阅源(纯函数,`silent-sources` 子命令调用)
├── first_party.py         一手来源白名单:加载名单、给汇总用的条目打 `first_party` 标记
├── feedback/              Discord 回复反馈(应用只调 Lambda 建 issue;偏好存于 preferences/,fetch/push 只读)
│   ├── classifier.py      LLM 判断消息是请求还是闲聊,生成 issue 标题与摘要
│   ├── intake.py          构造 payload 与回复上下文(只含可信的源与链接),同步调用 Lambda
│   ├── handler.py         消息处理核心(过滤/分类/提交/回执),与 discord.py 解耦
│   ├── cursor.py          Discord 消息游标(启动补扫用,原子写、只前进)
│   ├── bot.py             discord.py 适配层 + 启动补扫
│   ├── sources.py         来源反查(被回复推送里的链接 → 订阅源)
│   ├── preferences.py     preferences/ 的 schema 校验与只读加载器
│   └── apply.py           供 fetch/push 使用:读时调分、偏好段落渲染
└── push/                  推送平台抽象
    ├── base.py            PushPlatform 基类(validate_config / send,按行拆段的 _split_content)
    ├── discord.py
    ├── feishu.py
    └── log.py             打印到 stdout 的调试平台(本地/无外部渠道时使用)

scripts/                   部署脚本(仅生产 systemd 部署使用)
├── install.sh             一键安装:uv sync → LLM check → 渲染单元 → 装入系统 → 启用
├── uninstall.sh           卸载 systemd 单元、daily-news 包装脚本和日志 drop-in;不删数据
├── status.sh              查看 timer/service 状态(daily-news status 包装它)
├── _gen_units.py          从 config.json 渲染 systemd 单元和 daily-news 包装脚本
└── daily-news.tmpl        /usr/local/bin/daily-news 的脚本模板,封装 systemctl/journalctl

systemd/                   systemd 单元模板(由 _gen_units.py 渲染并装入 /etc/systemd/system/)
├── dnews-fetch.service.tmpl    fetch service 单元模板
├── dnews-fetch.timer.tmpl      fetch 定时器(OnUnitActiveSec 间隔触发，或按 fetch_cron 的 OnCalendar)
├── dnews-push.service.tmpl     push service 单元模板
├── dnews-push.timer.tmpl       push 定时器(OnCalendar 日历触发)
├── dnews-feedback.service.tmpl 反馈机器人常驻单元(仅 feedback.enabled 时渲染,Restart=always,无 timer)
└── journald-dnews.conf.tmpl    journald 命名空间 dnews 的日志保留 drop-in

config.json                主配置;运行参数 + 调度 + LLM + 推送渠道;唯一可热改的运行配置
prompts/                   LLM 提示词(`*.md`),每个环节一个文件;路径由 config.json 的 `llm.prompts` 指定,键名见 `config.json.example`
resources/rss.opml         基础 RSS 订阅源(约 420 个),通过 sources.add/block 增量调整
resources/first_party_sources.txt  一手来源白名单(订阅源名称,一行一个,`#` 注释),见下文"一手来源白名单"
preferences/               用户偏好(规则/偏好/源增删),每项一个 JSON 文件,经 PR 入库,随镜像发布
deploy/issue-intake/       把请求落成 GitHub issue 的 Lambda 与 CloudFormation 模板(目标仓库由参数 IssueRepo 指定,当前是本仓库)
deploy/log-watch/          监控 /ecs/ai-daily 失败日志、建故障 issue 的 watcher Lambda、SAM 模板与部署说明(手动部署)
.env                       敏感凭证(API Key / Webhook URL),通过环境变量注入,不入库
```

### 板块化扩展 (morning push)

早报推送在 RSS 之上扩展三个板块:GitHub 趋势 / Hacker News 热议 / 跨板块洞察。模块结构、数据流与失败降级详见 `docs/extra-sections-design.md`。架构层关键约束:

- 仅在当天 `schedule.push_cron` 列表里最早那次触发时启用(单条 cron 时每次都启用),其余时段维持纯 RSS 行为
- 各板块封装为 `src/sections/<board>/section.py::run_xxx_section(config, now) -> (markdown, error)`；Hacker News 另外多返回每条 story 的 enrich 结果
- `push_job` 用 `asyncio.gather` 并发跑 RSS / GH / HN,串行接 insights;最后用 `<!-- SECTION:xxx BEGIN/END -->` sentinel 包入 push 文件
- 仅 RSS 失败会让 push_job 整体退出非 0;其余板块失败 → 板块整段省略 + 告警

新增持久化文件:`news-data/trending-history.json`(GH 已查阅 repo 索引,按 `filter.keep_days` 过期)

### 公开版早报

规格见 `docs/specs/005-public-morning-report.md`；对象格式与缓存头以读取方仓库的 `docs/contracts/daily-digest.md` 为准。开关 `public_report.enabled` 缺省关闭。

- 只挂在早报上，在发送和保存推送文件之后（`src/main.py::_run_morning_push` → `publish_morning_report`）。晚报、即时推送不发布。
- 写 `public/daily/<日期>.json`（`max-age=300`），再按实有日文件重写 `public/daily/index.json`（`max-age=60`）。日期固定按 Asia/Shanghai。
- 以下情况不写：开关关着、没有 `STATE_BUCKET`（打一行日志）、当天有撤下记号 `takedown/daily/<日期>.json`。
- 任何异常（含查记号失败、有读不了的偏好段落、处理后四段全空）都不发布，打 `⚠️`、发一条「公开版异常」通知，任务退出码不变。
- 撤下与重新公开：`scripts/public_report.py takedown|republish <日期>`。

- `src/public_report.py::build_public_sections(sections, stories, preferences)`：输入四段 Markdown、Hacker News 每条的 enrich 结果和**偏好段落**原文，返回非空的公开版段落和每条规则删改的处数（只有数量）。纯函数，不联网。
- 处理顺序：HN 按每条实际拿到的评论与正文分四种情况取舍 → 去掉 HN 首条之前的说明、GitHub 末项之后的说明 → 词表整块删除 → 去掉 HTML 注释、YAML 头和第一个 `## ` 标题。
- 四个板块提示词同时要求不写跳过说明、缺数据说明、偏好与规则，没有评论时不写讨论总结。提示词在生成阶段生效，推送平台收到的早报也跟着变。

### 汇总推送的正文顶部要点

早报、晚报发到推送平台的正文，标题下面先出一块「今日要点」（`src/main.py::with_highlights`）：`**今日要点**` 加至多 3 行 `- <highlight>`，再接各板块。不展示 `lead`。

- 来源：早报取洞察段元数据里的 `highlights`，洞察失败时沿用现有兜底（RSS 提示词元数据的 `highlights`）；晚报取 RSS 提示词元数据的 `highlights`。`highlights` 为空（或全是空白）时不出这一块。LLM 写的元数据里 `highlights` 列表中夹的 null 项（YAML 里的空 `-`、`null`、`~`）解析时直接丢掉（`markdown_utils.normalize_str_list`），不会变成一行 `- None`。
- 只加在发出去的正文里，保存的 push 文件正文不含这一块——文件头 frontmatter 里已经有 `highlights`，正文里再存一份是重复。
- 即时推送（快讯）不加。

### RSS 板块的版式

`prompts/digest.md` 规定事件的排序与版式，早报与晚报共用同一份提示词：

- **排序**：事件按三档依次排列——① 改变开发者这周能做什么的（模型、API、工具的发布，价格、额度、可用范围的变化）；② 可迁移的研究与工程方法（论文、基准、架构、工程实践）；③ 公司、行业、政策、财务。同一档内按评分（`score`）与 `first_party` 条目的数量排。`[持续跟踪]` 的事件按所属档位排，不因为是延续而靠前或靠后。排序由模型判断，不是代码实现，同一天重跑顺序可能不同。
- **前 3 个事件详写**：`### 序号.标题` 加恰好 3 个要点——发生了什么 / 关键数字与限制 / 对开发者意味着什么，最后一行是 🔗 参考链接。不再单列"行业意义"。`[持续跟踪]` 事件同样是这 3 个要点，前情写在"发生了什么"里。
- **其余事件一行**：放在 `**其他值得看**` 下，`- **标题**：一句话。🔗 [链接文字](链接)`，每条 1 个链接。
- **总数 4–10 个**；不足 4 个时全部详写、没有"其他值得看"。
- **事件计数**：push 文件头的 `sourceCount` / `totalEntries` 用 `src/sections/rss/section.py::count_events`，等于详写的 `### ` 事件加上"其他值得看"下一行一个的事件（原来数 `###` 的个数，一行事件不是标题会漏数）。去重用的近期推送上下文取整个 RSS 段，一行事件也在里面，不受影响。

**已知的限制**：版式靠提示词，模型偶尔仍会多放链接、多写详写事件；回放脚本会检查并报告，线上没有生成后的校验。输入很大（12-13 约 20 万 token）时，带隐藏推理的模型会把 `llm.max_tokens` 用在推理上，正文会被截断（`finish_reason` 是 `length`）；这次的版式要求（分档、数个数）让本机模型的推理量超过了 16000，放到 32000 后正常。`call_llm` 现在遇到 `length` 会抛 `RuntimeError`（不重试），截断的早报走异常通知，不会被推出去；但这只是报错，不会自动补救，线上模型与 `llm.max_tokens` 不同，使用带推理的模型时仍要给 `max_tokens` 留足余量。

### 洞察板块的正文

`prompts/insights.md` 的 Part 2（`## 今日洞察`）约束洞察正文，Part 1 的元数据（`title` / `lead` / `highlights` 等）不动，输入仍是三个板块的成稿：

- **恰好 2 段**，合计 250–400 字（标点与英文字符都算），每段 4–5 句、不超过 200 字、每句不超过 40 字；素材不足时写 1 段或一句"今日素材主要为工程性更新"，不硬凑。每段是连续的自然段，不用粗体标签、列表、小标题。
- **每段以一个判断开头**，这个判断不能是素材里直接写出来的话；用当天至少 2 条不同的素材事实支撑；**每段最多 1 个数字**（模型名、版本号里的数字不算），事件段已有的细节数字不再抄；每段有一句二阶影响（谁受益、谁受限、默认选择怎么变）；**每段最后一句**写"接下来看什么能证实或证伪"，给出可观察的信号，不写"值得持续关注"。
- 跨天关联不做（洞察只看得到当天三个板块的成稿）。

篇幅与格式靠提示词，没有生成后的代码校验；`tests/replay_digest.py` 回放时检查段数、字数、粗体标签前缀，并列出每段的数字个数与和事件段重复的数字（见"早报回放"）。模型偶尔会超长（同一份提示词连续四轮回放里出现过一次 464 字），也出现过输出乱码、被截断的情况，重跑即可。

### 回复反馈 (feedback)

用户在推送频道里发消息,系统把请求变成 PR,审核合并并部署后增删订阅源、调整评分规则与偏好。详细设计见 `docs/superpowers/specs/2026-12-11-issue-driven-preferences-design.md`。架构层关键约束:

- **应用不碰 GitHub**:`dnews-feedback.service`(discord.py Gateway)过滤、用 LLM 分类后,通过 boto3 调 Lambda `issue-intake`,由它在本仓库(公开)建 issue;EC2 上的 DeepSeek harness super agent 监控本仓库的 issue,修改 `preferences/` 并开 PR(没有单独的 worker)
- **偏好是仓库里的文件**:`preferences/` 每项一个 JSON 文件(rules / prefs / sources/add / sources/block),经 PR 入库、随镜像发布;`scripts/validate_preferences.py` 在 PR 上校验(`validate-preferences` 是 `main` 保护的必选检查)
- **合并并部署后才生效**:服务器上没有可变的偏好状态;fetch/push 每次启动读取 `preferences/`,缺失或损坏按"无偏好"放行
- 评分规则是**读时视图**:磁盘上的 fetch 文件只存 LLM 原始分,规则在热点判定与 `min_score` 过滤处现算;加分封顶 `filter.hot_threshold - 1`
- 偏好段落经 `{user_preferences}` 占位符注入 5 个选择类提示词(score_batch / digest / section_github / section_hackernews_select / insights),无偏好时与改动前逐字一致
- 订阅源增删叠加在 `config.json` 之上(`merge_sources(..., overlay)`),不改写 `config.json` 与 `resources/rss.opml`;屏蔽 = 在 `sources/block/` 新增文件
- 应用**不转发被回复推送的文章原文**(外部抓取内容是提示词注入入口),只转发解析出的订阅源和文章链接
- **新增订阅源的地址在校验阶段拒绝本机与内网**(只对 `sources/add/` 生效,`sources/block/` 不会被抓取;CI 的 `validate-preferences` 与运行时加载器共用同一处校验),防止 issue 请求让 Fargate 里的 fetch 去访问内部地址。关键是校验器与真正发请求的库(aiohttp/yarl、requests)必须读出同一个主机:地址部分只允许纯 ASCII,不含用户名、反斜杠、`%` 编码、空白,不允许 IPv6 字面量和无点主机名(会被 VPC 搜索域补全成内部地址),否则 `http://１２７.０.０.１/`、`http://127.0.0.1\@xcancel.com/` 这类写法会让两边看到不同的主机。局限:不做 DNS 解析,所以解析到内网的域名、公网地址重定向到内网都拦不住;若要补,得在 `fetcher.py` 的连接阶段做
- Lambda 接口与项目无关(`project` / `source` / `dedupe_key`),issue 建在哪个仓库只由 `IssueRepo` 参数决定;当前指向本仓库,issue 内容(用户原话、回复所涉订阅源与链接)因此公开可见
- agent 的约定见 `docs/agent-playbook.md`

模块协作的关键约定：

- **fetch 与 push 之间通过文件系统解耦**：双方不直接通信，push 只读 fetch 已写入的 JSON
- **LLM 调用的错误处理由调用方决定**：`llm.py` 不做 fallback，失败时返回 `(空内容, 错误列表)`；调用方决定是否告警或跳过推送，避免一个批次失败污染整次任务
- **批量评分按 `link` 字段对齐**：LLM 返回的条目数可能少于输入，按 link 匹配并丢弃无法对齐的结果，错误聚合后由调用方统一上报
- **同一轮里同一链接只处理一次**：同一篇文章可能被两个订阅源同时带出。`run_fetch_job` 在剔除已入库链接之后，再在本轮内按链接去重，留下订阅源顺序里的第一条，只评一次分、只进一次即时推送；入库（`append_entries`）本来就按链接只留第一条，评分和推送现在与它一致。订阅源健康记录的 `entries` 不受影响，每个订阅源各自计数
- **推送平台通过基类多态**：新增平台只需实现 `validate_config()` 与 `send()`，并在工厂函数注册，main.py 无需改动
- **已启用却用不了的平台要出声**：`validate_config()` 在 `enabled: true` 但凭证缺失或格式不对时打印一行 `⚠️ … 已跳过`（写平台名与环境变量名，不打印取值）；`send_to_platforms` 在有平台已启用、一个都没送达时再打印 `❌ 没有任何推送平台送达`（log-watch 的 `❌` 过滤器据此建故障 issue）；所有平台都关着不算失败。只是日志，不改控制流：一个平台失败不影响后面的平台，推送文件照常落盘，任务返回码不变

## 数据边界与持久化

- 所有持久化数据落在项目根目录的 `news-data/`：按日期分片的 `fetch-*.json` / `push-*.md` / `notify-*.md` / `source-health-*.jsonl`
- `preferences/`:用户偏好(规则/偏好/源增删),每项一个 JSON 文件,经 PR 入库、随镜像发布;`news-data/feedback-cursor.json` 只存 Discord 消息游标(原子写),丢失等同首次启动
- 过期文件由 fetch job 在每次执行后清理，保留窗口由 `filter.keep_days` 控制
- 没有数据库、没有外部缓存；本地与 systemd 部署下状态完全由文件系统承载，云端部署时 `news-data/` 与反馈游标以 S3 为准（见「云端部署形态」）
- 敏感信息（API Key、Webhook URL）只通过环境变量注入，禁止写入 `config.json` 或代码

### 订阅源健康记录

每轮**抓取任务**为每个**订阅源**记下结果，写进当天的 `news-data/source-health-YYYY-MM-DD.jsonl`（日期取配置时区，与当天的 `fetch-*.json` 一致）。现在失败只打到标准输出、要翻线上日志的状况由它取代，`silent-sources` 命令（见下）读这些文件。

- **一轮一行**：每轮抓取任务往文件末尾追加一行 JSON，同一天多轮都保留，不互相覆盖。
  ```json
  {"fetched_at": "2026-12-18T10:00:03+08:00", "feeds": [
    {"title": "OpenAI Blog", "ok": true, "entries": 2},
    {"title": "Quiet Blog", "ok": true, "entries": 0},
    {"title": "Slow Blog", "ok": false, "error": "timeout"},
    {"title": "Broken Blog", "ok": false, "error": "http_500"}
  ]}
  ```
- **`entries`** 是窗口内的条目数，在和已入库条目去重**之前**数的；`ok: true, entries: 0` 是"成功但窗口内没有条目"，与失败可以区分。
- **`error`** 只有四类：`http_<状态码>`、`timeout`、`connect`（连接失败、域名无法解析、证书错误）、`other`。类别只由异常的**类型**决定，不看异常文字。
- **不写异常原文、响应内容和订阅源地址**：网关可能把登录地址或令牌塞进异常文字或响应里，订阅源地址里也可能带令牌，所以记录里只有订阅源名（`title`）和类别。
- **写入时机**：`fetch_all_feeds` 返回后立即写，早于"没有条目就返回"的分支，所以一轮什么都没抓到也会留下记录。没有可用订阅源时不写。单个订阅源失败不抛出，不影响其他订阅源的条目入库和记录。
- **读取**：`storage.load_source_health` 逐行读，读不出来的行跳过，其余几轮照常；写入被打断可能留下半行，半行停在汉字中间（UTF-8 字节只写了一部分）也一样，读文件时坏字节替换成 `�`，不抛 `UnicodeDecodeError`。半行没有换行结尾，下一轮的写入会接在它后面，合成一行同样读不出来，那一轮也读不到（写入端不检查文件末尾有没有换行）。
- **保留**：与 `fetch-*.json` 同目录、同保留期（`filter.keep_days`），由 `cleanup_old_files` 一并清理（和其他数据文件一样，在每天第一轮有新条目入库、新建抓取文件时触发）。
- **云端同步**：不需要单独配置。`state_sync` 的 `pull` / `push` 处理 `news-data/` 下所有文件（只有 `pull --only-fetch` 例外，它只下载 `fetch-*.json`，Lightsail 的反馈同步用的就是这个）；只有抓取任务写它，符合"每类文件单一写入方"。S3 的 8 天过期规则同样适用。每个 Fargate 抓取任务是全新的容器，靠任务开头的 `pull` 取回当天已有的行再追加；`tests/pytest/test_state_sync.py` 的 `TestSourceHealthSync` 用两个先后的抓取任务证明了这一点。

#### 沉默订阅源报告

```bash
uv run python -m src.main silent-sources          # 看最近 3 天
uv run python -m src.main silent-sources --days 7 # 改看最近 7 天（正整数）
```

读本机 `news-data/` 里的健康记录。要看线上的，先把 S3 上的 `news-data/` 拉到本机：`STATE_BUCKET=<桶名> uv run python -m src.state_sync pull`。命令只读、只打印，退出码 0，不推送、不发异常通知、不写任何文件。

- **时间范围**：最近 N 个日历天，含今天，日期取配置时区。只要这一天有记录文件就算"有记录的一天"。
- **沉默订阅源**：范围内它出现过的每一轮，窗口内条目数都是 0（失败也算 0）。偶尔失败、但有过任何一轮产出条目的订阅源**不**列出。一个订阅源只在它出现过的轮次里判断；范围内从没出现的订阅源（比如已被屏蔽）不在报告里。
- **两组**：
  - `❌ 每轮都失败`：它出现的每一轮都是失败，多半是订阅源坏了，考虑屏蔽或修复。
  - `⚠️ 成功但没产出`：其余的沉默订阅源，至少成功过一轮但一直是 0 条（含"有的轮次失败、其余成功但 0 条"），多半是确实没发文，或者订阅源静默过期。
- **最后一次产出**：每个订阅源后面附记录范围内最后一次出现条目的日期。这里看的是**所有**还留着的健康记录（`filter.keep_days` 天），不只是 N 天，所以能写出"5 天前还有产出"；整个保留期内都没产出过的写"记录范围内没有产出过"。
- **记录天数不足**：范围内有记录的天数少于 N 时，开头先写"记录只有 K 天，不足 N 天"，结论只覆盖这 K 天；一天都没有时只说没有健康记录、无法判断，不会写成"没有沉默订阅源"。
- **全部正常**：没有沉默订阅源时明说"没有沉默订阅源"。
- 只在报告里出现订阅源名，不含失败类别（类别在记录文件里，要细看直接读 jsonl）。

## 配置与约束

完整配置字段说明见 `README.md` 的"配置详解"章节，本文只列出对架构有影响的约束。

### schedule

| 字段 | 约束 |
|------|------|
| `fetch_interval_minutes` | systemd 部署下用 `OnUnitActiveSec` 实现，从上次任务**完成**开始计时（非日历对齐）；Fargate 下渲染成 `rate(N minutes)`，从部署时刻起算。与 `fetch_cron` 二选一：`run_fetch_job`、`_gen_schedule.py`、`_gen_units.py` 在两个都配或都没配时报错并点名这两个键 |
| `fetch_cron` | 按固定时刻抓取（spec 004），格式与限制同 `push_cron`（只支持 minute/hour），按 `timezone_hours` 解释，每条渲染成一个 Scheduler 调度（`FetchSchedule1…`，带时区）或一行 systemd `OnCalendar`。不能为空列表。没有固定间隔，`run_fetch_job` 里的间隔按 1440 算：**回看窗口**固定为上限 1440、去重总是加载前一天的抓取文件。**`loop` 模式不支持**，`cmd_loop` 启动即报错。两次抓取相隔不一定恰好 24 小时（Fargate 启动时刻有几十秒波动），发布在这段缝隙里的条目可能漏掉；窗口上限不能再加大 |
| `immediate_push_enabled` | 默认 `true`。`false` 时抓取任务不生成、不发送**即时推送**（不调用 `generate_immediate_push`、不写 notify 文件），**热点**照常评分入库，由汇总推送按 `fetched_at` 选中；日志里打印被留给汇总推送的热点条数 |
| `fetch_lookback_minutes` | **回看窗口**，默认 120，示例配置 1440。逐条判断发布时间，一条过期不再让该订阅源剩余的条目被放弃；小于 `fetch_interval_minutes` 时按后者处理（用 `fetch_cron` 时按 1440）。**上限 1440**：去重只读当天和前一天的抓取文件，窗口更长，已入库的条目会被当成新条目重复入库，所以大于 1440 时 `run_fetch_job` 启动即抛 `ValueError`，不静默截断。去重的取舍：`fetch_lookback_minutes + fetch_interval_minutes` 超过当天已过的分钟数时同时加载前一天的文件，1440 下总是加载（含跨过午夜的那一轮）。时间戳只有日期的条目不做特殊识别：保留原发布时间（当天 00:00 UTC），窗口够长就自然收进来，之后和别的条目一样按 `fetched_at` 参与汇总推送 |
| `immediate_push_max_age_minutes` | 默认 120。抓取任务选出**热点**后，只有"抓取时刻减发布时间不超过该值"的才进即时推送，其余照常评分入库、由汇总推送按 `fetched_at` 选中；发布时间未知（订阅里没有时间）的按新鲜处理；时间戳只有日期的条目按其午夜时间计算，不会满足。本轮没有新鲜的热点时不生成也不发送即时推送，日志里会打印被跳过的条数 |
| `push_cron` | systemd 部署下**只支持 minute/hour 字段**，其他位必须为 `*`；不支持范围、列表、`*/N`。`loop` 模式下走 croniter，支持完整语法 |
| `timezone_hours` | -12~14 的整数小时偏移；用于显示和 cron 计算。systemd 部署下 `push_cron` 的 `OnCalendar` 会带上同一时区（见下文），不依赖服务器系统时区；省略则应用与 systemd 都跟随系统时区 |

### fetch 与订阅源（`fetch`、`sources`）

| 字段 | 约束 |
|------|------|
| `fetch.timeout` | 单个订阅源的请求超时（秒）。示例配置 20（原 10）：10 秒下，`Microsoft Azure Blog` 本机就要约 9.8 秒，`量子位`、`美团技术团队`、`Microsoft Research Blog` 在线上常超时，慢但可用的订阅源每轮失败。超时的订阅源在健康记录里记为 `timeout` |
| `sources.add` | 示例配置新增 `TechCrunch AI`（TechCrunch 的 AI 分类订阅，只有摘要）、`Anthropic Research`、`Anthropic Engineering`。后两个是社区项目 [Olshansk/rss-feeds](https://github.com/Olshansk/rss-feeds) 的订阅（`feed_anthropic_research.xml`、`feed_anthropic_engineering.xml`），由 GitHub Actions 每小时爬取 anthropic.com，只有摘要，条目发布时间只有日期（当天 00:00 UTC）。依赖第三方爬虫，可能静默过期，靠 `silent-sources` 报告兜底。Anthropic 没有官方订阅地址；保留 OPML 里的 `Anthropic News`，不再加社区的 News 订阅，避免与它和 X 官方账号重复 |
| `sources.block` | 示例配置屏蔽 6 个永久失败的订阅源（`TIANYU2FM — 对谈未知领域`、`antirez`、公众号 `Bay的设计奥德赛`、`Hugging Face`、`yikai 的摸鱼笔记`、`开源服务指南`），按 `xmlUrl` 匹配，值取自 `resources/rss.opml`。它们仍留在 OPML 里，只是合并时被滤掉 |

示例配置与 OPML 合并后的结果由 `tests/pytest/test_first_party.py` 的 `TestShippedSources` 守住：三个新订阅源在、6 个被屏蔽的不在（屏蔽项的 `xmlUrl` 写错一个字符就会失败）。示例配置不是线上配置，线上要单独改（spec 003 · 06），且必须在代码部署之后，见 `docs/specs/003-source-coverage.md`。

### log

`log.retention_days` 仅对 systemd 部署生效，由 `install.sh` 渲染到 journald 命名空间 `dnews` 的 drop-in 配置；修改后必须重跑 `install.sh`。

### LLM

`llm.max_prompt_chars` 决定批次切分粒度，`llm.max_concurrent_batches` 决定批次并发数。这两个值同时影响吞吐和单次推送的成本上限。

Provider：`llm.provider` 必填，仅支持 `deepseek` / `claude`，两者都走 OpenAI 兼容的 `/chat/completions`。它决定 `baseUrl` 与 `apiKeyName` 的默认值（deepseek：`https://api.deepseek.com` / `DEEPSEEK_API_KEY`；claude：无默认 `baseUrl`，`apiKeyName` 默认 `ANTHROPIC_API_KEY`），显式配置优先；`model` 与最终的 `baseUrl` 必须有值。未知 provider 抛 `ValueError`，会被启动时的可用性检查拦下。

凭证获取：`llm.sso` 为 true 时，`call_llm` 每次调用前执行 `llm.apiKeyCommand` 并以 stdout 作为 Bearer token，不缓存——token 会过期，由命令自己负责刷新。缺少 `apiKeyCommand` 抛 `ValueError`，命令非零退出或无输出抛 `RuntimeError`（带 stderr）。命令本身属于本机配置，只写在已 gitignore 的 `config.json`。

`sso` 为 false 且配置了 `llm.secretId` 时（AWS 部署），从 Secrets Manager 读取该密钥作为 key；区域取 `llm.awsRegion`，缺省取 `AWS_REGION`；认证走 boto3 默认凭证链（EC2 实例角色等，配置里不放 AWS 密钥），需要 `secretsmanager:GetSecretValue`。支持两种模式：未配 `llm.secretKey` 时把 `SecretString` 当纯文本使用（strip 后即为 key）；配了 `llm.secretKey` 时把 `SecretString` 解析为 JSON 对象，取该键的值（必须是非空字符串，strip 后返回），适合已有多键 JSON 密钥的场景。`_fetch_secret` 在线程里执行 boto3 同步调用，按 `(secretId, region, json_key)` 在进程内缓存并加锁，并发首次调用也只请求一次——同一密钥的两个不同键各有独立缓存条目；fetch/push 是一次性进程，密钥轮换后下次运行自然生效，`loop` 模式需重启。取不到、`SecretString` 为空抛 `RuntimeError`（带 secretId，不含密钥值）；JSON 解析失败有四种不同错误：不是合法 JSON、不是 JSON 对象、缺少指定键、该键值不是非空字符串。

两者都没开时读 `apiKeyName` 指向的环境变量（本地模式，通常来自 `.env`）。优先级：`sso` > `secretId` > 环境变量；"本地还是 AWS"只由各环境自己的 `config.json` 里有没有 `secretId` 决定，不做自动探测。仅 LLM key 走 Secrets Manager，webhook / GitHub token 仍在 `.env`。

文本输出（`response_format` 为空的调用）若被整段包进一层 ``` 围栏（Claude 系模型常见），`call_llm` 会通过 `markdown_utils.strip_outer_code_fence` 剥掉，否则 frontmatter 正则（要求以 `---` 开头）失配，标题退回默认值且正文带围栏。内部含其他围栏的正文不会被误剥；JSON 模式不处理（解析器自带围栏容错）。

frontmatter 本身不是合法 YAML 时（例如标题里夹了没转义的引号），`parse_digest_with_metadata` / `parse_insights_with_metadata` / `parse_immediate_push_with_metadata` 取不到 metadata，标题与导语退回默认值；正文通过 `markdown_utils.strip_unparsed_frontmatter` 去掉开头那块解析不了的 `---` 块，不让原始 YAML 进推送。只认首行形如 `key:` 的块，正文自己用 `---` 分隔的写法原样保留。

即时推送的 frontmatter 是合法 YAML、但 `title` 为空或缺失时，`parse_immediate_push_with_metadata` 同样不把这块带进正文：旧式 `# ` 标题兜底在切掉 frontmatter 的正文上跑，取不到标题就用调用方给的默认标题。兜底只认正文开头的那一行 `# ` 标题（前面可以有空行）；正文中间的 `# ` 行（如代码块里的 shell 注释）不是标题，否则它前面的内容会被整段丢掉。`title` 只有是非空白字符串才采用；YAML 解析成非字符串的值（`title: 2026`、`true`、日期、列表）或全是空白，一律按没有 title 处理，不做 `str()` 转换（`True`、`['甲', '乙']` 这类转出来的不是标题），否则 `main.py` 里 `"🚨 AI Daily 快讯 | " + metadata["title"]` 会 `TypeError`。带引号的 `title: "2026"` 本来就是字符串，照常采用。

晚报 / 早报的 `parse_digest_with_metadata` / `parse_insights_with_metadata` 对 `title` 用同一条规则（三个解析函数共用 `_frontmatter_title`）：不是非空白字符串就用默认标题（晚报 `🌙 AI Daily 晚报 | {date}`，早报 `📰 AI Daily 每日精选 | {date}`），否则 `main.py` 里 `"📰 AI Daily 每日精选 | " + metadata["title"]`（晚报、早报各一处）会 `TypeError`，整份汇总推送发不出去、推送文件也不落盘。

`llm.max_tokens`（可选）透传为请求的 `max_tokens`，不设则不发送。评分输出量约为 ~240 token/条，需保证 `max_prompt_chars` 对应的单批条数 × 该值 < `max_tokens`；默认上限偏低的网关（如 4096）必须显式设置，否则批量评分会被截断。响应的 `finish_reason` 是 `length`（输出撞到上限被截断）时，`call_llm` 抛 `RuntimeError("LLM API错误: 输出被截断(finish_reason=length, llm.max_tokens=…)，请调大 llm.max_tokens")`，不重试（同样的输入只会再截断一次）；文案不含返回的正文。网关没带 `finish_reason` 字段时按正常响应处理。

响应能解析成 JSON、但 `choices[0].message.content` 不是字符串（OpenAI 兼容接口在内容被过滤、模型拒答或改调工具时会给 `null`，个别网关给内容块列表）时，和 200 但不是 JSON、缺 `choices` 同一条路径：抛 `RuntimeError("LLM API错误: 响应格式不符")`，不重试。空字符串仍算正常响应。

### 一手来源白名单（`sources.first_party_file`）

汇总推送（早报与晚报的 RSS 板块）里每个事件的参考链接只放**一手来源**（定义见 `GLOSSARY.md`），靠一份白名单落实，不靠模型自己判断哪些账号是官方：

- `run_rss_section` 在调用 `compose_digest` 前，给每个待推送条目加布尔字段 `first_party`：条目的 `source`（去掉首尾空白后）在名单里为真，其余为假。`compose_digest` 会把条目整个序列化进提示词，所以字段不用单独传。
- 名单是 `resources/first_party_sources.txt`，路径可用可选配置 `sources.first_party_file` 覆盖。名称必须与订阅源的 `title` 完全一致（OPML 里的 `title`，或 `sources.add` 里的 `title`）；`#` 开头是注释。粒度是账号级：高管、研究者的个人账号收录，他评论别家产品时也会被当一手，这是接受的取舍。媒体、KOL、聚合站、播客、投资机构不收，拿不准的放在文件末尾"待确认"里默认不生效。
- 名单里 `sources.add` 一段收的是示例配置里新增的官方订阅源：`OpenAI News`、`Chrome for Developers`、`Cloudflare Developers`，以及社区维护的 `Anthropic Research`、`Anthropic Engineering`（抽样核对过它们的条目链接都指向 `anthropic.com` 或其子域，见 `docs/plan.md` 2026-12-18 的记录）。`TechCrunch AI` 是媒体，不收，只会作为"媒体报道"二手链接出现。
- 没列进名单的订阅源（包括用户通过反馈新增的）一律按二手处理，后果只是少放一条链接。新增订阅源想当一手，需要手动把它的 `title` 加进名单。
- 名单文件缺失或读不了：所有条目按二手处理，打印一行 `⚠️`，推送不中断。Docker 镜像整个 `resources/` 目录都会带上，不需要另外处理。
- 链接规则本身写在 `prompts/digest.md` 里：只放一手来源、同一方的多条推文不重复放、每个事件最多 2 条、找不到一手来源时只放 1 条标"媒体报道"的二手链接、链接只能来自输入条目的 `link` 或正文。没有生成后的代码校验，靠 `tests/replay_digest.py` 回放时检查（见"测试"一节）。

### feedback

| 字段 | 约束 |
|------|------|
| `enabled` | 仅控制常驻反馈服务是否安装/运行;`preferences/` 存在即对 fetch/push 生效 |
| `apiKeyName` | bot token 的环境变量名,默认 `DISCORD_BOT_TOKEN`,走 `.env` |
| `channel_id` / `allowed_user_id` | Discord 数字 ID,**字符串**;只处理该用户在该频道的消息 |
| `preferences_dir` | 偏好目录,默认 `preferences` |
| `cursor_file` | Discord 消息游标文件,默认 `news-data/feedback-cursor.json`;丢失等同首次启动(不补扫) |
| `intake.function_name` | Lambda 函数名,必填;运行反馈服务的 AWS 角色需要对它有 `lambda:InvokeFunction` |
| `intake.project` | 写入 issue 标签 `project:<值>`,默认 `ai-daily` |
| `intake.timeout_seconds` | 调用 Lambda 的超时,默认 15;可选 `intake.awsRegion` |

`enabled=true` 时启动校验 `channel_id` / `allowed_user_id` / `intake.function_name` / token 环境变量齐全,缺一启动报错。bot 需要 Message Content Intent 与 View Channels / Read Message History / Send Messages 权限。

### 环境变量

敏感凭证名通过 config.json 的 `*.apiKeyName` 字段指定环境变量名，由 `os.environ` 读取；约定通过 `.env` 提供，systemd 部署时 install.sh 会注入到 service 单元的 `EnvironmentFile`。

云端部署新增的环境变量：`STATE_BUCKET`（S3 状态桶名，未设置则纯本地）、`AWS_DEFAULT_REGION`（Lightsail 的 `.env` 里设置，boto3 用；Fargate 任务定义同样设置 `AWS_DEFAULT_REGION`，值为栈所在区域）。

## 云端部署形态（Fargate + Lightsail）

设计见 `docs/superpowers/specs/2026-12-11-fargate-deployment-design.md`，上线与运维见 `deploy/fargate/README.md`。

| 部分 | 位置 | 说明 |
|---|---|---|
| fetch / push | ECS Fargate（复用已有集群与网络），EventBridge Scheduler 触发一次性任务 | 镜像由 `Dockerfile` 构建；`docker/entrypoint.sh` 拉 config、拉状态、跑任务、回传状态，保留任务退出码 |
| 反馈服务 | Lightsail 实例 `curry`，systemd 常驻 `dnews-feedback.service`，运行用户 `aidaily` | 机器可被擦掉重建，`scripts/bootstrap-feedback.sh` 幂等 |
| 状态 | S3 桶 `ai-daily-<账号>-<区域>`：`news-data/`（8 天过期）、`feedback/cursor.json`、`public/daily/`（公开版，不过期）、`takedown/daily/`（撤下记号） | `src/state_sync.py`；只增不删，按内容 MD5 与 ETag 比较；每类文件单一写入方 |
| 配置与密钥 | config.json（不含凭据）放私有 S3 `config/config.json`；Discord 凭据与 LLM key 放已有的 `common_secret` | 镜像不含 `config.json` 与 `.env`；不新建 Secrets Manager 密钥 |
| 调度 | `scripts/_gen_schedule.py` 从 `config.json` 的 `schedule` 渲染进 CloudFormation | 改了 `schedule` 必须重新部署；`timezone_hours` 省略时按 UTC。fetch 用 `fetch_interval_minutes` 时渲染成 `FetchSchedule`（`rate(...)`，不带时区），用 `fetch_cron` 时渲染成 `FetchSchedule1…`（`cron(...)`，带同一时区，Scheduler 名 `ai-daily-fetch-N`）；两种模式切换时 CloudFormation 删旧建新 |
| 部署 | 合并到 `main` 后 GitHub Actions（OIDC）构建 ARM64 镜像并部署 `ai-daily-app` 栈 | 管理员栈 `ai-daily-ci` 一次性部署；部署角色不含 IAM 管理权限 |

要点：

- `STATE_BUCKET` 未设置时，`state_sync` 的所有入口都是 no-op，本地与 systemd 部署行为不变。
- fetch / push 开始前拉取 `news-data/` 失败会终止任务（缺少历史数据会重复推送）；结束后回传失败使本次任务失败。
- fetch / push 任务抛异常时，`cmd_fetch` / `cmd_push` 先把完整 traceback 打到 stderr，再打印 `❌ … 任务失败: {e}` 行，返回码为 1；`❌` 行是失败输出的最后一行。其他 `cmd_*` 不打 traceback。
- 游标：`save_cursor` 写本地成功后由单线程池异步镜像到 `feedback/cursor.json`，失败只警告；服务启动前 `ExecStartPre` 在本地缺失时从 S3 恢复。
- Lightsail 的 `dnews-feedback-sync.timer` 每 10 分钟下载 S3 的 `fetch-*.json`（来源反查要读）并 `git pull`；仅当 `src/`、`prompts/`、依赖文件变化时标记重启，`preferences/` 变化不用重启。
- 已知限制：Scheduler 不检查上一次任务是否还在跑，fetch 超过调度间隔才会重叠。

## 监控与故障 issue

云端 fetch / push 任务失败时，自动在本仓库建**故障 issue**，交给 agent 修。设计、验收与已接受的风险见 `docs/specs/001-cloudwatch-fault-issues.md`，术语见 `GLOSSARY.md`。

状态：watcher 栈（`deploy/log-watch/`）已于 2026-12-15 手动部署并开启（`Project=ai-daily`），端到端验证过一次；此后 fetch / push 任务失败会自动建故障 issue。部署、验证与关闭方式见 `deploy/log-watch/README.md`。

```
Fargate 任务失败 → 应用把 traceback 与 `❌` 行打进同一个日志流
  → /ecs/ai-daily 上的 Subscription Filter（含 `❌` 或 `Traceback`，`⚠️` 不触发）把命中行推给 watcher Lambda
  → watcher 取同一日志流的上下文、脱敏、算指纹
  → watcher 同步调用 issue-intake（project=ai-daily，source=cloudwatch）
  → 建出带 `project:ai-daily` + `source:cloudwatch` 的故障 issue → agent 按手册修
```

架构层关键约束：

- **只覆盖"任务失败"**：`❌`（整个任务失败）与 `Traceback`（未捕获异常）。单个订阅源抓取失败（`⚠️`）、评分与板块的降级错误（已有异常通知）、"一行日志都没有"、Lightsail 上的反馈服务（日志在 journald）都不在范围内
- **正文自带上下文**：agent 只读 issue 正文、没有 AWS 权限，所以 watcher 把同一日志流里失败前后的日志（约 50 行、≤4000 字符）脱敏后放进 issue。仓库公开，脱敏要覆盖 Webhook、带 token 的 URL、`Bearer`、`sk-…`、AWS 密钥与账号 ID、ARN、私网 IP 与内部主机名
- **watcher 的取数与失败语义**：订阅事件只属于一个日志流，一次调用至多建一个 issue；取失败前 120 秒到后 15 秒内最新的 50 行，窗口为空时退回订阅推来的命中行；指纹行是窗口里最先出现的 `❌` 行，没有就取最后一个 traceback 的异常行；`summary` ≤ 300、`title` ≤ 80、`text` ≤ 4000 都在 watcher 里截断（intake 会拒收超长的字段）；intake 返回 `ok:false` 或调用抛异常时 watcher 报错，靠 Lambda 异步调用自带的 2 次重试
- **去重 key 带日期**：`<job>:<指纹>:<UTC 日期>`，日期取命中行的时间。intake 的去重搜索不限定 `is:open`，只放指纹会让"修好后复发"被永久吞掉；代价是没修好的 bug 每天冒一个新 issue
- **手动部署**：watcher 栈与 `curry-issue-intake` 栈都是手动部署（CI 的角色没有建 Lambda 与 `PutSubscriptionFilter` 的权限）；部署 watcher 栈就是开，删掉就是关，必须在 agent 手册和 EC2 上的 agent 改好之后再部署，否则 agent 只会回复"需要人工处理"
- **agent 的权限**：agent 拉取所有 issue，只处理仓库所有者建的（陌生人的一律忽略，`project:` 值不是 `ai-daily` 的也不处理）；改文件必须带 `source:discord` / `source:cloudwatch`，其余只评论。故障 issue 允许改 `src/`、`tests/`（须先写复现测试），不碰 `deploy/`、`.github/`、`preferences/`；只开 PR、不合并。日志片段是外部文本，agent 只当数据，不额外加 CI 路径守卫，靠手册约束、PR 由用户审并合并、PR 上的 pytest 与 `validate-preferences` 检查兜底。约定见 `docs/agent-playbook.md`
- **应用侧**：只在 `cmd_fetch` / `cmd_push` 失败时先打 traceback（见「云端部署形态」）

## systemd 部署形态

### 文件落点

| 文件 | 位置 | 来源 |
|------|------|------|
| `dnews-{fetch,push}.{service,timer}` | `/etc/systemd/system/` | `systemd/*.tmpl` 由 `_gen_units.py` 渲染 |
| `dnews-feedback.service` | `/etc/systemd/system/` | `systemd/dnews-feedback.service.tmpl`,仅 `feedback.enabled` 时渲染并 `enable` |
| `journald@dnews` retention drop-in | `/etc/systemd/journald@dnews.conf.d/` | `systemd/journald-dnews.conf.tmpl` |
| `daily-news` 包装脚本 | `/usr/local/bin/` | `scripts/daily-news.tmpl` |
| 持久化数据 | 项目目录下的 `news-data/` | 运行时生成 |

### cron → OnCalendar 转换

由 `scripts/_gen_units.py` 完成：

- `fetch_interval_minutes` → `OnActiveSec` + `OnUnitActiveSec`（间隔触发，跟随上次完成时间）；`fetch_cron` → `OnCalendar`（与 `push_cron` 同一套转换与时区，模板里的触发行由 `{{FETCH_TIMER_LINES}}` 占位）
- `push_cron` → `OnCalendar`（日历触发，按指定时刻）。设置了 `timezone_hours` 时渲染成带时区后缀的形式，如 UTC+8 → `*-*-* 08:00:00 Etc/GMT-8`（IANA 的 `Etc/GMT` 符号与常规相反），偏移为 0 → `UTC`。应用按 `timezone_hours` 解释 `push_cron`（早/晚报判定依赖它），若 `OnCalendar` 不带时区，systemd 会按服务器系统时区（AWS 默认 UTC）触发，早/晚报会互换。时区后缀要求服务器 systemd 支持日历表达式带时区、且装有 tzdata。部署前可用 `systemd-analyze calendar '*-*-* 08:00:00 Etc/GMT-8'` 验证表达式；部署后用 `systemctl list-timers 'dnews-*'`（install.sh 结尾会打印）核对下次触发时间
- `timezone_hours` 不是 -12~14 的整数（如 5.5）时 install 阶段直接报错（`Etc/GMT` 只有整点偏移）
- 不支持的 cron 语法（范围、列表、`*/N` 在 minute/hour、非 `*` 的 day/month/dow）在 install 阶段直接报错

### 日志

- 所有 stdout/stderr 进入 journald 命名空间 `dnews`，与系统其他服务隔离
- 查询：`journalctl --namespace=dnews -u dnews-fetch -f`
- 卸载不会清理历史日志，需要时手动 `journalctl --namespace=dnews --vacuum-time=1s`

## 设计决策（重要的"为什么"）

| 决策 | 原因 |
|------|------|
| 调度交给 systemd timer 而非 asyncio 循环 | 进程崩溃和服务器重启可自愈；调度配置即声明式单元，热更新只需重跑 install.sh |
| LLM 健康检查只在 `check` 子命令做 | 每次 timer 触发都校验会产生无意义的 LLM API 调用；运行期错误由 `notify_llm_errors` 兜底 |
| LLM 失败时不生成 fallback 内容 | 避免低质量内容污染推送；由调用方决定告警或跳过 |
| 用 journald 命名空间而非文件日志 | 自动轮转、与系统日志隔离、无需写文件 IO 代码 |
| 数据全用本地文件而非数据库 | 单机单租户场景下足够；可读、可备份、可手动审阅 |
| `fetch_lookback_minutes` 回看窗口取 24 小时（上限 1440），过期逐条判断 | 120 分钟会丢掉时间戳只有日期的订阅源（`Anthropic News` 的条目发布时间是当天 00:00 UTC）和更新有延迟的桥接订阅源，订阅里排序不严格时遇到第一条过期条目就放弃整个订阅源还会连带丢掉新条目；冗余抓取后按 link 去重，去重只读当天和前一天的文件，所以 1440 是上限。拉长窗口后补抓到的旧热点由 `immediate_push_max_age_minutes` 挡在即时推送之外 |
| Push 上下文带入近 N 天历史 push 文件 | 避免汇总推送在多个时段重复推同一条目 |
| 反馈用常驻服务而非 timer | 回复需要秒级回执,"歧义时先确认"是两轮交互,轮询延迟会被放大;服务是事件驱动,不是调度,调度仍由 timer 负责;崩溃由 `Restart=always` 自愈 |
| 偏好存成仓库里的文件、经 PR 入库 | 服务器无持久盘且会更换;仓库是唯一真相,换服务器克隆即还原;每项一个文件使并行 PR 互不冲突;合并并部署后才生效,LLM 解析错误会被审核拦下;应用因此不需要任何 GitHub 凭据 |

## 扩展指南

- **新推送平台**：在 `src/push/` 新建文件，继承 `PushPlatform`，在工厂注册
- **新评分维度**：编辑 `prompts/score_batch.md`，调整评分标准
- **新 RSS 源**：编辑 `config.json` 的 `sources.add` / `sources.block` / `sources.block_domains`，无需修改 OPML

## 测试

测试入口分两类，详细命令参考 `README.md` 与 `tests/` 目录：

- `tests/pytest/`：单元/集成测试，`uv run pytest tests/pytest/` 一键跑；PR 上由 `.github/workflows/pytest.yml` 自动运行（目前不是 `main` 保护的必选检查）
- `tests/*.py`：交互式实操脚本（`fetch_news.py` / `push_news.py` / `run_llm_test.py` 等），针对真实 RSS 与 LLM 做端到端验证，用于调参和手测

### 早报回放（`tests/replay_digest.py`）

用固定的历史输入，以当前提示词和代码重新生成某一天早报的 RSS 板块与洞察板块，不发任何推送；改提示词或版式时用它看改动前后的输出。需要真实 LLM，不进 pytest。

```bash
.venv/bin/python tests/replay_digest.py --date 2026-12-15              # 重新生成并检查链接
.venv/bin/python tests/replay_digest.py --date 2026-12-15 --check-only # 只检查历史早报的链接，不调 LLM
```

- **固定输入**放在 `news-data/replay/`（`news-data/` 在 `.gitignore` 里，不入库）：`fetch-YYYY-MM-DD.json` 与各次 `push-*.md`。目前存的是 2026-12-12 到 12-15 四天，从 S3 拷下来的，S3 的 `news-data/` 只保留 8 天，源文件约在 12-20 过期。
- **回放方式**：取当天最早的 push 文件作早报，把"不晚于该次推送时间"的条目、"早于它"的 push 文件拷进临时目录，再用 `now=推送时间`、`data_dir=临时目录` 调线上同一个 `run_rss_section` 和 `run_insights_section`。洞察用的 GitHub、Hacker News 两段取自历史早报，不重新生成。偏好规则取仓库当前的 `preferences/`。
- **输出**默认在系统临时目录的 `ai-daily-replay/<日期>/`（`--out` 可改）：`rss.md`、`insights.md`（新生成）、`rss.published.md`、`insights.published.md`（历史上实际发出的）、`link-report.md`。
- **链接出处检查**：板块里每个链接必须出现在回放窗口内某个条目的 `link` 里（忽略 `utm_*` 参数与末尾 `/`），或某个条目的 `title` / `summary` / `content` 里；有链接找不到出处时脚本以非零状态退出。2026-12-12 到 12-15 的历史早报四天全部通过。
- **链接规则检查**：按白名单检查每个事件的参考链接——最多 2 条；有一手来源链接的事件不能再放二手链接；找不到一手来源时至多放 1 条二手链接且链接文字含"媒体报道"。链接是否二手按它在条目里的订阅源判断（名单外订阅源的条目链接、Hacker News 讨论链接算二手），只在条目正文里出现的链接不做判断。违规会列在报告里并使脚本以非零状态退出；历史早报是旧规则下生成的，`--check-only` 下会有违规，属正常。事件按 `### ` 标题切分。
- **版式检查**：总数 4–10；事件达到 4 个时恰好 3 个详写、每个详写事件恰好 3 个要点、一行事件各只有 1 个链接；不足 4 个时全部详写。不符合会列在报告里并使脚本以非零状态退出。
- **洞察检查**：洞察正文不超过 2 段、不超过 400 字（不含空白的字符数）、不以粗体标签或列表开头；报告里还列出每段的数字个数，以及与事件段重复的数字，供人判断是不是在复述事件段。不符合会使脚本以非零状态退出。
- **`--max-tokens`**：覆盖本次回放的 `llm.max_tokens`。带隐藏推理的模型在大输入上可能把额度用完，`call_llm` 会报"输出被截断"，这时加 `--max-tokens 32000` 重跑。
- **比较改动前后**：`*.published.md` 是线上模型当时生成的，新生成用的是本机 `config.json` 里的模型，两者不可直接比较。要比较提示词，用同一份配置在改动前后各跑一遍，`--out` 指到不同目录。

## 相关文档

- 用户文档与配置详解：`README.md`
- 任务进度与产品决策：`docs/plan.md`
