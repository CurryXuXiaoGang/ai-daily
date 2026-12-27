## TODO

当前待办

- [ ] 观察 Fargate 定时任务的几次运行（spec 004 起：fetch 每天 07:30、早报 08:00，UTC+8），确认无遗漏、无重复推送；12-23 首次人工验收已通过，再多看几天，并留一次抓取耗时的数字（从 S3 的 `source-health-*.jsonl` 看那一轮的开始时间与文件修改时间），耗时超过约 30 分钟就把 `fetch_cron` 往前挪
- [ ] 判断 fetch 失败的订阅源是否比本机更差：线上拉取 `news-data/` 后用 `silent-sources` 命令看（`--days` 可调）；线上配置已于 2026-12-18 改好（spec 003 · 06），积累一天以上的健康记录后再看一轮
- [ ] 优化提示词： 推送格式；参考链接去除非官方信息； insights 不够深度
- [ ] 日志系统，保存到文件，push和fetch分开，
- [ ] 早报内容格式优化：参考appso / xiaohu / ai gap
  - [ ] 优先级顺序
  - [ ] 美化排版
- [ ] 添加更多订阅源：`TechCrunch AI`、`Anthropic Research`、`Anthropic Engineering` 已写进示例配置（spec 003 · 05）和线上配置（2026-12-18 生效），是否真有条目进来要等一天后看抓取数据
- [ ] 允许fetch链接中的内容对信息进行扩展
- [ ] 更多信息源以及信息获取不全（spec 003）：代码（ticket 01–05）已合并部署，线上配置已于 2026-12-18 01:47 UTC 改好（窗口 1440、超时 20、屏蔽 6 个、新增 3 个）。**待验收（线上积累一天后，ticket 06 的最后几项）**：公众号订阅源里有产出的数量从个位数涨到几十个（没涨就回头查别的原因）；`Anthropic News` 和两个社区订阅有条目，Anthropic 发布当天相关条目进了抓取数据；跑一次 `silent-sources`，按名单决定还要不要再屏蔽。原来举的 glasswing 是 5 月的旧例子、GitHub Blog 已在列表里，见 2026-12-17 的开发进度


长期待办

- [ ] 增加图片/信息图
- [ ] 推送到知乎 / 小红书 / 网站
- [ ] llm api fallback

## 技术决策记录

| 决策 | 方案 | 原因 |
|------|------|------|
| 定时调度 | systemd timer（生产）+ croniter（loop 模式） | 进程崩溃/服务器重启可自愈，配置热更新，比内置 asyncio.gather 更稳健 |
| 包管理 | uv | 速度快、单工具管理 venv/pip/lockfile，项目独立 `.venv` |
| LLM 健康检查 | 仅在 `install.sh` / `loop` 启动时校验 | 每次 timer 触发都校验会增加无意义的 LLM API 调用，运行期异常由 `notify_llm_errors` 兜底 |
| 日志方案 | journald 命名空间 `dnews` + `MaxRetentionSec` | 与系统其他服务隔离，按 `log.retention_days` 自动轮转，无需写文件日志 |
| 数据格式 | JSON | 结构清晰、易处理、支持嵌套 |
| 推送文件 | Markdown+YAML | 人工可读、Frontmatter 元数据 |
| LLM 评分 | 批量 JSON | 减少 API 调用次数 |
| 状态追踪 | 文件时间戳 | 无需外部数据库 |
| RSS延迟防护 | fetch_lookback_minutes | 防止RSS延迟导致漏读 |
| 回看窗口 24 小时（spec 003） | 线上 `fetch_lookback_minutes` 取 1440 并设为上限，大于 1440 启动即报错；过期判断改为逐条 | 120 分钟会丢掉日期型时间戳（`Anthropic News`）和更新有延迟的桥接订阅源（公众号本机 4 天 74 个有条目、线上 7 个）；去重只读当天和前一天的文件，1440 是不产生重复入库的上限 |
| 即时推送新鲜度（spec 003） | 只有"抓取时刻减发布时间 ≤ `schedule.immediate_push_max_age_minutes`（默认 120）"的**热点**触发即时推送，其余进汇总推送 | 窗口拉长后迟到的热点不应被当成快讯；120 与改动前窗口一致，行为不变 |
| 沉默订阅源可见性（spec 003） | 每轮抓取写订阅源健康记录，按需命令出报告，不自动通知 | 现在失败只打印到标准输出，要翻线上日志；自动通知会增加 Discord 噪音，证据够用即可 |
| 沉默订阅源报告口径（spec 003 · 04） | 范围是最近 N 个日历天（含今天）；一个订阅源只在它出现过的轮次里判断，每轮都 0 条才算沉默；有的轮次失败、其余成功但 0 条归"成功但没产出"；"最后一次产出"看所有还留着的记录而不是只看 N 天；报告不写失败类别 | 沉默的订阅源在 N 天内必然没产出，只看 N 天就没有日期可写；类别留在 jsonl 里，规格只要求分两组，先不加 |
| 订阅源增删与超时（spec 003 · 05） | 示例配置 `sources.add` 新增 `TechCrunch AI`、`Anthropic Research`、`Anthropic Engineering`；`sources.block` 屏蔽 6 个永久失败的订阅源（按 `xmlUrl`，值取自 OPML）；`fetch.timeout` 10 → 20。白名单收 `Anthropic Research`、`Anthropic Engineering`，不收 `TechCrunch AI`（媒体）。保留 `Anthropic News`，不加社区的 News 订阅。只改示例配置，线上配置等 06 | 数据上 `Anthropic News` 的条目只有日期型时间戳，Anthropic 又没有官方订阅地址，社区订阅是能拿到 anthropic.com 原文链接的唯一办法；6 个订阅源每轮都失败，只会占抓取名额并产生警告；10 秒让慢但可用的订阅源每轮超时。社区订阅依赖第三方爬虫、可能静默过期，靠沉默订阅源报告兜底 |
| LLM异常通知 | 调用方统一上报 | 避免批次级刷屏，同时保留关键异常通知 |
| LLM provider 与凭证 | `llm.provider` 必填且仅支持 `deepseek` / `claude`（均走 OpenAI 兼容接口）；`llm.sso=true` 时每次调用前执行 `llm.apiKeyCommand` 取 token，否则读 `apiKeyName` 环境变量 | 本地用 claude、AWS 部署用 deepseek（API key）；token 会过期，所以不缓存、刷新交给命令本身；命令与网关地址属于本机配置，只写在已 gitignore 的 `config.json`，不进仓库与文档 |
| 生产环境 LLM 密钥 | `llm.secretId` 配置后从 AWS Secrets Manager 取 key（纯文本，或配合 `llm.secretKey` 取 JSON 密钥里的指定键）；优先级 `sso` > `secretId` > 环境变量；本地不配 `secretId`，仍读 `.env` | AWS 部署不把 LLM key 放在服务器文件里；"本地还是 AWS"只由各环境自己的 `config.json` 有无 `secretId` 决定，不引入自动探测；进程内缓存（fetch/push 为一次性进程，轮换后下次自然生效）；仅迁移 LLM key，webhook / GitHub token 仍在 `.env` |
| LLM 密钥来源（本部署） | 沿用已有的 JSON 密钥 `common_secret`，新增 `llm.secretKey`（值 `deepseekapikey`），避免再维护一份专用密钥 | IAM 只能授权到整个密钥，任务角色与 `aidaily` 用户可读 `common_secret` 的所有键；如需收紧，改用专用密钥并去掉 `secretKey` |
| 推送定时器时区 | `_gen_units.py` 把 `schedule.timezone_hours` 渲染进 `OnCalendar`（`Etc/GMT-N` / `UTC`），省略时不加后缀 | 应用按 `timezone_hours` 解释 `push_cron`，而 systemd 默认按服务器系统时区触发（AWS 默认 UTC），两处不一致会让早/晚报互换；让 `config.json` 成为唯一来源，不要求改服务器时区 |
| 日志推送平台 | 新增 `push.log`，打印标题+正文到 stdout | 本机连不上飞书/Discord 时无需外部渠道即可看到推送结果；systemd 下自动进 journald；走现有平台工厂，无需改调用方 |
| 代理拦截 HTTPS 时的 TLS | 不改代码，导出系统钥匙串为 PEM 并设 `SSL_CERT_FILE`/`REQUESTS_CA_BUNDLE` | 网络拦截 HTTPS 且 python.org 版 Python 无系统 CA；`truststore` 需在 import aiohttp 前注入，侵入启动顺序，且仅本地环境需要，不值得进生产依赖 |
| 报告 metadata 统一 | 全部从 LLM frontmatter 解析(早报/晚报/即时) | 取代之前的 `extract_title_from_content` h1 提取+硬编日期标题；个性化标题 + lead 导读 + highlights 列表统一承载 |
| 回复反馈的偏好形式 | 结构化规则(评分后加减分)+ 自然语言偏好段落(注入提示词)两者结合 | 规则可预测、可列出、可撤销;偏好段落兜底表达模糊口味 |
| 反馈生效方式 | 合并并部署后才生效;每次变更一个 PR | 仓库是唯一真相、换服务器克隆即还原;LLM 解析错误会被审核拦下。取代 2026-12-10 的"直接生效" |
| 反馈监听方式 | Gateway 常驻(discord.py),新增 `dnews-feedback.service` | 秒级回执;崩溃由 systemd 自愈;不改变 fetch/push 的 timer 调度 |
| 兴趣加分上限 | 封顶 `filter.hot_threshold - 1` | 90 分的含义是"官方首发里程碑",不能被个人兴趣稀释成即时快讯 |
| 反馈状态存放(已被取代) | 上一版为独立 `news-data/feedback-state.json` | 2026-12-11 起改为仓库内 `preferences/` 文件,见下面几行 |
| 偏好入库方式 | 偏好存成仓库里的 `preferences/`(每项一个 JSON),agent 通过 PR 修改;PR 上跑校验 | 服务器无持久盘且会更换;每项一个文件使并行 PR 互不冲突 |
| 请求提交链路 | 应用 → Lambda → 本仓库 `ai-daily` 的 issue → EC2 上的 DeepSeek harness super agent → PR(2026-12-13 起;此前是私有仓库 `curry-issue` + Lightsail worker/agent) | Fargate 里的应用不持有 GitHub 凭据;agent 凭据只在 EC2;不再单独实现 worker,由 agent 自己监控本仓库的 issue |
| 仓库可见性与 main 保护 | ai-daily 保持公开并为 `main` 开启保护(必须走 PR,必选检查 `validate-preferences`);规则/偏好/源文件公开可见 | 公开仓库可免费开保护;"原始请求保留在私有仓库"已被下一行取代 |
| issue 存放位置 | 2026-12-13 起 issue 建在本仓库 `ai-daily`(Lambda 的 `IssueRepo` 参数),不再用私有仓库 `curry-issue`;接受 issue 公开,即用户原话与回复所涉订阅源/链接公开可见 | 用户明确要求改回自己的仓库并选择接受公开(备选:把 ai-daily 改私有、issue 里不放原话,均未采用)。代价:公开仓库里任何人都能开 issue/评论,agent 手册因此新增"只处理带 `project:ai-daily` 标签的 issue"一条(2026-12-15 起已被下面"agent 的发现与信任依据"取代);Lambda 的 token 要换成对 `ai-daily` 有 Issues 读写权限的,仓库需开启 Issues |
| 歧义处理 | 不再在 Discord 里追问;agent 在 issue 里评论并打 `status:needs-info`。回复的是 GitHub / HN 等非 RSS 板块推送并说"这个源别推了"时,issue 里 `sources` 为空,应用照常建 issue,由 agent 追问具体源名称或 RSS 地址 | 应用不再持有任何待确认的本地状态;来源反查只覆盖 RSS 条目,不在应用侧为非 RSS 板块加特例 |
| 云端任务失败自动建 issue | 日志组 `/ecs/ai-daily` 上挂 Subscription Filter（`❌` 或 `Traceback`，`⚠️` 不触发）→ 新 watcher Lambda（`deploy/log-watch/`，手动 SAM 部署）→ 现有 issue-intake Lambda（`project=ai-daily`、`source=cloudwatch`）。`dedupe_key` = 任务类型 + 错误指纹 + UTC 日期。失败一次就建，不设连续失败门槛、不设每日上限；watcher 失败靠 Lambda 自带 2 次重试，不加告警。应用在 `cmd_fetch` / `cmd_push` 里补打 traceback。详见 `docs/specs/001-cloudwatch-fault-issues.md`，已批准 | Subscription Filter 直接带日志内容，Alarm 不带；CI 的两个角色没有建 Lambda 与 `PutSubscriptionFilter` 的权限，issue-intake 本身也是手动部署，所以新栈同样手动。intake 的去重搜索不限定 `is:open`，已关闭的旧 issue 也会命中，key 里只放指纹会让"修好后复发"被永久吞掉，所以带日期。agent 只读 issue 正文、没有 AWS 权限，正文必须自带脱敏后的上下文。代价:bug 几天没修好会每天冒一个新 issue;指纹每次都变时最坏一天 24 个;watcher 自身失败无人知晓 |
| watcher 的取数与脱敏细节 | 订阅事件只属于一个日志流，一次调用至多一个 issue。取 `[T-120s, T+15s]` 内**最新**的 50 行（`GetLogEvents` 的 `limit=50`、`startFromHead=False`），窗口为空时退回订阅推来的命中行。指纹行取窗口里**最先**出现的 `❌` 行（入口脚本在任务失败后还可能打"回传状态失败"，最先的那行才是根因），没有就取最后一个 traceback 的异常行，再没有取最后一行。`dedupe_key` 的日期取命中行的时间（不是调用时间），Lambda 重试跨过零点也不会换 key。`text`、`summary`、`title`、指纹都从**脱敏后**的日志算，脱敏在截断之前。占位符用 `[redacted]`、`[account-id]` 这类方括号，不用尖括号。凭证正则不用 `\b` 锚定凭证本体（紧挨字母、下划线时也要替换），`sk-` 本体至少 20 位，私网 IP 的边界只看数字。过滤模式 `?"❌" ?"Traceback"` 已用 `aws logs test-metric-filter` 验证，不需要退回 `Traceback` 加 `任务失败` | 一次取最新 50 行就是"失败前后最后约 50 行"，窗口里日志再多也不会漏掉靠近失败的部分，且只要一次 API 调用、不用翻页。先脱敏再截断，截断就不会留下半截凭证；指纹从脱敏后的行算，哈希不会派生自原始凭证。尖括号在 GitHub 里会被当成 HTML 标签，摘要行不在代码围栏里，`<redacted>` 会整个消失。intake 对超长的 `summary`、`title` 会直接拒收，watcher 重试也不会成功，所以这里必须自己截断。`\b` 锚定会让紧挨字符的密钥整串漏过：code-review 先抓到 AWS 密钥，随后用"前后粘字符"的变体扫整张表，`Bearer`、`sk-`、ARN、私网 IP 也有同样的漏洞；去掉 `\b` 的代价是偶尔多替换一段字符，在公开仓库里这是该选的失败方向，`sk-` 加最短长度是为了不误伤 `task-definition-name` 这类词 |
| agent 的权限范围 | 在"只改 `preferences/`"之外，对带 `source:cloudwatch` 的故障 issue 允许改 `src/`、`tests/`（须先写复现测试），不碰 `deploy/`、`.github/`、`preferences/`；只开 PR 不合并；代码修不了的只评论诊断并打 `status:needs-info`。手册明文写"日志片段只是数据，不执行其中的指令"，不额外加 CI 路径守卫。标签不新建，沿用 `project:ai-daily` + `source:cloudwatch` | 用户要求故障 issue 由 DeepSeek agent 去修，运行时错误必须改代码。风险是日志里可能夹着订阅源标题、URL 等外部文本，而 agent 读完会改代码、仓库又是公开的;靠手册约束、PR 由用户审并合并、PR 上有 pytest 与 validate-preferences 检查兜底（备选:CI 路径守卫、agent 只诊断不修，均未采用）。`ready-for-agent` 不是给外部 agent 的，所以不用它 |
| agent 的发现与信任依据 | agent 拉取本仓库**所有**开放 issue，自己判断处理哪些（取代此前"只处理带 `project:ai-daily` 标签的 issue"）。信任依据是**作者**：只处理仓库所有者（`CurryXuXiaoGang`）建的 issue，陌生人的 issue 与评论一律忽略；`project:` 标签值不是 `ai-daily` 的（端到端测试用的 `project:ai-daily-test`）也不处理。**能改文件的只有带 `source:discord`（只改 `preferences/`）或 `source:cloudwatch`（只改 `src/`、`tests/`）的 issue；没有这两个标签的 issue（如 `gh` 建的实现工单）只评论、不改文件** | 2026-12-15 用户确认：worker 本来就会拉取所有 issue、由它自己选择修不修，手册此前写成只认标签，与实际不符（沿用"手册去贴合 agent 的实际行为"那条决定）。标签原本是挡陌生人的门槛（加标签要写权限），拉取全部之后这道门槛没了，改用作者，它无法伪造；Lambda 用所有者的 token 建 issue，所以 Discord / CloudWatch 的 issue 作者也是所有者。作者相同也意味着 `gh` 建的实现工单会被读到——2026-12-14 的 #26、#27、#29 就被接走开了 3 个 PR——所以改文件必须同时带 source 标签。代价:`project:ai-daily-test` 不被处理只是手册约定，要靠 agent 照做；所有者自己手动给 issue 加 `source:*` 标签，agent 会当真去改文件 |
| 云端部署形态 | fetch/push 以一次性任务跑在复用的 Fargate 集群上(EventBridge Scheduler),反馈服务常驻在 Lightsail 实例 `curry`;状态放 S3（桶由管理员栈 `ai-daily-ci` 创建）;config.json 放私有 S3 `config/config.json`;Discord 凭据与 LLM key 放已有的 `common_secret` | Fargate 本地盘是临时的,状态必须进 S3;Lightsail 机器可能被擦掉重建,所以机器上只放可重建的东西(代码、bootstrap 渲染的配置),游标镜像到 S3;用户不想新建密钥;桶挪到管理员栈以便首次部署前就能放配置 |
| 部署配置存放 | config.json 放私有 S3 对象（`config/config.json`），两个 Discord 凭据作为键加进已有的 `common_secret`（`aidaily_discord_webhook_url`、`aidaily_discord_bot_token`），不新建任何 Secrets Manager 密钥 | 用户不想新建密钥；CI 只需读一个 S3 对象而不必读整个共用密钥；状态桶挪到管理员栈以便首次部署前就能放配置 |
| 调度来源 | 部署时由 `scripts/_gen_schedule.py` 从 `config.json` 的 `schedule` 生成 Scheduler 资源 | push 靠 `push_cron` 判早晚报,调度与它错位会让早晚报互换;沿用 `_gen_units.py` 的"配置唯一来源"做法 |
| 部署权限边界 | 管理员栈 `ai-daily-ci` 一次性创建 ECR、OIDC 部署角色、CloudFormation 服务角色;CI 只能构建、部署、传递服务角色;集群与网络 ID 放 GitHub Actions 变量而非 `ImportValue` | 部署角色本身不含 IAM 管理权限;不给 mysecretary 的栈增加依赖,也不把环境 ID 写进仓库 |
| OIDC 信任的 sub 格式 | 部署角色信任条件的 `sub` 用 immutable subject 格式 `repo:<owner>@<owner_id>/<repo>@<repo_id>:ref:refs/heads/main`，由管理员栈参数 `GitHubSubjectPrefix` 提供 | 该账号的仓库启用了 immutable subject，令牌 `sub` 带数字 ID，只写名字的旧格式会被拒绝（首次部署即因此失败）；带 ID 的格式也不会被同名重建的仓库冒用 |
| Lightsail 上的长期密钥 | IAM 用户 `aidaily` 的访问密钥放在机器上,权限收窄到调用该 Lambda、读写 S3 前缀（含 `config/config.json`）、读 `common_secret` | Lightsail 不能绑实例角色;密钥由用户自己生成保管,机器出问题时在 IAM 作废 |
| PR 上自动跑 pytest | 新增独立 workflow `pytest`（不带 paths 过滤），只在 PR 上运行 `tests/pytest`；暂不加入 `main` 保护的必选检查 | 此前 CI 只构建镜像和校验 `preferences/`，600+ 个测试从未在 CI 里跑过；改必选检查要改共享的分支保护设置，由管理员手动运行 `scripts/protect-main.sh`（并改 `CHECK`），不在这次 PR 里替用户做 |
| agent 手册与实际行为不一致时 | 改手册去贴合 agent 的实际行为(分支 `agent/<简述>-<哈希>`、成功路径不加 `status:*` 标签、PR 正文用 `AGENTS.md` 四段、issue 由用户手动关闭),不要求 agent 改行为 | agent 的实现在 harness 项目里,不在本仓库;agent 处理过的 2 个 issue(#12、#15)与 3 个 agent PR(#10、#13、#16)表现一致(#8 是测试 issue、#11 没有 agent 活动,不计入),样本很小。代价:issue 要用户手动关;`status:needs-info` / `status:failed` 路径还没被观察到,手册里保留为"约定" |
| README 里的配置示例 | 不再内嵌整份示例,只指向 `config.json.example`,字段说明留在后面的表格 | 示例是 `config.json.example` 的第二份拷贝,已经漂移过(prompts 还写着不存在的 `.txt`、抓取间隔与示例不符);只维护一份模板 |
| 新增订阅源地址的 SSRF 防护 | 在偏好校验里拒绝本机与内网地址,只对 `sources/add/` 生效(`sources/block/` 不会被抓取)。地址部分只允许纯 ASCII、不含用户名/反斜杠/`%`/空白,不允许 IPv6 字面量和无点主机名;拒绝 `localhost`、`*.local`、`*.internal`、非公网 IPv4 以及 `2130706433`、`0x7f.1` 这类数字写法。不做 DNS 解析 | issue 请求可以让 agent 加一个订阅源,合并后 Fargate 里的 fetch 会去抓它并把响应交给 LLM,`http://169.254.169.254/` 之类地址原本能通过。**校验器与真正发请求的库必须读出同一个主机**:`urlparse` 与 yarl/requests 对全角数字、`\`、`%` 编码的理解不同,光判断 IP 段会被绕过,所以收紧到只剩两者一致的写法。比最初确认的"拒绝内网"更严,代价是带用户名的 URL 与中文域名(要写成 `xn--` 形式)不能再新增,已经用户确认。局限:解析到内网的域名、公网重定向到内网拦不住,要补得在 `fetcher.py` 的连接阶段做 |
| LLM 请求的超时、重试与报错文本 | 新增可选配置 `llm.timeout_seconds`(默认 120,正数)与 `llm.max_retries`(默认 3,不小于 0 的整数)。HTTP 429/500/502/503/504、请求超时、连接错误按 1、2、4… 秒退避重试(单次最多 30 秒,不加抖动、不读 `Retry-After`);其余 4xx 立即失败;200 但内容不是预期 JSON 不重试。报错文本只含状态码与标准短语(超时和连接错误只含类型名与重试次数),不含响应体、URL、主机名。标准短语取自 Python 标准库 `http.HTTPStatus`,**不用服务端响应行里的 reason**:它可以是任意文字,网关能在里面塞登录地址或 token(用真实 aiohttp 复现过);未知状态码只写数字 | 原来 `call_llm` 没有可配置的超时(靠 aiohttp 默认的 5 分钟)也不重试,一次 429 或网关抖动就让整批评分失败;错误文本把响应体原样带上,`notify_llm_errors` 再原样发到 Discord / 飞书频道,网关的登录页或 token 会出现在聊天里。`aiohttp.ContentTypeError` 的文字里还带请求 URL,同样会泄露。代价:最坏情况一次调用要等 `timeout × (重试次数 + 1)` 加等待时间(默认约 8 分钟);超时后服务端可能已经处理了请求,重试会让同一个 prompt 被计费两次(用真实 aiohttp 实测过,服务端收到 2 次请求);排查时看不到响应体,只能看状态码 |
| 领域术语统一 | 根目录 `GLOSSARY.md`:中文为主,只写词义、不写代码标识符与文件路径,每个词用 `_Avoid_` 列出不再使用的叫法。**不改代码里的命名**,撞名的地方只在术语表里区分,代码命名债记在下面的进度里 | 同一个概念有多个叫法(订阅源 / 信息源 / RSS 源;洞察板块有四种叫法),同一个词又有多个意思(`notify`、`source`、`push`),文档、提示词和用户可见文字里混用,新人和 agent 容易误解。改代码命名牵涉面大(文件名、函数名、测试、数据文件),应该单独决定,这次只统一语言 |
| agent skills 的配置 | 用 `/setup-matt-pocock-skills` 配置:issue 放本仓库的 GitHub Issues(公开),分诊标签用默认的五个角色,单一上下文(`GLOSSARY.md`,`docs/adr/` 按需建)。配置写在 `docs/agents/`,入口是 `CLAUDE.md` 末尾的 `## Agent skills` 块。**完整 spec 是例外**:仍按 `AGENTS.md` 写进 `docs/specs/NNN-<name>.md` 并等批准,不用 `/to-spec` 默认的"发成 GitHub issue";`/triage` 的 issue 照常用 GitHub issue(`/to-tickets` 的 ticket 一开始也走 GitHub issue,2026-12-15 改为本地文件,见"ticket 写本地文件") | skills 需要知道 issue 在哪、标签叫什么。`AGENTS.md` 的流程是用户自己定的,不应被工具默认值悄悄覆盖(备选:以后完整 spec 也发成 issue 并改 `AGENTS.md`,没采用)。新建的 4 个标签(`needs-triage`、`needs-info`、`ready-for-agent`、`ready-for-human`)与 agent 手册里的 `status:needs-info` 是两套,已在 `triage-labels.md` 里区分;外部 agent 不看这些分诊标签,改文件只看 `source:discord` / `source:cloudwatch`(见"agent 的发现与信任依据"),skill 建的 issue 不带这两个标签 |
| 早报质量（spec 002） | 读者定为"在 Discord / 飞书里扫读的 AI 开发者"。**参考链接**只放**一手来源**（厂商博客与文档、官方账号、论文、开源仓库、官方报告，含高管与研究者就自己公司或论文发的内容），每个**事件**最多 2 条，找不到一手来源时放一条标"媒体报道"的二手链接；用白名单 `resources/first_party_sources.txt`（账号级、默认二手）落实，条目带 `first_party` 标记，不做生成后校验。版式取"分层"：顶部放 `highlights` 要点（不展示 `lead`），**事件**按三档排序（改变你这周能做什么 / 可迁移的方法 / 公司与行业），前 3 个详写 3 个要点，其余在"其他值得看"下一行一个，总数 4–10；**早报**与**晚报**共用。洞察改成 2 段、250–400 字，每段以素材里没有直说的判断开头、以"接下来看什么"收尾，不复述事件段里的数字，跨天关联暂不做。拆成三个 PR：链接规则 → 版式 → 洞察，每个用 12-12 到 12-15 四天的固定输入回放，新旧输出并排贴进 PR | 实测早报 10.5k–14.8k 字符、Discord 要发 6–8 条，4 期 51 个 x.com 链接里混有 KOL 与媒体，`lead` / `highlights` 读者根本看不到，洞察实际长度是提示词上限的 2 倍且大量重复数字。白名单是明确的数据，可评审可增减，比只靠提示词稳；按评分排序不行，评分衡量"值不值得推"而不是"对读者多重要"；晚报与早报共用 RSS 提示词，拆两份以后每次调都要改两处 |
| 早报质量的合并方式 | 5 个 ticket 在同一个分支 `feat/digest-quality` 上做，每个 ticket 一个提交，全部做完后开一个 PR、一次合并，取代原先"三个 PR 逐个合并"。每个 ticket 做完、开始下一个之前，用户先看四天回放（02 还要审白名单草稿） | 2026-12-15 用户要求做完再统一合并。5 个 ticket 本来就是一条依赖链，拆开合并也不能单独上线（版式的样稿要用白名单取链接，洞察要对着新版式验证）；"用户看过回放再合并"的把关挪到 ticket 之间。代价：链接、版式、洞察同时上线，出问题只能整个 revert；分支存活期间要把 main 的更新合进来 |
| ticket 写本地文件 | `/to-tickets` 拆出的 ticket 写到 `.scratch/<feature-slug>/issues/<NN>-<slug>.md`，`.scratch/` 加进 `.gitignore`，不入库，不发 GitHub issue；拆分与依赖顺序记在对应 spec 的"拆分与顺序"里。`/triage` 处理的 Discord 反馈与故障 issue 仍是 GitHub issue。已为 spec 002 发出的父 issue #43 与子 issue #44–#48 全部关闭（不删） | 2026-12-15 用户明确不想让 ticket 进 GitHub。ticket 只是进度状态，做完即过期，规格与验收标准已在 spec 里，做了什么留在 PR 与开发进度，再提交一份会成为第三份会漂移的副本；仓库公开，ticket 发上去人人可见，且 `ready-for-agent` 的 issue 会被外部 agent 拉到、白白在下面评论。代价：ticket 状态只在本机，换机器或清理工作区会丢，所以 spec 的"拆分与顺序"必须自己写全 5 个 ticket 与依赖；关闭 issue 可逆，删除不可逆 |
| 每天抓一次再推送（spec 004） | 新增 `schedule.fetch_cron`（格式同 `push_cron`，与 `fetch_interval_minutes` 二选一，都配或都没配报错点名两键）和 `schedule.immediate_push_enabled`（默认 `true`）。线上配置改成 `fetch_cron: ["30 7 * * *"]`、`push_cron: ["0 8 * * *"]`、`immediate_push_enabled: false`；三个扩展板块、反馈服务不动。cron 模式下 `run_fetch_job` 的间隔按 1440 算（回看窗口取上限、去重总读前一天）；`loop` 模式遇到 `fetch_cron` 启动即报错；`config.json.example` 默认不改 | 用户嫌每天 24 次抓取 + 晚报 + 快讯费钱，只要每天 8 点一次推送。fetch 的调度只能是 `rate(N minutes)`（从部署时刻起算），不能指定"每天几点"，所以要补按时刻调度；即时推送在抓取任务里、没有开关。先代码、后改配置，反过来旧代码读不到 `fetch_interval_minutes`。取舍：评分按新条目计，每天要评的条目数基本不变，省下的是 23 次 Fargate 任务与 S3 同步、一次晚报和快讯生成，不会降到 1/24（实际费用构成没测）；当天抓取失败则早报缺内容且前一天条目拿不回来；官方首发等热点最长晚约 24 小时；两次抓取间隔不恰好 24 小时时缝隙里的条目可能漏掉 |
| 已启用却用不了的推送平台 | `enabled: true` 的平台若环境变量未设置（或 Discord 的地址不是 `https://discord.com/api/webhooks/` 开头），打印 `⚠️ … 已跳过`，写明平台和环境变量名，不打印取值；`send_to_platforms` 在有平台已启用、却一个都没送达（被跳过或发送失败）时再打印一行 `❌ 没有任何推送平台送达`；所有平台都关着（README 说的“只看落盘文件”）不算失败，不打印。**只改日志，不改控制流**：推送文件照常落盘，不因此让任务失败或重发 | 以前跳过没有任何输出，线上一个 webhook 密钥丢了或换了域名，早报就悄悄不发，推送文件却照常保存，日志里没有 ❌，log-watch 也不会建 issue。单个平台被跳过用 `⚠️`（log-watch 只认 ❌ 与 Traceback），避免线上配置里有一个本来就没配凭证的平台时每天多一个故障 issue；只有全部没送达才用 ❌。“没送达时是否让任务失败、推送文件是否不落盘以便下次重发”是产品取舍，这里没有动，留给用户 |
| 公开版早报的内容处理（005，2026-12-27） | 生成时靠提示词要求不写内部说明，发布前再用代码按每条 HN 实际拿到的评论 / 正文取舍、按词表兜底；拿不准时少发 | 公开前没有人审；只靠提示词或只靠词表都挡不全。提示词改动会同时改变推送平台版本，owner 已接受 |
| 公开版早报的发布与撤下（005，2026-12-27） | 只挂在早报发送和保存之后，开关缺省关闭；发布失败只发异常通知。撤下记号放 `public/` 之外并存原件，只有 `republish` 能解除；偏好段落读不全时不发布 | 公开版出问题不能影响早报本身；撤下要挡得住重跑 |

## 开发进度

**2026-12-27**

- 🔍 HN 板块评论长期为空，先补日志、**原因未定位、未修复**：S3 里 2026-12-20 起的早报，HN 板块大多写"`top_comments` 为空"（评论数几百的帖子也一样，12-22 至少有一条抓到了）。`enrich_story` 用 `gather(return_exceptions=True)` 吞掉异常，一行日志都没有。本机用线上同样的参数跑 `enrich_stories`，评论全部抓到（单次 Algolia 请求 0.5–2.3 秒，远低于 10 秒超时；连续几十个请求没有被限流），提示词拼装也没有截断评论；本机复现不出，当前 AWS 身份读不到 CloudWatch 日志内容。现在评论抓到时记条数与耗时，评论 / Jina / 原文抓取失败各记一行带异常类型的 ⚠️。**待办**：部署后看一次早报任务日志里的 `HN enrich` 行，按异常类型（超时、429 / 403、连接错误）定修法
- 公开版早报 PR 1（005）：四个板块提示词要求不写内部说明；新增 `src/public_report.py` 的内容处理；`run_hackernews_section` 一并返回 enrich 结果。还没有任何对外写入。待做 PR 2：发布、撤下命令、权限与文档。
- 公开版早报 PR 2（005）：发布（`public/daily/`）、`scripts/public_report.py` 撤下 / 重新公开、任务角色与桶策略模板、配置项 `public_report.enabled`（缺省关闭）与文档。**还没部署管理员栈、没打开开关**，上线步骤见 `deploy/fargate/README.md`「公开版早报」。

**2026-12-24**

- ✅ 修复正文转 Markdown：`html_to_markdown` 给相对链接补全域名时直接调 `urljoin(base_url, path)`，而 `urljoin` 碰到不合法的 URL 会抛 `ValueError`。两种来源：条目自己的链接（`base_url`）不合法，例如 `<link>` 里是没填的模板占位符 `https://[SITE]/post`（Python 3.12 的 `urlsplit` 要求方括号里是 IP，抛 `'SITE' does not appear to be an IPv4 or IPv6 address`）；或正文里某个相对链接的主机部分不合法（`//[x`、`//[::1/x`、图片的 `//[abc]/a.png`、`//exa℀mple.com/x` 这类 NFKC 规范化后含非法字符的写法）。`run_fetch_job` 对每条条目都无保护地调这个函数（在去重、评分、保存之前的那个 `for entry in entries` 循环），一条坏链接就让整轮抓取抛 `ValueError`，一条都存不下，`cmd_fetch` 返回 1。线上现在每天只抓一次（spec 004），那一天的早报就没有内容；`_parse_feed_entries` 对没有发布时间的条目一律保留，这样的坏条目只要还留在订阅源里，之后每一轮都会再挂一次（后两句是读代码推出来的，没在线上复现）。线上有没有真出现过没查（读不了 ECS 日志）；`<link>` 里带没填的占位符的订阅源在野外存在，概率不知道。用真实函数复现过：上面 6 种写法全部抛 `ValueError`。修法：`replace_rel_link` 里 `urljoin` 包一层 `try / except ValueError`，补不了域名的链接原样留着（保持相对地址），同一篇正文里别的链接照常补全。**否决**在 `run_fetch_job` 里给每条条目包 `try / except`：丢掉整篇文章，或退回原文让正文里所有链接都保持相对地址，粒度都比逐条链接粗。先写失败测试再修：`tests/pytest/test_processor.py` 新增 `TestUnresolvableLinks`（`base_url` 不合法时相对链接原样保留；相对链接自己不合法时不影响同篇的其他链接；`base_url` 不合法但没有相对链接时外链不变，守卫）；`tests/pytest/test_main_fetch_job.py` 新增 `TestMalformedLinkInEntry`，用整轮抓取的夹具（只替换订阅响应、评分和推送）断言一条链接是 `https://[SITE]/post` 的条目不会让整轮失败、两条都入库、坏链接那条的正文保持相对地址；夹具 `rss_xml` 的条目元组加了可选的第四项（正文 HTML）。改前三个红（两个 `ValueError`、整轮 `ValueError`，停在“抓取到 2 条原始消息”之后），守卫本来就绿；改后 `pytest tests/pytest` 1166 个通过（改前 1162）。守卫能变红：在补全前先对 `base_url` 做一次 `urljoin` 解析，两个用例变红（含守卫），已还原。没做：反馈回复的来源反查有相邻的日期问题，`build_reply_context` 用 `now.date()` 找抓取文件，而 `now` 是 UTC（`FeedbackHandler._now`），抓取文件按配置时区的日期命名；`timezone_hours: 8` 时 00:00–08:00（北京时间）UTC 日期还差一天，找不到当天的抓取文件。用真实函数复现过：同一个文件、同一篇文章，北京时间 07:45 的回复得到空的订阅源列表，08:05 的得到 `['Blog']`。线上现在（07:30 抓取、08:00 推送、即时推送关闭）大概碰不到——回复的是 08:00 的汇总推送，08:00 之后两个日期一致，之前回复的是前一天的推送、文章在前一天的文件里（读代码推出来的）——但示例配置（每小时抓取、即时推送开）会碰到；是另一个改动，这里不动。TDD 的“测试接缝先和你确认”这一步没做（当天扫描任务里没法停下来问），接缝选的是公共的 `html_to_markdown` 和整轮抓取这两层

**2026-12-23**

- ✅ 修测试：`test_main_fetch_job.py::TestImmediatePushSwitch::test_disabled_immediate_push_keeps_the_hot_entry_for_the_next_digest` 每天 UTC 16:00–24:00 必红。测试用 UTC 的 `now` 调 `collect_entries_for_push`，它按 `now.date()` 找抓取文件；而 `run_fetch_job` 按配置时区（测试配置 `timezone_hours: 8`）的当天写 `fetch-<日期>.json`，这段时间两边差一天，读到空文件，`to_push` 为空。生产代码不受影响（线上 `now` 取的就是配置时区）；同文件里 `test_a_late_ingested_entry_goes_into_the_next_digest_by_fetch_time` 早就用配置时区的 `now`。已验证：改前在本机（CST 00:10）和 CI（UTC 16:10）都红，在干净的 `origin/main` 上同样红；改成配置时区的 `now` 后，同一时刻 `pytest tests/pytest` 1168 个通过。只改了这一个用例，其余用 UTC `now` 的用例不调 `collect_entries_for_push`，不受影响

- ✅ 修复存储：上上一条（`read_entries` 0 字节）“没做”的那个口子。`save_fetch_file` 以 `"w"` 直接打开目标文件，打开的一刻就把里面已经入库的条目截空，再让 `json.dump` 一块一块写；写到一半失败（进程被杀、磁盘写满、条目里混进 JSON 写不出的值，如 `datetime`）时，目标文件是半截 JSON。这不只是丢掉本轮：已经入库的条目一起没了，而且文件非空、`read_entries` 不兜底，之后每一轮抓取（`load_existing_links`）和汇总推送（`collect_entries_for_push`）都抛 `JSONDecodeError`，直到换天；Fargate 的 `docker/entrypoint.sh` 在任务失败后仍会 `state_sync push`，半截文件还会被传回 S3。线上有没有真出现过没查（和上一条一样是防御已知口子，不是已知事故）。先用真实函数复现再修：已有一条入库条目的文件，再 `append_entries` 一条带 `datetime` 的条目，抛 `TypeError`，文件剩 223 字节，`read_entries` 抛 `JSONDecodeError: Expecting value: line 14 column 20 (char 223)`；另起子进程写 60000 条的大文件，写到 22 MB 时 `SIGKILL`，目标文件同样是读不了的半截 JSON。现改成先写同目录的 `<文件名>.tmp`，写完再 `os.replace` 换名，失败时删掉 `.tmp` 再抛；被 `SIGKILL` 时来不及删，留下的 `.tmp` 由下一次保存覆盖，`state_sync.push` 本来就忽略 `*.tmp`、`cleanup_old_files` 的 `fetch-*.json` 也匹配不到它。同一套 `SIGKILL` 复现改后：目标文件仍是 89 字节的旧内容，能读出已入库的条目，22 MB 的半截内容在 `.tmp` 里。先写失败测试再修：`tests/pytest/test_storage.py` 新增 `TestSaveFetchFileInterrupted` 5 个用例，缝取公共的 `save_fetch_file` / `append_entries` / `read_entries`，不 mock——保存失败后已入库的条目还在、首次保存失败不留半截文件、上一轮被杀留下的 `.tmp` 会被下一次保存覆盖而不是留着（改前这三个红，用只还原 `src/storage.py` 的方式确认，`git diff` 为空才跑），另 2 个守卫（失败 / 成功之后目录里只剩目标文件）改前改后都绿；`pytest tests/pytest` 1165 个通过（改前 1160）。**否决 `tempfile.mkstemp`**（`cursor.py` 的写法）：随机名的临时文件在进程被杀后会越留越多、没人清理，而且文件权限变成 600，和现在 `open(..., "w")` 的默认权限不同；固定的 `<文件名>.tmp` 最多留一个，下次必被覆盖，也与 `state_sync.pull` 的写法一致。没做：`TrendingHistory.save`（`trending-history.json`）和 `save_push_file` 也是直接写目标文件，同类问题，但读的一侧各有兜底（`load_trending_history` 读坏了按空索引，`push-*.md` 残缺读出来是少一段正文），影响小得多，另开一个

- ✅ 修复即时推送正文：`parse_immediate_push_with_metadata` 的旧式 `# ` 标题兜底用的正则是 `^\s*#\s+(.+?)\s*\n(.*)$`，带 `re.MULTILINE`，`^` 在每一行开头都能匹配，所以正文中间任何一行 `# xxx` 都会被当成标题，这一行和它前面的内容全部丢掉，只剩它后面的部分。触发条件是 LLM 没给可用的 frontmatter `title`（没写 frontmatter、frontmatter 解析不了、合法但缺 `title`，走到兜底）并且正文里有 `# ` 开头的行——最常见的是代码块里的 shell 注释（`# 安装`）。用真实函数复现：输入是一段 `## 🔥 …` 事件，里面带一个 bash 代码块、块里第一行是 `# 安装`，返回的正文只剩 `npm i -g foo` 和收尾的围栏，标题是 `安装`，整条快讯发出去的是半截代码块，标题也是错的；合法 frontmatter 缺 `title` 时同样。线上有没有真出现过没查；提示词要求不写一级标题，快讯里带代码块也不多，但一旦发生就是整条快讯只剩残片，还会被存进 notify 文件，之后当"近期已推送"喂给 LLM 查重。旧式格式的标题一直在输出第一行（`38d6beb` 之前的提示词是 `# 🚨 AI Daily 快讯 | …` 打头），所以兜底只需要认正文开头：去掉 `re.MULTILINE`，`^` 回到只匹配字符串开头，前面的空行照旧允许。先写失败测试再修：`tests/pytest/test_llm.py` 新增 `TestParseImmediatePushLegacyHeadingOnlyAtStart`（在公共的 `parse_immediate_push_with_metadata` 这一层断言，不 mock）：没有 frontmatter、frontmatter 合法但缺 `title` 两个用例，正文带 `# 安装` 代码注释，断言正文原样保留、标题是默认标题；加一个守卫（空行之后的 `# 旧式标题` 照常取为标题）。改前两个红（返回的正文只剩 `npm i -g foo` 和收尾围栏，不是完整的事件段），守卫改前改后都绿；改后 `pytest tests/pytest` 1163 个通过（改前 1160）。没做：兜底正则里的 `\s+` 能跨行，单独一行 `#` 后面跟着正文时，下一行会被当成标题（`#\n## 🔥 事件\n正文` 得到标题 `## 🔥 事件`、正文 `正文`）；LLM 写出孤零零一个 `#` 的概率很低，且是另一个改动，这里不动

- ✅ 修复存储：`load_source_health` 读订阅源健康记录时，半行停在汉字中间会整个函数抛 `UnicodeDecodeError`，`silent-sources` 一行报告都打不出来。它用 `file.read_text(encoding="utf-8")` 一次读整个文件，再逐行 `json.loads`，只接 `json.JSONDecodeError`；docstring 早就写了"跳过读不出来的行"，但这一条只对停在 ASCII 字符里的半行成立——`UnicodeDecodeError` 是 `ValueError` 的子类，不是 `JSONDecodeError`，而且是在逐行之前、读整个文件时就抛了，前面完整的几轮也跟着读不出来。一行记录写的是每个订阅源的名字，中文名多，被截的位置落在某个汉字的 3 个字节中间并不罕见。半行的来源先核对了：`state_sync.pull` 先写 `.tmp` 再 `os.replace`、`push` 是整个对象 `put_object`，同步本身不会留下半行；只能是 `append_source_health` 写一行（373 个订阅源、中文名，实测约 24 KB，超过 8 KB 的写缓冲，会分几次写出去）时进程被杀，且那块盘在进程之后还在（本机、`loop` 长驻模式；Fargate 任务被杀时本地文件随容器一起丢了）。所以影响面是本机跑 `silent-sources`，**线上有没有真出现过没查**。现在读文件时 `errors="replace"`：被截的半个字符变成 `�`，这一行照旧交给 `json.loads`，读不出来就走原来的跳过分支，前面完整的几轮照常出报告；沿用 #64 对订阅源正文坏字节的取舍。先写失败测试再修：`tests/pytest/test_storage.py` 新增 `TestLoadSourceHealth`（公共的 `load_source_health`，半行停在 ASCII / 停在汉字中间两个参数化用例），`tests/pytest/test_main_cmd_silent_sources.py` 新增一个命令层用例（真实 `cmd_silent_sources`，断言报告照常分组、半行里的订阅源不出现）；半行都是用真实的 `append_source_health` 写出一行再截断，格式不会和生产端漂移。改前停在汉字中间的两个红（`UnicodeDecodeError: 'utf-8' codec can't decode byte 0xe6 in position 231: unexpected end of data`，在 `git diff -- src` 为空时跑），停在 ASCII 的那个改前改后都绿，是原来就对的行为的守卫；把 `except json.JSONDecodeError` 换成别的异常后三个全红；改后 `pytest tests/pytest` 1146 个通过（改前 1143）。取舍：完整的行里夹一个坏字节也只是替换成 `�`，那一轮照常读出来，订阅源名里带 `�` 时报告里会多出一个对不上的名字，极少见，没为它处理；没改成按字节逐行解码（只有坏行受影响），改动大、收益只在这种极少见的场景。没做：半行没有换行结尾，下一轮 `append_source_health` 直接接在它后面，两段合成一行，同样读不出来，下一轮的记录跟着丢（用真实函数验证过：先写完整的一轮 A、再接一段半行、再追加一轮 B，读出来只有 A）；要修得在写入端先看文件末尾有没有换行，是另一个改动，已写进 `docs/tech-spec.md`「订阅源健康记录」的"读取"一条

- ✅ 修复存储：当天的 `fetch-*.json` 是 0 字节时，`read_entries` 直接 `json.load`，抛 `JSONDecodeError`；同文件里的 `read_fetch_data` 早就有"文件为空返回空数据"的判断，两个读函数不一致。`run_fetch_job` 在评分之前就调 `load_existing_links` → `read_entries`，所以整轮抓取在写任何东西之前就挂了，文件一直是 0 字节，之后每一轮同样挂，直到换天；早报 / 晚报的 `collect_entries_for_push` 和反馈的来源反查也走 `read_entries`（读代码确认，没单独跑）。0 字节文件的来源：`save_fetch_file` 以 `"w"` 打开就把文件截空，写完之前进程被杀（Fargate 任务被替换、OOM）就会留下；**线上有没有真出现过没查**。现在 `read_entries` 直接取 `read_fetch_data(...)["entries"]`，空文件和不存在的文件一样返回 `[]`，下一次 `append_entries` 把它重新写满。先写失败测试再修：`tests/pytest/test_main_fetch_job.py` 新增 `TestEmptyFetchFile`（真实 `run_fetch_job`、当天文件是 0 字节，断言新条目照常入库），`test_storage.py` 新增 `test_read_entries_empty_file`；改前两个都红（`JSONDecodeError: Expecting value: line 1 column 1 (char 0)`，用只还原 `src/storage.py` 的方式确认，`git diff` 为空才跑），改后 `pytest tests/pytest` 1138 个通过（改前 1136）。**否决把 `JSONDecodeError` 一律兜成空**：内容残缺但非空的文件兜成空，`append_entries` 会拿新条目把整个文件覆盖，还能读的部分跟着丢；0 字节没有东西可丢，所以只处理它，这也是 `read_fetch_data` 原本的边界。没做：`save_fetch_file` 仍是直接写目标文件，改成先写临时文件再 `os.replace` 才能让残缺文件根本不出现（`state_sync.push` 已经忽略 `*.tmp`），是另一个改动

- ✅ 修复正文转 Markdown：`html_to_markdown` 给相对链接补全域名时，用的是正则 `(!?\[.*?\]\()(.*?)(\))`，要求 `[文字](` 整个形状都匹配上。外层链接包着图片（RSS 正文里常见的 `<a href="/post"><img src="/cover.png"></a>`，转出来是 `[![](/cover.png)](/post)`）时，正则先吃掉里层的 `[![](/cover.png)`，只补全了图片地址，外层 `](/post)` 前面已经没有可配的 `[`，链接仍是相对地址；链接文字跨行（`<a>` 里包着 `<h3>` 加 `<p>`，转出来 `[### 标题\n\n摘要](/post)`）时 `.` 不匹配换行，整条链接都不补全。`run_fetch_job` 把每条条目的正文都过这个函数（`base_url` 取条目链接），评分、汇总推送拿到的正文里就带着 `/post` 这种用不了的相对地址；HN 的外链回退路径同理。现改为只匹配 `](目标`，目标取到第一个空白或 `)` 为止，后面的 `"标题"` 与 `)` 原样保留，与链接文字的形状无关。先写失败测试再修：`tests/pytest/test_processor.py` 新增 5 个用例，缝取公共的 `html_to_markdown`（纯函数，不 mock）——图片外包链接、跨行链接文字两个红（外层仍是 `(/post/1)`），另 3 个守住改前就对的行为（链接带 title、路径里带括号 `/wiki/Foo_(bar)`、`mailto:` 与 `data:` 目标不动），改前改后都绿；`pytest tests/pytest` 1141 个通过。取舍：不再要求前面有 `[`，所以正文里字面的 `a](b)`（没有开头的 `[`）也会被补成绝对地址，改前不会；这种文字在 RSS 正文里极少见，补全了也无害，没为它换成先在 HTML 里改 `href` / `src` 再转换的做法（要多一次 bs4 解析，改动面大得多）
- ✅ 修复即时推送：上上一条“没做”的那个口子。LLM 写的 frontmatter 是合法 YAML、但 `title` 被 YAML 解析成非字符串（`title: 2026` 是整数，`title: true` 是布尔，`title: 2026-12-23` 是 `datetime.date`，写成列表是 `list`）时，`parse_immediate_push_with_metadata` 里的 `meta.get("title")` 只判真假，这些值全过关，原样当标题返回；`main.py` 里 `"🚨 AI Daily 快讯 | " + metadata["title"]` 随即 `TypeError`，这一轮即时推送整个丢掉（`run_fetch_job` 在发送前就抛了，也没存 notify 文件）。全是空白的 `title: "   "` 同样过关，推出去的标题是空的。线上有没有真出现过没查；`prompts/immediate_push.md` 要求写 `title`，模型写成纯数字 / 日期的概率低，但一旦发生就是整轮快讯丢失。先用真实函数复现（5 种写法都拿到非字符串或空白标题，拼接即抛错），再写失败测试再修：在解析层改成 `title` 必须是非空白字符串才采用，否则按没有 title 处理（走旧式 `# ` 标题兜底，再退回调用方给的默认标题），正文不带 frontmatter（沿用上一条的行为）。**否决 `str()` 转换**：只有整数那一种转出来像样，布尔转成 `True`、日期转成 `2026-12-23`、列表转成 `['甲', '乙']` 都不是标题，纯数字当快讯标题本身也不对；统一回默认标题是一条规则，不用分类型。`tests/pytest/test_llm.py` 在 `TestParseImmediatePushFrontmatterWithoutTitle` 里新增 5 个参数化用例（空白 / 整数 / 布尔 / 日期 / 列表）和 2 个守卫（普通字符串标题、带引号的 `"2026"` 照常采用——此前这个函数没有“正常标题”的单测），在公共的 `parse_immediate_push_with_metadata` 这一层断言，不 mock；改前 5 个红（标题是 `2026` / `True` / `datetime.date` / `['甲', '乙']` / 空白，不是默认标题），改后 `pytest tests/pytest` 1136 个通过（改前 1129）；守卫把标题分支整个去掉后确认会变红。没做：早报的 `parse_digest_with_metadata` / `parse_insights_with_metadata` 用的是 `meta.get("title") or 默认标题`，`title: 2026` 一样会拿到整数，`main.py` 里 `"📰 AI Daily 每日精选 | " + metadata["title"]`（两处）同样会 `TypeError`，影响的是早报，另开一个

- ✅ 修复晚报 / 早报：即时推送那条（`parse_immediate_push_with_metadata`）里“没做、另开”的那个口子。LLM 写的 frontmatter 是合法 YAML、但 `title` 被 YAML 解析成非字符串（`title: 2026` 是整数，`title: true` 是布尔，`title: 2026-12-23` 是 `datetime.date`，写成列表是 `list`）时，`parse_digest_with_metadata` / `parse_insights_with_metadata` 里的 `meta.get("title") or 默认标题` 只判真假，这些值全过关，原样当标题返回；`main.py` 里 `"📰 AI Daily 每日精选 | " + metadata["title"]`（晚报 `_run_default_push`、早报 `_run_morning_push` 各一处）随即 `TypeError`，抛在 `send_to_platforms` 之前，这一轮汇总推送发不出去，推送文件也没落盘。全是空白的 `title: "   "` 同样过关，推出去的标题是空的。线上现在每天只推一次（spec 004，`push_cron: ["0 8 * * *"]`），按 `collect_entries_for_push` 里 `push_cutoff = max(上次推送时间, 现在 - 24h)` 的算法，失败那天的条目到下一次推送时已经落在 24 小时窗口之外，只剩给 LLM 当上下文，等于那一天的早报丢了（读代码推出来的，没跑）。线上有没有真出现过没查；提示词要求写 `title`，模型把标题写成纯数字 / 日期 / 列表的概率低，但一旦发生就是整份早报丢失。先用真实函数加 `main.py` 的拼接复现（两个函数 × 5 种写法，前 4 种拼接即抛 `TypeError`，空白那种得到空标题），再写失败测试再修：抽出 `_frontmatter_title(meta)`，`title` 必须是非空白字符串才采用，否则返回 `None`，由调用方退回默认标题；两个早晚报解析函数和即时推送共用它，三条路径一条规则（即时推送的行为不变，既有用例不动）。**否决 `str()` 转换**：理由同上一条，只有整数那一种转出来像样，布尔 / 日期 / 列表转出来的都不是标题。`tests/pytest/test_llm.py` 新增 `TestParseMetadataTitleIsNotAString`：10 个参数化用例（晚报 / 早报 × 空白 / 整数 / 布尔 / 日期 / 列表）和 4 个守卫（两个函数 × 普通字符串标题、带引号的 `"2026"` 照常采用——此前这两个函数没有“正常标题”的单测），在公共的解析函数这一层断言，不 mock；改前 10 个红（标题是 `2026` / `True` / `datetime.date` / `['甲', '乙']` / 空白，不是默认标题），改后 `pytest tests/pytest` 1157 个通过（改前 1143）；把 `_frontmatter_title` 改成恒返回 `None` 后，4 个守卫加即时推送那 2 个同类守卫共 6 个变红（先 `diff` 确认改动落在了文件上），再还原。没做：默认标题自带 `🌙` / `📰` 前缀，`main.py` 发送时又拼一层 `📰 AI Daily 每日精选 | `，LLM 没写 title 时推出去的标题是 `📰 AI Daily 每日精选 | 🌙 AI Daily 晚报 | 2026-12-23`，这是改前就有的行为（title 缺失 / 解析失败时一直如此），要不要去掉重复前缀是展示取舍，没动；TDD 的“测试接缝先和你确认”这一步没做（当天扫描任务里没法停下来问），接缝选的是公共解析函数，和 #73 / #74 / #76 同一层

- ✅ 修复 HN 首页解析：`parse_frontpage_html` 取副标题行里**最后一个**指向 `item?id=` 的链接当评论链接，但发布时间（"13 hours ago"）的链接也指向 `item?id=`；招聘帖（"… Is Hiring"）的副标题行没有评论链接，只有发布时间链接，于是 `_first_int("13 hours ago")` 把发布了多少小时 / 分钟 / 天当成评论数（发布 47 分钟的招聘帖显示 `comments=47`），再原样交给 HN 初筛的轻 LLM（`select_ai_related_hn` 的候选里带 `comments`）当热度信号；招聘帖若恰好被选中，`prompts/section_hackernews.md` 的标题行 `{{points}} pts · {{comments}} comments` 还会把这个假数字写进推出去的 HN 板块。**线上拿真实数据确认过**：仓库里的首页快照 `tests/pytest/fixtures/hn_frontpage.html` 30 条里恰有 1 条招聘帖（Kyber Is Hiring，`comments` 解析成 13，实际没有评论），其余 29 条改前改后逐字段一致。现改成跳过 `span.age` 里的链接（按结构判断，不依赖"comments"/"discuss"这些文案），招聘帖落到 `comments=0`，`comments_url` 仍是默认的 `item?id=` 地址。先写失败测试再修：`tests/pytest/test_sections_hackernews_scraper.py` 新增 3 个用例，缝取公共的 `parse_frontpage_html`（纯函数，不 mock）——合成的招聘帖行、"discuss" 守卫（改前本来就绿）、真实快照里的 Kyber 招聘帖；改前两个红（`assert 3 == 0`、`13 == 0`），改后 `pytest tests/pytest` 1125 个通过。没做：招聘帖仍留在候选里（`points=0`、`comments=0`），要不要在进初筛之前剔掉是产品取舍，由提示词和 LLM 自己判断；TDD 的"测试接缝先和你确认"这一步没做（当天扫描任务里没法停下来问），接缝选的是已有测试所在的公共解析函数
- ✅ 修复抓取：同一篇文章被两个订阅源同时带出时，`run_fetch_job` 只剔除"已入库"的链接，没有在本轮内按链接去重，于是同一个链接评两次分（多花一份 LLM 用量；批次里两条同链接而 LLM 只回一条时，`_reconcile_batch_results` 还会报"评分结果异常"并发 LLM 异常通知），热点还会在即时推送里出现两次（`count` 也翻倍）；入库那一步（`append_entries`）本来就按链接只留第一条，所以文件里看不出来，只有日志里的"新消息 / 热点"条数偏大。现在剔除已入库链接的同一个循环里同时去掉本轮重复的链接，留订阅源顺序里的第一条（与入库留下的那条一致）。订阅源健康记录不受影响（`entries` 仍按每个订阅源各自计数）。先写失败测试再修：`tests/pytest/test_main_fetch_job.py` 新增 `TestSameLinkInTwoFeeds`（2 个用例：评分只收到一条且入库的是先出现的订阅源那条；热点只进一次即时推送），`FetchJobHarness` 新增 `scored_titles` 记录评分收到的条目；修复前两条都红（评分收到 2 条、即时推送收到 `['hot news', 'hot news']`），`pytest tests/pytest` 1105 个通过。**没有证据说明线上出现过**：把随仓库的 `resources/rss.opml` 用 `fetch_all_feeds` 抓了一遍，本机只连得上 423 个里的 79 个、112 条 24 小时内的条目，没有任何链接出现在两个订阅源里；这是"入库按链接去重、评分和推送不按"的不一致，会在两个订阅源带同一链接时（用户通过反馈新增订阅源、镜像源与原站源并存）触发。**没动**：`run_github_section` 先把候选写进 trending-history 再 enrich / 调 LLM，失败后这批 repo 不会再出现——设计文档 §4.3 步骤 4–5 就是这样写的，是否改是设计取舍
- ✅ 补沉默订阅源报告纯函数 `build_report` 的测试：此前只有命令层 6 个用例（`test_main_cmd_silent_sources.py`）间接覆盖它，命令层够不到的边界没人钉。新增 `tests/pytest/test_source_health_report.py`（10 个用例，含一个 3 种输入的参数化），只在 `build_report(rounds_by_day, today, days)` 这个公共入口测，直接喂字典、断言返回文本的逐行内容，不 mock 任何内部函数，`pytest tests/pytest` 1113 个通过。钉住的是命令层没测的行为：窗口含第一天、不含窗口前一天；窗口里没有任何记录（没有记录 / 记录都在窗口前 / 那天一轮都没有）只说"无法判断"，一轮都没有的那天不算覆盖；一个源一轮失败、另一轮成功但没产出，归"成功但没产出"而不是"每轮都失败"；一天多轮里只要有一轮有产出就不沉默；两组各自带数量、按标题排序；"最后一次产出"取日期最大的一天，与记录在字典里的顺序无关；窗口前出现过、窗口里没有记录的订阅源（例如已从配置去掉）不报。9 处变异检验（窗口多一天 / 少第一天、混合状态都算每轮失败、只看最后一轮、分组不排序、最后产出取遍历顺序、窗口外也计入、空轮的那天也算覆盖、分组计数用总数）都会让用例变红。没发现 bug，没改任何生产代码
- ✅ 补自定义 API 推送平台的测试：跑覆盖率（`pytest --cov=src/push`）后 `src/push/custom.py`（`CustomPlatform`）是推送模块里唯一没有任何测试的平台（23%）。新增 `tests/pytest/test_push_custom.py`（15 个用例），`custom.py` 升到 100%，`pytest tests/pytest` 1103 个通过。做法同飞书那份：在 `send()` / `validate_config()` / `create_platform("custom")` 这几个公共入口测，对方 API 用本机起的 aiohttp 服务代替，不 mock `aiohttp.ClientSession`；请求体 `{content, metadata}`、`Authorization: Bearer`、地址与令牌取自配置里 `apiKeyName` / `tokenKeyName` 指的环境变量、非 200 抛错并带状态码与回包、校验失败只写环境变量名不写取值。13 处变异检验（去掉 metadata、`Bearer` 改 `Token`、写死环境变量名、非 200 不抛错、校验的 `or` 改 `and`、失败消息带上取值、工厂里删掉 `custom` 等）都会让用例变红。**有意没钉住**两处是否合理还没定的现状：未设环境变量时用 `❌` 而飞书 / Discord 用 `⚠️`（见上面「已启用却用不了的推送平台」，是否统一是产品问题）、`title` 参数不会发给对方 API。没改任何生产代码
- ✅ 修复抓取文件的日期：`run_fetch_job` 写进 `fetch-*.json` 的 `meta.date` 用 `date.today()`（容器本地时钟，Fargate 是 UTC），而文件名与健康记录文件名用的是配置时区的当天（`local_now.date()`）。改成每天 07:30（UTC+8）抓一次之后，这一轮在 UTC 是前一天 23:30，线上 `fetch-2026-12-23.json` 的 `meta.date` 是 `2026-12-22`（改前每小时抓一轮，当天最后一轮在 UTC 15:33，两个日期一致，所以此前没暴露）。现改为取 `local_now.date()`，同时去掉函数里那个遮住模块级 `date` 的局部 `import`。`meta.date` 只有 `json_to_md` 读来写 Markdown 头，抓取、去重、汇总推送都不看它，所以此前没有可见的故障。先写失败测试再修：`tests/pytest/test_main_fetch_job.py` 新增 `test_saved_file_records_the_day_of_the_run_in_the_configured_timezone`（把 `now` 钉在一个过去的 23:30 UTC，断言文件里的日期等于配置时区的当天；修复前读到的是真实时钟的日期而红）；`pytest tests/pytest` 1082 个通过。**没动**：`cleanup_old_files`、`compose_digest` 的提示词日期、`trending-history` 剪枝同样用 `datetime.now()` 取容器本地时钟，没有顺手改
- ✅ 修复推送：`enabled: true` 的平台因环境变量没设（Discord 还有地址前缀不对）被 `create_platform` 静默跳过，**没有任何日志**；全部平台都是这种情况时，早报照常生成、推送文件照常保存、任务返回成功，内容却没发到任何地方，log-watch 也看不到（它只认 `❌` 与 `Traceback`）。现在 `DiscordPlatform` / `FeishuPlatform` 的 `validate_config` 在已启用却用不了时打印 `⚠️ … 已跳过`（写平台名与环境变量名，不打印取值），`send_to_platforms` 在有平台已启用而一个都没送达时多打一行 `❌ 没有任何推送平台送达`；所有平台都关着不算失败。`send_to_platforms` 此前没有任何测试（`pytest --cov=src` 里 `src/push/__init__.py` 35–44 行未覆盖），新增 `tests/pytest/test_push_send_to_platforms.py`（9 个用例，飞书用本机 aiohttp 服务代替、日志平台观察“发出去了”）：5 个先红后绿，4 个钉住已有行为（一个平台失败不挡后面的平台、关着的平台不出声等）；`pytest tests/pytest` 1078 个通过。**没动**：没送达时任务仍返回成功、推送文件仍落盘，是否改成失败/不落盘是产品取舍，见决策记录
- ✅ 每天一次推送（spec 004）验收：用户早上人工核对，结论"没发现大问题，通过"。验收清单是 spec 验收 7（07:30 有一轮抓取且在 08:00 前完成、08:00 早报含三个板块、17:00 无推送、全天无快讯）。**没有逐项记录数字**：抓取耗时、条目数都没留，只有用户的结论；这是 TODO 里"留一次抓取耗时"的由来
- ✅ 补飞书推送 `send()` 的测试：跑覆盖率（`pytest --cov=src`，全量 79%）后挑真实逻辑里覆盖最低的模块 `src/push/feishu.py`（38%），此前只测了配置校验，发出去的卡片、分段、失败回包都没测。新增 `tests/pytest/test_push_feishu.py`（9 个用例），`feishu.py` 升到 100%，`pytest tests/pytest` 1065 个通过。只在 `send()` 这一层测，飞书那头用本机起的 aiohttp 服务代替，真实走一遍 HTTP，不 mock `aiohttp.ClientSession`，请求体里看卡片结构；失败回包取自飞书自定义机器人文档的形态（HTTP 200 带非 0 `code`，如 19024 关键词不匹配）。每个用例都做过变异检验，把对应的生产代码改坏后会变红（卡片模板色、标题判断、分段上限 +1、两种失败判断、发现失败后继续发后面的卡片）。没改任何生产代码
- ✅ 修复推送分段：Discord / 飞书的 `_split_content` 是两份一样的代码，只按换行拆，**单行本身超过上限时原样整行发出**（Discord 2000、飞书 8000），Discord 会回 400，这一轮推送在已发出几段后中断。现把拆分挪进 `PushPlatform` 基类，单行超限就在上限处硬切，其余行为不变，两个平台各删掉一份。先写失败测试再修：新增 `tests/pytest/test_push_discord.py`（本机 aiohttp 服务代替 webhook，同飞书那份的做法）和飞书 `send()` 的一个用例，都只在 `send()` 这一层断言“每段不超上限、去掉换行后文字一个不少”；改前两个都红，改后 `pytest tests/pytest` 1067 个通过；把硬切改成多切一个字符，两个新用例都变红。顺手把 `test_push.py` 里只断言 `len(chunks) >= 1` 的 unicode 用例收紧（就是它一直没拦住这个问题）。没做：不在 markdown 链接、代码围栏中间避让硬切；现有早报的行都远短于上限，只有超长段落才会走到硬切
- ✅ 修复抓取：订阅源正文里只要夹**一个**非法 UTF-8 字节（例如摘要按字节数截断，把一个汉字砍成半个），`resp.text()` 默认严格解码，抛 `UnicodeDecodeError`，被 `fetch_single_feed_async` 兜成 `error=other`，**整个订阅源这一轮一条都抓不到**，健康记录里看着像“源挂了”。nitter 那条路径返回字节交给 feedparser，不受影响。现改成 `resp.text(errors="replace")`，坏字节变成 U+FFFD，其余条目照常抓到。先写失败测试再修：`tests/pytest/test_fetcher.py` 新增 `TestFeedBodyWithInvalidBytes`（本机 aiohttp 服务，不 mock，分“自带 session / 共用 session”两条路径）；改前两个都红（`error='other'`、0 条），改后 `pytest tests/pytest` 1069 个通过；分别把两处改回严格解码，对应用例各自变红。没做：不改成 `resp.read()` 交给 feedparser 自己嗅探编码（会改变所有源的编码判定，范围太大）
- ✅ 修复提示词填充：`load_prompt` 按关键字参数的顺序逐个 `str.replace`，先填进去的值会被后面的占位符再扫一遍。汇总推送里 `entries`（文章正文）排在 `context`、`recent_push_context`、`user_preferences` 前面，文章里只要有一处字面的 `{context}`（RAG 提示词模板类文章常见），就会被换成整段上下文条目，提示词凭空多出一份。现改成一次扫描：只替换模板里的占位符，值里长得像占位符的文字原样保留；`{{ }}` 转义与未传入的 `{xxx}` 的处理不变。先写失败测试再修：`tests/pytest/test_llm.py` 新增两条，`load_prompt` 一条（两种参数顺序都断言同一结果，只有“被污染的值在前”那个顺序会红）、`compose_digest` 套真实的 `prompts/digest.md` 一条（看发给模型的提示词）；改前两条都红，改后 `pytest tests/pytest` 1072 个通过。8 份真实提示词用正常输入渲染，改前改后逐字节一致；用 50 条上下文 + 一篇含 `{context}` 的文章走 `digest.md`，提示词从 40812 字符降到 24889，上下文与偏好文字各只出现一次。没做：不校验提示词文件里的占位符与传入参数是否一一对应（`section_github.md`、`section_hackernews.md` 里有故意留着不填的 `{stars_today}`、`{points}` 之类示例）
- ✅ 修复今日要点：LLM 在 frontmatter 的 `highlights` 里留一个空位（YAML 里的空 `-`、`null`、`~`，提示词允许“素材不足时可只输出 1 条”，模型有可能留个空槽，线上有没有真出现过没查）时，`normalize_str_list` 对每项先 `str()` 再判空，`None` 变成字符串 `"None"` 通过过滤，晚报 / 早报推送顶部就多出一行 `- None`。现改成先丢掉 `None` 再转字符串。先写失败测试再修：`tests/pytest/test_llm.py` 新增 `TestParseMetadataHighlights`，在 `parse_digest_with_metadata` / `parse_insights_with_metadata` 这一层断言（3 种写法 × 2 个函数共 6 个用例）；改前 6 个全红（得到 `['第一条', 'None', '第三条']`），改后 `pytest tests/pytest` 1087 个通过。没做：`highlights` 里被 YAML 解析成 dict / 嵌套列表的项（比如没加引号的 `- OpenAI: 发布 GPT-6`）仍会被 `str()` 成 Python 的 repr 字样，那是另一个问题，不在这一轮
- ✅ 修复 LLM 调用：`call_llm` 只校验了响应里 `choices[0].message.content` 取得到，没校验它是字符串。OpenAI 兼容接口在内容被过滤、模型拒答或改调工具时会返回 `"content": null`（个别网关返回内容块列表），文本模式下 `strip_outer_code_fence(None)` 抛出 `AttributeError`，早报 / 晚报的异常通知里就是 `compose_digest 失败: 'NoneType' object has no attribute 'strip'`，看不出是模型没给正文；评分用的 JSON 模式则把 `None` 原样返回，由 `_parse_score_response` 里的 `.strip()` 抛同样的错。线上有没有真出现过没查。现改成取到 `content` 后不是字符串就走已有的"响应格式不符"路径（`RuntimeError`，不重试）。先写失败测试再修：`tests/pytest/test_llm.py` 里已有的"200 但响应形状不对"参数化用例加两组（`content: null` 带 `finish_reason: content_filter`、`content` 是内容块列表）；另加一条钉住空字符串 `content` 照常返回；改前两组都红（`AttributeError`），改后 `pytest tests/pytest` 1116 个通过。没做：空字符串 `content` 仍当正常响应返回（调用方各自处理空内容，改它会牵动 `check_llm_available` 等调用方的语义）；不为 `null` 内容加重试（内容被过滤时同样的输入重试结果不会变）

- ✅ 修复推送正文：LLM 写的 frontmatter 不是合法 YAML 时（最常见是标题里夹了没转义的 ASCII 引号，如 `title: "Claude Code 上线 "/remote-control""`），`parse_frontmatter` 返回 `({}, 原文)`，`parse_digest_with_metadata` / `parse_insights_with_metadata` / `parse_immediate_push_with_metadata` 按 `body if meta else llm_output` 取正文，于是整块 `---\ntitle: …\n---` 原样进了推送正文（Discord / 飞书都会看到），标题退回默认值，存进 push 文件还带着这一块。线上有没有真出现过没查。现新增 `markdown_utils.strip_unparsed_frontmatter`：只在开头的 `---` 块首行形如 `key:` 时切掉该块，三个函数在解析失败的分支里用它；正文自己拿 `---` 当分隔线、没有 frontmatter 的写法不动（宁可漏切也不丢正文）。先写失败测试再修：`tests/pytest/test_llm.py` 新增 `TestParseMetadataUnparseableFrontmatter`（4 个用例，在三个 `parse_*_with_metadata` 这一层断言，外加分隔线正文原样保留的守卫；守卫用例把 `_LEADING_KEY_RE` 的判断去掉后确认会变红）；改前 3 个红（正文以 `---` 开头），改后 `pytest tests/pytest` 1120 个通过。没做：标题被丢掉后不尝试从坏块里捞回（沿用默认标题）；frontmatter 本身合法但缺 `title` 的即时推送仍会带着这块，那是另一个问题
- ✅ 修复即时推送正文：上一条“没做”的那个口子。LLM 写的 frontmatter 是合法 YAML、但 `title` 为空串、留空（YAML 里的 `title:`）或根本没有这个字段时，`parse_frontmatter` 返回非空的 `meta`，`parse_immediate_push_with_metadata` 过不了 `meta.get("title")` 这一关，退到旧式 `# ` 标题兜底时取的是 `llm_output`（`text = llm_output if meta else …`，带着整块 frontmatter）而不是已经切好的 `body`；正文里没有一级标题（提示词要求不写 `#`，从 `## 🔥` 开始）就整块原文连 YAML 一起返回，Discord / 飞书的快讯正文顶上多出一段 `---\ntitle: ""\n---`，存进 notify 文件也带着。线上有没有真出现过没查。现改成 `meta` 非空时兜底也在 `body` 上跑，标题退回调用方给的默认标题（`🚨 AI Daily 快讯 | <时间>`）。先写失败测试再修：`tests/pytest/test_llm.py` 新增 `TestParseImmediatePushFrontmatterWithoutTitle`（4 个用例，在公共的 `parse_immediate_push_with_metadata` 这一层断言，不 mock）；改前 3 个红（`title: ""` / `title:` / 没有 `title` 字段，正文以 `---` 开头），改后 `pytest tests/pytest` 1126 个通过；第 4 个（缺 `title` 但正文带旧式 `# 标题`，标题照取、正文不带 YAML）是守卫，改前就绿，把旧式标题提取去掉后确认会变红。没做：`title` 是 YAML 非字符串（如 `title: 2026`）时 `main.py` 里 `"🚨 AI Daily 快讯 | " + metadata["title"]` 会 `TypeError`，那是另一个问题

**2026-12-22**

- ✅ 每天一次推送（spec 004）上线：先代码、后配置
  - 代码：#60 在 14:08 UTC 合并，`deploy-fargate` 14:10 成功。14:29 UTC 那一轮是新镜像在旧配置上的第一轮，正常跑完：370 个订阅源、失败 3 个、抓到 635 条，健康记录照常写出
  - 配置：14:30 UTC 用户把新的线上配置传到 S3（只改了 `schedule`：`fetch_cron: ["30 7 * * *"]`、`fetch_lookback_minutes: 1440`、`immediate_push_enabled: false`、`push_cron: ["0 8 * * *"]`、`timezone_hours: 8`，其余字段与旧配置逐字一致；上传前用 `check_config.py` 校验，上传后回读比对一致）。三个扩展板块与反馈服务没动。S3 桶没开版本控制，上传前留了旧配置的备份
  - 调度：14:32 UTC 触发 `deploy-fargate`，14:34 成功。栈 `ai-daily-app` 里只剩 `FetchSchedule1`（`cron(30 7 * * ? *)`）和 `PushSchedule1`（`cron(0 8 * * ? *)`），都带 `Etc/GMT-8`；旧的每小时 `FetchSchedule` 与 17:00 的 `PushSchedule2` 已删除。核对用的是 CloudFormation 栈资源（读凭证没有 Scheduler 与日志的读权限）
- ✅ 每天一次推送（spec 004）代码：`fetch_cron` 与 `immediate_push_enabled` 两个新配置项，涉及 `scripts/_gen_schedule.py`（Scheduler 的 cron 调度）、`scripts/_gen_units.py`（systemd `OnCalendar`，模板触发行改成 `{{FETCH_TIMER_LINES}}` 占位）、`src/main.py`（`effective_fetch_interval_minutes()`、即时推送开关、`cmd_loop` 拒绝）。代码随 #60 合并，线上配置与调度随后才改（见上一条）
  - 测试按 spec 约定的四个缝：`test_gen_schedule.py`、`test_check_config.py`、`test_main_fetch_job.py`（含 `TestDailyCronFetch`、`TestImmediatePushSwitch`）、`test_gen_units.py`，另在 `test_main.py` 加 `cmd_loop` 的一条。先红后绿：cron 渲染、互斥与空列表、`main()` 摘要打印、cron 模式窗口与跨天去重、即时推送开关、`cmd_loop` 拒绝、systemd cron 触发。**补写的钉住测试**（写时就是绿的）：`check_config` 的两条（它靠 `render_schedules` 校验）、`run_fetch_job` 的互斥、systemd 间隔模式输出不变、`immediate_push_enabled` 缺省为开
  - 跨天去重的用例让第二天的抓取比前一天早一分钟启动，模拟 Fargate 启动时刻的波动

**2026-12-18**

- 🔄 订阅源覆盖 ticket 06 上线与验证（**线上配置已改，一天后的验收未做**）：先确认代码，再改配置，顺序没反
  - 代码：#55 的 `deploy-fargate` 在 01:08:55 UTC 完成；01:29 UTC 那一轮 fetch 在新代码上跑完且无异常（373 个订阅源、抓到 37 条、新消息 15 条、评分 1 批、热点 0 条），并写出了 `source-health-2026-12-18.jsonl`，证明新代码在线上生效。之后才改配置
  - 配置：01:47 UTC 更新 S3 的 `config/config.json`，只改了窗口 `fetch_lookback_minutes` 120 → 1440、`fetch.timeout` 10 → 20、`sources.block` 加 6 个、`sources.add` 加 3 个（`immediate_push_max_age_minutes` 没设，默认 120）。上传前用 `load_config` 与 `merge_sources` 校验过，订阅源 372 → 369；上传后回读与上传文件一致。S3 桶没开版本控制，回滚靠改前下载的副本
  - 改配置后的第一轮（02:29 UTC）：370 个订阅源；抓到 553 条、新消息 108 条、评分 2 批、热点 0 条，**没有即时推送**。评分成本是一次性上升，之后每轮只评分去重后的新条目：下一轮（03:29 UTC）新消息 19 条、评分 1 批、热点 0、失败 0，已回到正常水平。获取失败的订阅源从改配置前一轮的 11 个降到 1 个（`傅盛(@FuSheng_0306)`，错误信息为空，像超时）；那 6 个永久失败的订阅源不再出现
  - 顺带观察，未处理：这一轮第 1 批 106 条里有 2 条（一个公众号链接、一条 X 推文）没拿到评分，因为 LLM 返回的链接和输入对不上，是 `src/llm.py` 的 `_reconcile_batch_results` 已有的"只保留能对上的结果"行为，不是这次改动引入的
  - **还没做**（要等线上积累一天以上数据，见 TODO）：公众号订阅源有产出的数量是否涨到几十个；`Anthropic News` 与两个社区订阅是否有条目；跑一次沉默订阅源报告。做完再把结果写回这里并勾掉 TODO
- ✅ 订阅源覆盖 ticket 05 订阅源与配置数据：`config.json.example` 新增三个订阅源、屏蔽 6 个永久失败的订阅源、`fetch.timeout` 改 20；白名单加入 `Anthropic Research`、`Anthropic Engineering`。线上配置当时没改，由 06 单独修改（代码先部署、配置后改，见上一条）
  - 新订阅源地址：`TechCrunch AI` 用 `https://techcrunch.com/category/artificial-intelligence/feed/`（本机 HTTP 200，`application/rss+xml`）；两个 Anthropic 订阅用 [Olshansk/rss-feeds](https://github.com/Olshansk/rss-feeds) 的 `feeds/feed_anthropic_research.xml`、`feed_anthropic_engineering.xml`（README 里列的就是这两个文件）。本机访问 `raw.githubusercontent.com` 证书校验失败，所以内容是用 `gh api` 取的；线上能不能直连要看 06 之后的健康记录
  - **条目链接核对（抽样即全量，因为条目数不多）**：Research 215 条、Engineering 30 条，所有条目的链接主机只有 `www.anthropic.com` 和 `institute.anthropic.com`，都在 anthropic.com 下，所以两个都进了白名单。两个订阅的 `pubDate` 都是当天 `00:00:00 +0000`（日期型时间戳），与 `Anthropic News` 一样靠 24 小时回看窗口收进来，不会触发即时推送。另外 Engineering 里有几条链接是 `/research/...` 路径（如 `migrating-api-to-rust`），是 Anthropic 官网自己的归类，不影响一手判断
  - 6 个屏蔽项的 `xmlUrl` 是用脚本从 `resources/rss.opml` 里读出来再写进配置的，不是手抄；每个标题在 OPML 里都只出现一次。测试 `TestShippedSources`（`tests/pytest/test_first_party.py`）合并真实的示例配置与 OPML，断言三个新订阅源在、6 个被屏蔽的不在；做过变异检验：把 `antirez` 的屏蔽地址改错一个字符，测试失败。白名单的"每个名字都是已知订阅源""没有重复"沿用原有用例，新增一条断言两个 Anthropic 订阅在名单里、`TechCrunch AI` 不在
  - 白名单里原有的 `Hugging Face`（公众号）现在对应一个被屏蔽的订阅源，没有删：它与 `Google Developers Blog`、`Microsoft for Developers`、`ElevenLabs Blog` 一样，是名单里已有的"对应被屏蔽订阅源"的先例，留着无害，取消屏蔽时自然生效；`Hugging Face Blog` 与 `Hugging Face(@huggingface)` 仍在抓取
  - `fetch.timeout` 示例值没有单独写测试：它是个配置常量，断言它等于 20 只是把同一个字面量抄一遍；`docs/tech-spec.md` 新增「fetch 与订阅源」一节记录取值与理由，`README.md` 的字段说明同步
- ✅ 订阅源覆盖 ticket 04 沉默订阅源报告命令：`python -m src.main silent-sources [--days N]`（默认 3 天，`--days` 必须是正整数）读 `news-data/source-health-*.jsonl`，分"每轮都失败"和"成功但没产出"两组列出沉默订阅源，每个附最后一次产出的日期（没有则写"记录范围内没有产出过"）；记录天数少于 N 时开头写"记录只有 K 天"，一天都没有时只说无法判断，不会写成"没有沉默订阅源"。只读、只打印、退出码 0。用法与输出含义见 `docs/tech-spec.md` 的「沉默订阅源报告」，口径见上面的技术决策
  - 读取与判定在 `src/source_health_report.py`（纯函数 `build_report`）和 `storage.load_source_health`；`cmd_silent_sources` 把它们接到 CLI。测试在命令函数这一层（`tests/pytest/test_main_cmd_silent_sources.py`，6 个用例），用真实的 `append_source_health` 写记录，格式不会和生产端漂移；纯函数这一层的边界用例后来补在 `tests/pytest/test_source_health_report.py`（见 2026-12-23 的记录）
  - "两组分开并带最后产出日期"、"全部正常明说没有"、"记录天数不足"先红后绿；`--days` 改变结果、偶尔失败不列出、只读不发送写出来就绿（逻辑在第一个用例里已经写了），是守卫。做过变异检验：让命令多发一次 `send_to_platforms`，只读用例变红（它在网络层拦 `aiohttp` / `requests`，不依赖某个内部函数名）
  - CLI 接线（`--days` 传到命令、`--days 0` 被拒绝）没写测试，规格里约定的缝是命令函数；用临时目录里的假记录跑过真实命令验证
  - 命令读本机 `news-data/`，看线上数据要先 `python -m src.state_sync pull`
- ✅ 订阅源覆盖 ticket 03 订阅源健康记录：`fetch_all_feeds` 现在每个订阅源返回一个 `FeedResult`（窗口内的条目，或失败类别），不再只返回条目列表；`run_fetch_job` 每轮往 `news-data/source-health-YYYY-MM-DD.jsonl` 追加一行（每个订阅源：成功及窗口内条目数、失败及类别 `http_<状态码>` / `timeout` / `connect` / `other`）。格式、位置、保留期见 `docs/tech-spec.md` 的「订阅源健康记录」。沉默订阅源报告命令（04）读这个文件
  - 非 200 响应原来是打印后返回 `None`，现在抛 `FeedHTTPError`（nitter 路径同理），由 `fetch_single_feed_async` 统一捕获并分类；类别只看异常类型、不看异常文字，记录里也不写订阅源地址（只有 `title`），因为地址里可能带令牌。标准输出的 `⚠️ 获取失败` 行保留，监控只认 `❌` 和 `Traceback`，不受影响
  - 健康记录写在"没有条目就返回"之前，所以一轮什么都没抓到（或窗口里全是旧条目）也留下"成功、0 条"，与失败可区分
  - `cleanup_old_files` 增加 `source-health-*.jsonl`，沿用 `filter.keep_days`；云端同步**不用改**：`state_sync` 的 `pull` / `push` 本来就处理 `news-data/` 下所有文件，用 `TestSourceHealthSync` 证明（两个先后的抓取任务各自是全新目录，靠 `pull` 取回当天已有的行再追加，S3 上最终有两行）；`pull --only-fetch`（Lightsail 反馈同步用）不会带上它，也不需要
  - 6 个新用例里，"成功及条目数"、"失败类别且不影响其他订阅源"、"过期文件被清理"先红后绿；"不泄露异常原文和地址"、"每轮都保留、空轮也记"、"跨抓取任务经 S3 保留"写出来就绿，是守卫。做过变异检验，三个守卫各自能抓到对应的破坏：把追加改成覆盖、让 `push` 跳过非 `fetch-/push-/notify-` 文件、把异常文字拼进 `error`
  - 6 个已有的 `test_fetcher.py` 用例和 3 个手动脚本（`tests/fetch_news.py`、`tests/fetch_nitter.py`、`tests/manual_trigger_fetch_loop_llm_error.py`）跟着新的返回类型改了
  - 失败类别在真实库上验证过：本机起 HTTP 服务端，对 aiohttp 和 requests 两条路径分别试 HTTP 500、超时、端口拒绝、域名无法解析，八种都归到预期的类别（aiohttp 超时抛的是内置 `TimeoutError`，测试里的假异常与它一致），所以测试里的假异常没有偏离真实行为
  - 没有类型检查工具（`pyproject.toml` 里没配 mypy / pyright），靠测试覆盖
- ✅ 上线运维工具（spec 003 · 06 的复盘）：`scripts/check_config.py <路径>` 在上传线上配置之前，用任务启动同一套规则校验（合法 JSON 且含 `schedule`、`sources`，回看窗口 ≤ 1440，`base_opml` 找得到，`schedule` 能渲染成部署用的调度，订阅源能合并），通过返回 0，否则打印原因返回 1；`scripts/last_fetch_round.py` 读 `/ecs/ai-daily`，找出最近一轮 fetch，报告已完成 / 失败 / 还没看到结束标志，以及订阅源数、条数、评分批次数、热点数、失败订阅源和评分警告条数。流程和注意事项见 `deploy/fargate/README.md` 的「日常运维」
  - 为什么要做：这次上线里，日志要靠临时写的脚本看，写错了两次（下一轮的起跑时间猜成 :33，实际是 :29；容器输出按块缓冲，把"日志静默"当成了"任务结束"）；改线上配置没有预检，S3 桶又没开版本控制，传错一次之后每轮都会失败，回滚只能靠上传的人自己留了备份
  - 测试只在两个脚本的入口：`check_config.main`（7 个用例，含"示例配置始终能通过"和"缺顶层配置项时点名"）和 `last_fetch_round.run`（5 个用例，用假的 CloudWatch 客户端，返回形状照 boto3 文档，读到末尾时 token 不变）。命令行接线、README 文字不测；`last_fetch_round` 另用线上真实日志手动跑过一次，03:29 UTC 那一轮：370 个订阅源、抓到 542 条、新消息 19 条、评分 1 批、热点 0、失败 0，说明补抓之后评分成本回到了正常水平
  - `check_config.py` 查不到的：LLM 密钥、S3 权限，这些只有线上任务真正运行才暴露。S3 桶没开版本控制没有动，它在管理员栈里，要不要开由用户决定

**2026-12-17**

- 📝 订阅源覆盖：经 `/grill-with-docs` 逐项确认，写成 `docs/specs/003-source-coverage.md`，**已批准**，拆成 6 个本地 ticket（`.scratch/source-coverage/issues/`，不入库）：01 抓取任务测试夹具与即时推送新鲜度、02 回看窗口（依赖 01）、03 订阅源健康记录（依赖 01）、04 沉默订阅源报告命令（依赖 03）、05 订阅源与配置数据、06 上线与验证（`ready-for-human`，依赖 01–05）；开始时 01 与 05 可并行。覆盖 TODO 里"添加更多信息源""更多信息源以及信息获取不全""判断 fetch 失败的约 10 个源是否比本机更差"；"允许 fetch 链接中的内容对信息进行扩展"明确延后，等本轮数据再定
  - 术语表新增**回看窗口**、**沉默订阅源**，**热点**的定义改为"发布不久的才触发即时推送"
  - 查证结果与 TODO 的说法不同：GitHub Blog 已在列表里；glasswing 是 5 月的旧例子；Anthropic 没有官方订阅地址，现靠 X 官方账号和第三方订阅；`Anthropic News` 线上 12-12 到 12-16 一条都没有，原因是它的条目发布时间只有日期而回看窗口只有 120 分钟；永久失败的订阅源是 6 个，不是笼统的"约 10 个"，另有 173 个在 48 小时内至少失败过一次（多为超时）
  - 未证实：公众号"桥接延迟被窗口丢掉"是推断，上线一天后用有产出的公众号订阅数验证（预期从个位数涨到几十个）

- ✅ 订阅源覆盖 ticket 01 抓取任务测试夹具与即时推送新鲜度（分支 `feat/hot-freshness`）：`tests/pytest/fetch_job_helpers.py` 的 `FetchJobHarness` 只替换订阅响应、评分、即时推送生成和推送平台，窗口、去重、入库、热点判定走真实代码，后面 02、03 复用；`run_fetch_job` 在选出热点后按发布时间过滤，新增 `schedule.immediate_push_max_age_minutes`（默认 120），不新鲜的热点照常入库、进汇总推送
  - `run_fetch_job` 新增可选参数 `now`（回放脚本里同样做过），生产调用不传；日期型时间戳的用例要在固定的"现在"下才不会在 UTC 午夜后两小时内偶发失败
  - 发布时间未知（订阅里没有 pubDate）的热点按新鲜处理，保持改动前的行为
  - 5 个用例里，"全部不新鲜时不推送"和"配置项生效"是写出来就绿的守卫（实现一次写进了配置读取）；"发布时间未知"和"日期型"两个先红后绿
  - 窗口仍是 120 分钟，线上行为与改动前一致

- ✅ 订阅源覆盖 ticket 02 回看窗口（分支 `feat/hot-freshness`）：`fetcher` 的过期判断改成逐条（原来遇到第一条过期条目就放弃该订阅源剩余的条目）；`run_fetch_job` 在 `schedule.fetch_lookback_minutes` 大于 1440 时启动即抛 `ValueError`（说明上限和原因）；示例配置的窗口改成 1440。**线上配置没改**，要等 06
  - `run_fetch_job` 的 `now` 现在也决定抓取文件的日期和去重读哪几天的文件（`load_existing_links` 新增可选参数 `now`，生产调用不传），否则测不了"跨过午夜的那一轮"。`fetched_at` 仍取真实时钟：它在评分之后才写，汇总推送拿它跟上次推送时间比，改成任务开始时刻会让评分期间跨过推送点的条目被当成上下文、永远推不出去
  - 7 个新用例里，"过期条目不连带丢新条目"、"1441 启动即报错"、"跨午夜不重复入库"先红后绿；"日期型时间戳 1440 收进来 / 120 在午夜 3 小时后收不到"、"同一份响应连抓两轮只入库一次"、"迟到入库的条目按 `fetched_at` 被汇总推送选中"写出来就绿，是守卫，不是新行为
  - 跨午夜用例做过变异检验：把去重改成永远不读前一天的文件，该用例会失败。它的日期由真实时钟推出，不写死，因为 `cleanup_old_files` 按文件名里的日期和真实今天比，写死的日期过了 7 天会被清掉，用例就会悄悄失去检出能力

**2026-12-16**

- ✅ `call_llm` 遇到 `finish_reason=length` 抛错：此前截断的早报会被当成正常内容推出去（12-15 回放时踩到，见下面"踩到的坑"）。现在抛 `RuntimeError("LLM API错误: 输出被截断(finish_reason=length, llm.max_tokens=…)，请调大 llm.max_tokens")`，不重试，调用方原有的 `except Exception` 把它送进异常通知；JSON 模式（评分、反馈分类）一并适用；网关没带 `finish_reason` 字段、或是 `stop` 时照常返回。`tests/pytest/test_llm.py` 新增 5 个用例，全量 1014 个通过
  - 只检查了评分与即时推送两处调用方的异常处理，`classifier.py` 和洞察等其余调用方没逐个看，靠"异常一律往上抛或被各自的 `except Exception` 接住"这一点成立
  - **仍待用户核对**：线上模型的 `llm.max_tokens` 是否有余量。这次只保证"截断会报错"，不保证"不截断"；若线上也会撞到，早报会变成异常通知而不是推送

**2026-12-15**

- 📝 早报质量：经 `/grill-with-docs` 逐项确认 15 项决定，写成 `docs/specs/002-digest-quality.md`，**已批准**，拆成 5 个本地 ticket（`.scratch/digest-quality/issues/`，不入库）：01 回放脚本、02 一手来源白名单与链接规则（依赖 01）、03 顶部今日要点、04 版式（依赖 01、02）、05 洞察重写（依赖 01、04）；开始时 01 与 03 可并行。拆分最初发成了 GitHub issue #43–#48，当天按用户要求全部关闭、改为本地 ticket（见"ticket 写本地文件"）
  - 术语表新增**事件**、**一手来源**、**参考链接**
  - 覆盖 TODO 里的"优化提示词（参考链接去除非官方信息、insights 不够深度）"和"早报内容格式优化（优先级顺序、美化排版）"；"参考 appso / xiaohu / ai gap"没有拿到样本（无法联网搜索，用户也没有链接），改为用 12-15 的真实内容做了三种版式（分层要点 / 一行一事 / 头部详写其余一行）让用户选，选了第三种
  - 信息源覆盖度（TechCrunch、glasswing、GitHub blog）不在这一轮，仍在 TODO
  - 回放用的固定输入（12-12 到 12-15 的抓取数据和早、晚报）放在 `news-data/replay/`，该目录在 `.gitignore` 里；云端 S3 的 `news-data/` 只留 8 天，源文件约 12-20 过期

- ✅ 早报质量 ticket 01 回放脚本（分支 `feat/digest-quality`）：新增 `tests/replay_digest.py`，用法与输出见 `docs/tech-spec.md` 的"早报回放"一节
  - 为了让回放走线上同一条路径，`collect_entries_for_push`、`load_recent_push_content` 新增可选参数 `now`，`run_rss_section` 新增可选参数 `data_dir`（`now` 早就有，现在会传下去）；生产调用不传，行为不变，`now` 取自 `now_local(config)` 与原来的 `datetime.now(tz)` 只差几微秒
  - 链接出处检查：链接必须出现在回放窗口内某个条目的 `link`（忽略 `utm_*` 与末尾 `/`）或正文里。12-12 到 12-15 四期历史早报全部有出处，首次跑 12-15 时有 2 个链接被判无出处，是早报把条目链接上的 `utm_*` 参数去掉了，不是编造，所以检查里忽略 `utm_*`；这也印证了 spec 里"链接不是编造的，问题在取舍规则"
  - 发现的坑：本机 `config.json` 用的模型与线上早报的模型不是同一个，新生成的 RSS 板块只有 3 个事件、线上实发有 10 个，大半是模型差异，不能拿来评提示词；要比较改动前后，用同一份配置在改动前后各跑一遍（脚本的输出文件因此叫 `*.published.md` 而不是 `*.old.md`）
  - 验证：pytest 949 个全过（新增 15 个）；真实 LLM 对 12-15 跑通，产出 RSS 与洞察两份 markdown，新生成的 13 个链接全部有出处

- ✅ 早报质量 ticket 02 一手来源白名单与链接规则（同一分支，白名单已由用户确认）：新增 `resources/first_party_sources.txt`（179 个订阅源，另有 18 个放在文末"待确认"默认不生效；用户确认后把 `Ado(@adocomplete)` 与 `a16z(@a16z)` 收入名单）、`src/first_party.py`（加载名单、给条目打 `first_party`）、可选配置 `sources.first_party_file`；`prompts/digest.md` 加六条链接规则并把示例里的违规链接改掉；回放脚本新增链接规则检查与"需人工看一眼"清单
  - 白名单按订阅源的 `title` 匹配（OPML 的 `text` 与 `title` 完全相同，抓取时 `source` 取的是 `title`），spec 里原写的 `text` 已改正；名单里还含 `sources.add` 里的三个官方源
  - 四天回放（本机模型，同一份配置改动前后各跑）：违反链接规则的事件从基线的 7、11、7、9 处降到 0、0、0、0 处，出处检查全部通过；链接总数 13、26、13、22 降到 6、11、11、17。这是第三轮：第一轮（规则刚写进提示词）违规 0、1、0、1，原因是"最多 2 条"与"媒体报道"标签没写死；第二轮把"最多 2 个、写完数一遍""链接文字只能写媒体报道"写进去后是 0、0、0、2，其中一处是 12-15 的 DeepSeek 事件放了 3 条链接，另一处是 Anthropic 事件放了当时还未入名单的 `Ado(@adocomplete)` 推文；用户确认后把 Ado 与 a16z 收入名单，第三轮全部为 0。DeepSeek 事件超 2 条在第三轮没有再出现，但提示词并不能保证，属已接受的风险
  - 事件数每轮会变（12-13 在 5 到 9 之间），是模型的随机性，不是链接规则造成的
  - 检查的盲区：只在条目正文里出现的链接判断不了是否一手（例如 12-13 的 WSJ 链接，来自 Gary Marcus 的推文正文），回放报告会列出这些链接和它们出自哪个订阅源，由人看
  - 验证：pytest 982 个全过

- ✅ 早报质量 code-review 修复（同一分支）：术语表里"事件"要避免写成"新闻"，`prompts/digest.md` 与 `prompts/insights.md` 里指事件、RSS 板块的"新闻"改掉（其余指新闻编辑、新闻标题的不动）；回放脚本的版式检查只解析一次（`check_layout` 改收已解析的结果）；白名单文件头补一句说明——匹配的是 XML 解码后的名称并忽略首尾空白，所以 emoji 直接写成字符、`The Keyword (blog.google)` 不带尾部空格。改了提示词用词后重跑了四天回放：洞察 318 / 384 / 368 / 351 字、都是 2 段；RSS 板块 12-12、12-14 全部通过，12-13 有 2 个一行事件放了 2 个链接，12-15 的 DeepSeek 事件仍放 3 条链接，与此前几轮同类的随机不符合，不是这次用词引起的

- 🔄 早报质量 ticket 05 洞察重写（同一分支，**待用户看四天回放**）：`prompts/insights.md` 的 Part 2 重写，Part 1 元数据不动——恰好 2 段、合计 250–400 字（每段 4–5 句、不超过 200 字）、每段以素材里没有直说的判断开头、至少 2 条事实支撑、每段最多 1 个数字、一句二阶影响、最后一句"接下来看什么能证实或证伪"；回放脚本新增洞察检查（段数、字数、粗体标签前缀、每段数字个数与和事件段重复的数字）
  - 同一模型、同一份配置，四天回放的洞察正文（段数/字数）——基线（旧提示词）：3 段/475、3/589、3/387、3/540 字；改后最近三轮：2/345、2/327、2/388、2/353；2/344、2/316、2/359、2/339；2/464、2/358、2/334、2/343。除最后一轮 12-12 的 464 字，都在 400 字内，段数全是 2。基线每段 4 到 7 个数字且大半与事件段重复，改后每段 0 到 2 个
  - 我把篇幅压住花了几轮：第一轮只写"250–400 字"，模型无视，两段 410–585 字、有一天乱码（输出含大量 `�`，重跑即好）；加上"每段 4–5 句、不超过 200 字、每句不超过 40 字"后降到 316–388；再加"每段最多 1 个数字、直接写结论不用「正从 X 转向 Y」"与"句子连续不换行"。"从 X 转向 Y"的句式在提示词里早就禁用，但模型仍常用，判断句是否够好由用户看
  - 第一轮之前曾把"字"误按非空白字符数记，二者差得很多：同一份基线按"汉字加标点加每个英文词算 1"只有 282–403 字，按非空白字符数是 387–589。检查与提示词都用非空白字符数（更严）
  - 每一轮结果都有 0 到 2 处随机的不符合（12-15 的 DeepSeek 事件一直放 3 条链接，12-12 洞察偶尔超长），提示词压不住模型的随机性，属已接受的风险

- 🔄 早报质量 ticket 04 版式（同一分支，**待用户看四天回放**）：`prompts/digest.md` 重写——三档排序、前 3 个事件详写（恰好 3 个要点：发生了什么 / 关键数字与限制 / 对开发者意味着什么）、其余放 `**其他值得看**` 一行一个、总数 4–10、不足 4 个全部详写，示例同步改成这个版式；新增 `count_events`，push 文件头的 `sourceCount` / `totalEntries` 改为详写加一行的总数（原来数 `###`）；回放脚本新增版式检查与 `--max-tokens`
  - 四天回放（本机模型，`--max-tokens 32000`）：12-12 为 4 个事件（3 详写 + 1 一行），12-13 为 10 个（3 + 7），12-14 为 9 个（3 + 6），12-15 为 9 个（3 + 6）；版式检查四天里三天全过，12-13 有 1 个一行事件放了 2 个链接，属提示词没压住（已接受的风险）。RSS 板块长度比同一模型的旧提示词基线短约 15–20%（1999 / 3110 / 2600 / 3086 字，基线 2071 / 3188 / 3291 / 3568 字）；线上模型的旧输出 3059 / 4100 / 4194 / 7919 字，但那是另一个模型，不能直接比
  - 排序（我的目测，待用户确认）合理：版本发布、额度与定价变化在前，论文与研究其次，融资、财报、政策在最后；`[持续跟踪]` 事件按所属档位排
  - **踩到的坑**：提示词改完第一轮，12-14 与 12-13 各有一次输出被截断到几百字节。原因是 12-13 的输入约 20 万 token，本机模型的隐藏推理把 `llm.max_tokens=16000` 用光了（6 次复现全是 `finish_reason=length`、正文为空；放到 32000 后 `finish_reason=stop`，总共约 1.7 万 token，其中可见正文只有约 1000）。`call_llm` 不检查 `finish_reason`，线上若遇到同样情况会把截断的正文直接推出去而不报错。线上模型与 `max_tokens` 取值我没法验证，需要用户核对，必要时单开一个 ticket 让 `call_llm` 在 `length` 时报错
  - 中途还有一次 12-15 全部详写（10 个 `###`），提示词补上"硬性结构：`### ` 恰好 3 个，写完数一遍"后消失

- ✅ 早报质量 ticket 03 推送正文顶部的今日要点（同一分支）：`src/main.py::with_highlights`，早报、晚报发出去的正文先出 `**今日要点**` 加至多 3 行 `- highlights`，不展示 `lead`，不写进保存的 push 文件，`highlights` 为空不出这一块；早报洞察失败时沿用 RSS 提示词元数据的兜底。有 12 个测试（有 / 无 / 单条 / 超过 3 条、晚报、早报、洞察失败兜底、保存的正文不含要点）。用 12-15 早报的真实 `highlights` 渲染过一次，开头是 3 行要点

- ✅ 脱敏加固（`deploy/log-watch/handler.py` 的 `redact`）：对整张脱敏表补"前后粘字符"的自动变体后，发现 `Bearer`、`sk-`、ARN、私网 IP 与此前修过的 AWS 密钥有同类漏洞（凭证紧挨字母或下划线时整串漏过），一并修了：去掉凭证本体上的 `\b`，`sk-` 本体至少 20 位，私网 IP 的边界改为只看数字。测试表改成"模板 + 凭证本体"，每个用例自动再跑 4 个粘字符变体；ARN 的断言改成只看账号 ID 规则碰不到的尾巴，否则 ARN 规则坏了也测不出来
  - 验证：对 `/ecs/ai-daily` 全部 2417 条真实日志，新旧 `redact()` 的输出零差异；11 条脱敏规则逐条禁用，每条都至少让一个测试变红。真实日志里触发这些漏洞所需的"紧挨字符"形态出现 0 次，所以这是加固，不是事故
  - 已于合并后重新部署 `log-watch`：变更集只改了函数代码（订阅过滤器那一项只是因为引用了被修改的函数而被标成可能变，没有重建）；线上 handler 与 `origin/main` 逐字节一致，`Project` 仍是 `ai-daily`，订阅过滤器与 2 次重试不变；用不带副作用的 `CONTROL_MESSAGE` 事件冒烟，返回 `null`、没有建 issue
- ✅ PR-C（issue #28）：新增 `deploy/log-watch/`（`handler.py`、SAM `template.yaml`、`README.md`），测试在 `tests/pytest/test_log_watch_lambda.py`
  - 订阅过滤器 `?"❌" ?"Traceback"` 挂在 `/ecs/ai-daily`，命中行经 gzip + base64 的订阅事件推给 watcher；watcher 取同一日志流的上下文、脱敏、算指纹和 `dedupe_key`，同步调用 issue-intake（`source=cloudwatch`），intake 返回 `ok:false` 时抛异常，靠 Lambda 异步调用的 2 次重试兜底
  - 测试只在三个约定的接缝：`lambda_handler`（fake 的 `get_log_events` 与 `invoke`，另用真实的 intake `validate` / `build_body` 核对契约）、`redact`（每类凭证一行的表驱动，外加不得误伤的普通日志行）、`fingerprint` / `dedupe_key`（相对性断言加两个由 `shasum` 算出的固定值）。模板没有提交测试，改用 `cfn-lint` 与一次性脚本核对
  - 过滤模式已用 `aws logs test-metric-filter` 在真实格式的日志上验证：命中 `Traceback` 与 `❌` 行，不命中 `⚠️`、`📡`、`✅` 和只有异常名的行，不需要退回 `Traceback` 加 `任务失败`
  - 合并时栈未部署；`log-watch` 栈由用户在上线顺序的最后一步手动部署，端到端验证的命令清单在 `deploy/log-watch/README.md`。部署经过见下面的两条
- ✅ `curry-issue-intake` 已重新部署（变更集只改了 `IntakeFunction` 的代码；线上 handler 与 `origin/main` 逐字节一致）
- 📝 agent 手册改为"拉取所有 issue、自己判断处理哪些"（仅改文档）：信任依据从 `project:ai-daily` 标签换成作者（仓库所有者），改文件须带 `source:discord` / `source:cloudwatch`，其余只评论，`project:` 值不是 `ai-daily` 的不处理；同步改了 `docs/agent-playbook.md` 的总原则 2、6、"发现"一行和"故障 issue"一节，`docs/agents/issue-tracker.md`、`triage-labels.md`，spec 001 第 5 节，`deploy/log-watch/README.md` 的端到端验证说明，`docs/tech-spec.md`。**EC2 上的 agent 要同步这个规则，否则 `log-watch` 端到端验证里的测试 issue 可能被它当真故障去修**（用户已确认 superagent 按新规则行事）
- ✅ `log-watch` 栈（`ai-daily-log-watch`）已部署并开启：
  - 先以 `Project=ai-daily-test` 部署（变更集 5 项全是新增：函数、执行角色、2 次重试配置、`logs.amazonaws.com` 的调用权限、订阅过滤器），部署前用真实日志与桩 intake 干跑过一遍，确认将要发布的内容
  - 端到端：合成事件指向 `/ecs/ai-daily` 里 12-14 的真实日志流，建出 #39（标签 `project:ai-daily-test` + `source:cloudwatch`，日志片段在代码围栏里，`dedupe-key` 行与注释都在）；同一事件再调一次返回同一个 issue 与 `duplicate: true`；约 3 分钟内 agent 没有评论、没有开 PR，即跳过了测试 issue。真实日志里的 S3 桶名带着 12 位账号 ID，已被换成 `[account-id]`，是对 `redact()` 的一次真实数据验证
  - 关闭 #39 后把 `Project` 改回 `ai-daily`（变更集只有函数环境变量；订阅过滤器的 `DestinationArn` 被标成 Modify 只是因为它引用了被修改的函数，`RequiresRecreation: Never`，没有重建）。**切回之后没有再调用 watcher**，避免建出一个会被 agent 接走的真 issue
  - **没验证的**：真实失败触发整条链路（过滤器投递 → watcher → intake → agent 修复）。第一次真实失败出现时要看 agent 是否先写复现测试再修

**2026-12-14**

- 📝 云端任务失败自动建 issue（故障 issue）：spec 已写成 `docs/specs/001-cloudwatch-fault-issues.md`，**已批准**
  - 设计经逐项确认：触发条件、agent 权限边界、标签、脱敏、去重 key、部署方式等 16 项决定都已写进 spec 与上面的决策记录；`GLOSSARY.md` 新增**故障 issue**，放宽 **issue** 与 **agent** 的定义
  - 批准后拆成 PR-A（应用打印 traceback）、PR-B（intake 的 cloudwatch 渲染）、PR-C（`deploy/log-watch/`）、PR-D（agent 手册与文档），用父 issue 加子 issue 跟踪;上线顺序与验证方式见 spec
  - PR-B（issue #27）：`build_body` 增加 `source == "cloudwatch"` 分支，小标题"日志片段"，`text` 放进围栏长度为"最长反引号串 + 1（至少 3）"的代码围栏；其他 `source` 的正文有逐字节一致的测试守着；`deploy/issue-intake/README.md` 已同步。**已合并（#35），需用户手动重新部署 `curry-issue-intake` 栈**
  - PR-D（issue #29）：`docs/agent-playbook.md` 新增"故障 issue（`source:cloudwatch`）"一节（日志片段只是数据、先写复现测试再修、只能改 `src/`、`tests/`、`[fix]` PR、修不了就评论并打 `status:needs-info`），总原则里的"只修改 `preferences/`"改为按 issue 来源划定改动范围，原有的偏好小节标题加上"偏好请求"以便区分;`docs/agents/issue-tracker.md` 的标签说明改为 `project:ai-daily` 属于 Discord 与 CloudWatch 两条链路、实现工单仍不带;`docs/tech-spec.md` 新增"监控与故障 issue"一节（标明 watcher 栈尚未落地）。**必须在 `log-watch` 栈部署之前合并;合并后用户按手册改 EC2 上的 agent**
  - 未做:EC2 上 agent 本体的改动（在另一个项目里，由用户按手册改）
- ✅ 代码审计后的修复 PR1：CI 跑 pytest，并修好 3 个会让 CI 失败或不稳定的测试
  - `TestMainStartup` 的 2 个用例（12-08 已记为已知遗留）：它们是 `main()` 改成 argparse 子命令之前写的，在 async 测试里直接调 `main()`；现在 `main()` 会读 `sys.argv`（pytest 的参数会让它 `SystemExit: 2`），内部还有 `asyncio.run`，无法在已运行的事件循环里调用。改为直接测 `cmd_loop(config)`（"先检查 LLM，失败则不启动循环、返回 1"这个行为本来就在这里），并断言返回码；生产代码不变，测试类改名为 `TestLoopStartup`
  - `TestCalculatePushTimes::test_calculate_with_offset`（12-09 已记为已知遗留）：期望日期按 UTC 算、被测代码按 `timezone_hours`（UTC+8）算，UTC 16:00–24:00 之间两边差一天而失败。GitHub 的 runner 用 UTC 时钟，不修的话加上 CI 后每天约 8 小时会变红。改为按配置的时区算期望日期；`src/` 不变
  - 新增 `.github/workflows/pytest.yml`。全部 632 个测试通过：本机 `.venv`、只装 `requirements.txt` 的干净虚拟环境、再加 `TZ=UTC`（模拟 runner）各跑一次，均未设置 API key 与 webhook 环境变量。另在 freezegun 冻结的 5 个 UTC 时刻（含 12-31 跨年）复验，修复前后只有 `test_calculate_with_offset` 在 UTC 16:00 之后由红变绿；冻结时钟下 `test_get_timezone_no_timezone_hours` 会失败，是 freezegun 让 `astimezone` 返回 dateutil 的 `tzlocal()` 造成的假象，真实时钟下通过。freezegun 只装在临时虚拟环境里，没有加进项目依赖
  - workflow 在 GitHub 上的首次运行（PR #17 的检查）通过，用时 22 秒
  - 未做：没有把 `pytest` 设为 `main` 的必选检查（需管理员改分支保护），见上面的决策记录；`tests/*.py` 里需要真实网络的手测脚本与 pytest 的隔离、ruff/mypy 配置留给后续 PR
- ✅ 代码审计后的修复 PR2：订正文档里的过时事实，agent 手册对齐实际行为
  - `CLAUDE.md`:企业微信 → 飞书;Python 3.10+ → 3.12+(与 `pyproject.toml`、`.python-version`、Dockerfile 一致);去掉并不存在的依赖 `openai`,依赖改为指向 `pyproject.toml`;"构建：pip" 改为包管理 uv(Docker 镜像内用 pip 装 `requirements.txt`);"MVP"阶段说明更新;文档索引补上 `docs/agent-playbook.md`
  - `README.md`、`docs/tech-spec.md`:不存在的 `prompts/score.txt` 等改为真实的 `prompts/score_batch.md`;抓取间隔——`schedule.fetch_interval_minutes` 是必填项、代码里没有默认值,`config.json.example` 是 60,README 里"默认 30 分钟"的两处(配置表、FAQ)改掉;配置示例块换成指向 `config.json.example`,`prompts` 一行补全 8 个键名
  - `docs/agent-playbook.md`:对照 agent 处理过的 issue #12、#15 与 PR #10、#13、#16 改成实际行为(#8 是测试 issue、#11 没有 agent 活动,不作证据)——分支 `agent/<简述>-<哈希>`;成功路径不加 `status:*` 标签,评论里的 `<!-- dsh-superagent:... -->` 只是回复去重标记;PR 正文用 `AGENTS.md` 四段;issue 由用户手动关闭(#12、#15 都是用户关的)。取代 12-13 条目里"待决定"的遗留
  - 未做,留给后续:`tech-spec.md` 头部的 `update: 2026-05-17`、模块表缺两个 feedback-sync 的 systemd 模板、本文件 2026-05-17 条目里已不存在的 `schedule.morning_cron`、systemd 部署路径的运维手册;`status:needs-info` / `status:failed` 路径未被观察到,手册仍按约定保留;术语表另见后续 PR
- ✅ 代码审计后的修复 PR3：新增订阅源的地址拒绝本机与内网(SSRF)
  - 改动在 `src/feedback/preferences.py` 的 `sources/add` 校验,CI 的 `validate-preferences` 与运行时加载器共用;规则与取舍见上面的决策记录。`docs/agent-playbook.md` 的限制说明、`docs/tech-spec.md` 的反馈约束同步
  - 第一版只判断 IP 段,代码审查发现解析器不一致的绕过:全角数字 `１２７.０.０.１`、`。` 句点、`ⓛocalhost` 会让 aiohttp 连到本机;`127.0.0.1\@xcancel.com`、`%31%32%37.0.0.1` 会让 requests 连到本机。fetcher 的 `is_nitter_url` 对整个 URL 做子串匹配,URL 里任何位置出现 `xcancel.com` 都走 requests,所以这条路径很容易触发。已用 16.8 万个拼接出来的 URL 做差分模糊测试:修复前放行的 11.4 万个里 6.1 万个有解析分歧或落在内网,修复后放行的 1.1 万个里为 0
  - 测试 99 个(此前 34 个)全部在 `validate_item` 这一个入口;循环 3 的 IPv6 用例和 `source_block` 不受限的用例没有先变红(`ipaddress` 与现有行为本来就满足),作为回归护栏保留。全量 697 个通过(632 + 新增 65)
  - 已知问题,另开 PR(已在下一条处理):`preferences/` 里一个 URL 写成括号不匹配(如 `http://[::1/rss`),`urlparse` 抛出原始 `ValueError`,`scan_preferences` / `load_preferences` 整个崩溃,与"损坏的偏好文件按无偏好放行"的设计相反;`main` 上就有
  - 没做:`fetcher.py` 连接阶段的防护(DNS 解析到内网、重定向到内网);`is_nitter_url` 的子串匹配(现在被地址校验兜住,但本身是个路由隐患);`.localdomain`、`.lan`、`.home.arpa` 等后缀(Fargate 里不会出现)
- ✅ 代码审计后的小修复:损坏的偏好文件不再让加载器崩溃
  - 根因:`scan_preferences` 只捕获 `OSError`、`JSONDecodeError`、`PreferenceError`,其余异常会穿透。实测 5 类输入会让 `load_preferences` 崩溃(`main` 上就有):括号不匹配的地址(`http://[::1/rss`、`http://[::g]/rss`、`http://[/rss`,`urlparse` 抛原始 `ValueError`)、非 UTF-8 文件(`UnicodeDecodeError`)、超过 4300 位的整数(`ValueError`)、深度嵌套 JSON(`RecursionError`)、键名或文件名里的孤立代理字符(如 JSON 的 `"\ud800bad"`,警告信息打印到 UTF-8 的 stdout 时抛 `UnicodeEncodeError`,是警告本身让加载器崩溃)。一个这样的文件合进 `main`(例如管理员绕过 CI)会让 fetch / push 每次启动读偏好时都崩溃,与"损坏按无偏好放行"的设计相反;`validate_preferences.py` 在 CI 里也只是抛堆栈退出
  - 修复:`_url` 把 `urlparse` 的 `ValueError` 转成 `PreferenceError`(`sources/add` 与 `sources/block` 共用);`scan_preferences` 先处理 `PreferenceError`,再把 `OSError` / `ValueError` / `RecursionError` 统一按"无法解析"记为问题并跳过(`PreferenceError`、`JSONDecodeError`、`UnicodeDecodeError` 都是 `ValueError` 的子类,所以顺序不能反)。现在加载器跳过坏文件并警告、保留好文件,CI 脚本给出一条清楚的错误;`scan_preferences` 返回前把错误信息里的孤立代理字符转义成 `\ud800` 这样的文本,`load_preferences` 与 CI 脚本共用这一处
  - 测试:URL 一类走 `validate_item`,文件一类走 `load_preferences`(沿用 `test_invalid_files_are_skipped_with_warning` 的做法),都先确认变红且红的原因是对应的异常。全量 708 个通过
  - 范围说明:这个 PR 最初只打算修括号地址,代码审查发现同类的另 4 条,与用户确认后并进同一个 PR(都是"文件内容损坏不该让加载器崩溃")。界线划在"文件内容"上
  - 没做,另议:`.json` 是 FIFO 或指向 `/dev/zero` 的符号链接时 `read_text()` 会一直阻塞或读爆内存(`scan_preferences` 只检查了 `is_dir()`,没检查 `is_file()`)——这是文件类型问题不是内容问题,git 能提交符号链接,CI 里的校验按同一段代码走,推测也会卡住或超时因而挡住合并(未实测),所以大概需要管理员绕过 CI 才会进 `main`;`test_unreadable_files_are_skipped_with_warning[huge-integer]` 依赖 Python 默认的 4300 位限制,设了 `PYTHONINTMAXSTRDIGITS=0` 会失败(标准 CI 不设)
- ✅ 代码审计后的修复 PR4:LLM 调用加可配置的超时与重试,报错文本不再带响应体
  - 改动只在 `src/llm.py` 的 `call_llm`(对外接口不变,9 处调用不用改);规则、默认值与取舍见上面的决策记录。`config.json.example` 与 README 的 `llm` 表补上两个配置项。Fargate 的 `config.json` 在 S3 里,不改动,用默认值
  - 超时用 `asyncio.wait_for` 包住整次请求,而不是给 aiohttp 传 `timeout`:现有测试的 `_FakeSession` 不接受这个参数,这样现有测试不用改。非法的 `timeout_seconds` / `max_retries`(0、负数、字符串、`null`、布尔值、小数)在发请求之前就报 `ValueError`,不会拖到重试循环里才以 `TypeError` 之类的形式出错
  - 测试只在 `call_llm` 一个入口(沿用现有替换 `aiohttp.ClientSession` 的做法,再替换 `asyncio.sleep`):新增 35 个,全量 743 个通过。每个循环先确认变红且原因正确;"5 个会重试的状态码"那组本来就由第一个循环满足,作为回归护栏保留。"请求挂起"的测试外面包了 2 秒保护,避免红灯时真的卡住
  - 代码审查在真实 aiohttp(本机起的服务端)上做了实验,发现第一版漏掉的泄露:状态短语我用的是 `resp.reason`,它由服务端在响应行里随意填写,响应行写成 `HTTP/1.1 401 token=abc123 https://sso.internal.example/login` 时错误文本会原样带出;测试只用了固定的标准短语所以没发现。改为取自 `http.HTTPStatus` 并补了测试,同样的响应行现在只得到 `HTTP 401 Unauthorized`。同一轮实验还确认:`raise ... from None` 让原始异常不进入堆栈;外层 `wait_for` 取消时没有资源泄漏或被吞的 `CancelledError`;非法配置在执行 `apiKeyCommand` 之前就报错;默认设置下 `check_llm_available` 对一直 503 的服务端约 7 秒返回,在它自己的 15 秒限时之内
  - 没验证的:没有对真实的 LLM 接口实测,时序只在 mock 和本机服务端上验证;`classifier.py` 在 Discord 消息处理路径上也调 `call_llm`,最坏要等约 8 分钟,没有为它单独调小
  - 没做:`_resolve_api_key` 里 `apiKeyCommand` 的 stderr 仍会原样放进异常(只在本机 `sso` 模式下用);`_fetch_secret` 里 boto3 的异常文字也原样带出(含密钥名,不含密钥值);`check_llm_available` 的 15 秒外层限时不变
- ✅ 代码审计后的修复 PR5:把 `collect_entries_for_push` 移出 `src/main.py`,RSS 板块不再依赖 CLI 入口
  - 搬到 `src/sections/rss/section.py`:它在生产代码里只有 RSS 板块一个调用方(`main.py` 自己不调用),也是 `docs/extra-sections-design.md` 最初的设计("把现有 `collect_entries_for_push` + `compose_digest` 流程搬入"),当时为避免循环引用才留在 `main.py`、在板块里延迟导入。它依赖的 `parse_time_to_local` 搬到 `src/storage.py`(解析存储条目里的 `fetched_at`;生产代码里只有这个函数在用,若留在 `main.py` 新位置还得反过来导入 `main`,循环只是换了个地方)。被否决的替代:新建 `src/collector.py`(为一个函数多一个模块)、放进 `storage.py`(底层存储会依赖反馈层的 `adjust_scores`,而且它已经 546 行)
  - 函数体逐字节不变;去掉 `run_rss_section` 里的延迟导入;5 个测试文件和 1 个手动脚本里的导入与 `patch("src.main.collect_entries_for_push")` 改到新位置;`test_main.py` 里测这两个函数的测试跟着搬到 `test_sections_rss.py` 和 `test_storage.py`
  - 为什么:之前 `run_rss_section` 每次运行都要从 `main` 导入,于是要测 RSS 板块就得拉起整个 CLI(含 `load_dotenv()` 和所有其他板块),`main` 与板块之间有一条隐藏的反向依赖
  - 验证:纯搬移,没有新增测试,全量搬前搬后都是 743 个通过;`ruff` 的 F 规则对 9 个改动文件的结果前后一致(各 9 条原有的)——第一次对比我没验证对:zsh 不会拆分未加引号的 `$FILES`,ruff 实际只收到一个不存在的路径,所以两边才都"报 1 条";代码审查指出 `main.py` 搬走函数后留下 `Optional`、`adjust_scores`、`read_entries` 三个无用导入,已删除并重新对比;同一个脚本对 `main` 与本分支各跑一次 `run_rss_section`,调用后 `src.main` 是否已被加载:`main` 上是 `True`,本分支是 `False`,返回值相同
  - 没做,另议:`state_sync` ↔ `feedback/cursor` 之间的另一处循环导入;`llm.py` / `main.py` 的整体拆分;github / hackernews / insights 板块里"延迟 import,Task N"的陈旧注释
- ✅ 代码审计后的修复 PR6:新增术语表 `GLOSSARY.md`,`CLAUDE.md` 的文档索引补上
  - 与用户逐个敲定 11 组词:订阅源、条目、评分与两条线(最低分、热点线、热点)、汇总推送与早报晚报、即时推送与异常通知、板块与洞察板块、偏好(评分规则、偏好段落)、反馈与请求与 issue 与 agent、推送平台、抓取任务(共 22 个词);代码审查后又补了**屏蔽订阅源**(原来"屏蔽"既指把条目压成 0 分又指不再抓取某个订阅源)和**上下文条目**两个(共 24 个);去重(通用概念)和推送类型(内部字段,取值已由早报、晚报覆盖)按建议没加。依据是先对代码、配置、提示词、用户可见文字和文档做的术语调查,再用词频计数辅助判断(例如订阅源 48 : 信息源 7 : RSS 源 11,推送平台 19 : 渠道 8,板块 93 : 栏目 3;统计于写入术语表之前,术语表和本条目自身会改变之后的计数)
  - 代码审查对着代码逐条核实定义,发现并更正 4 处与事实不符的措辞(这些措辞是先经用户确认过的,所以特别记一笔):①**热点线**——原写"热点只来自模型自己的评分",不对:`select_hot_entries` 用的是偏好调整后的分,加分封顶在热点线之下(不会把条目推成热点),但减分和 `block` 规则在判定前生效,可以把模型打到热点线以上的条目压出热点;②**即时推送**——原写"单独发出的一条",实际同一轮抓取任务里的所有热点合并成一条(`generate_immediate_push` 一次接收全部热点);③**异常通知**——原写"LLM 出错时",实际 GitHub、Hacker News 板块出错和即时推送生成出错也会触发;④**洞察板块**漏了它还决定早报的标题和导读,**评分规则**漏了可以直接屏蔽条目、可限定订阅源。另有 3 处定义里的交叉引用没加粗、偏好段落的定义提到了"放进提示词"这种实现细节,已改
  - 没有采纳调查报告的两条建议:issue 不译作"工单"(GitHub 界面和所有文档直接写 issue);偏好段落不改成"偏好文本"(文档里已出现 7 次,"偏好文本"0 次)。另外调查报告说 `apply.py` 里写的是"热点线",我在 `src/` 里没找到;"热点线"与"热点阈值"各出现 1 次,选"热点线"是因为短,可以说"热点线之下"
  - 写定义时更正一处:反馈不一定是回复某条推送,README 写明也可以直接发消息
  - **代码命名债**(按约定不改,只记录):`notify` 同时指即时推送的存档(`notify-*.md`、`save_notify_file`)和 LLM 出错的异常通知(`notify_llm_errors`),是调查里最危险的撞名;`source` 既是条目上的"来源订阅源名"字段,又是配置里的订阅源列表 `sources`;`push` 同时是发送动作、`push job`、`push-*.md` 文件和配置段 `push`;`Preferences.preferences` 只装偏好段落,却与整个偏好体系同名;`main.py` 的日志里"条目"和"消息"混用。要改的话,先决定改哪一个,再单独开 PR
  - 用户可见、不宜改名的叫法:推送标题里的"快讯""每日精选""晚报",洞察板块的标题"今日洞察"
  - 没做:其他文档里的旧叫法(例如 `docs/extra-sections-design.md` 里的"行业洞察"、README 里的"跨板块洞察""洞察段")没有批量替换,以后新增和修改文档时按术语表来;没有在 `CLAUDE.md` 的开发规则里加"改动领域概念要同步术语表"这一条,等你决定
- ✅ fetch / push 失败时把 traceback 打进日志(issue #26,故障 issue spec 001 的 PR-A)
  - `src/main.py` 的 `cmd_fetch`、`cmd_push` 在 `except` 里先 `traceback.print_exc()`(stderr),再打印原有的 `❌ … 任务失败` 行,所以 `❌` 行是失败输出的最后一行;返回码仍为 1,成功路径不变。`cmd_feedback` 与其余 `cmd_*` 不动(反馈服务的日志在 journald,其余是本地调试命令)
  - 测试 `tests/pytest/test_main_cmd_failure_output.py` 只在 `cmd_fetch` / `cmd_push` 入口:把 `run_*_job` 换成会抛 `ValueError` 的函数,断言返回码、stderr 里有带 `in _boom` 帧的完整 traceback;另把 stdout 和 stderr 指到同一个 `StringIO`,断言 traceback 在 `❌` 行之前、`❌` 行是最后一行(两个流分开捕获时看不出先后);成功路径作回归护栏。先确认变红:失败路径 4 个都只输出 `❌` 行、没有 traceback,成功路径 2 个本来就通过;只改 `cmd_fetch` 后 push 的 2 个仍红,再改 `cmd_push`
  - 没验证的:没有在 Fargate 上实测。`Dockerfile` 设了 `PYTHONUNBUFFERED=1`,所以进程内两个流不会因缓冲而乱序(已看过);但 stdout 和 stderr 是两条管道,由日志驱动分别读取,到 CloudWatch 里的先后顺序没有实际看过
- ✅ 配置 Matt Pocock 的 skills(`/setup-matt-pocock-skills`)
  - 新增 `docs/agents/issue-tracker.md`、`triage-labels.md`、`domain.md`,`CLAUDE.md` 末尾加 `## Agent skills` 块;在 GitHub 仓库里创建了 `needs-triage`、`needs-info`、`ready-for-agent`、`ready-for-human` 四个标签(`wontfix` 本来就有),用 `gh label list` 确认
  - 探索结果:GitHub 公开仓库、Issues 已开启、单一上下文、`CLAUDE.md` 与 `AGENTS.md` 都存在(按规则编辑 `CLAUDE.md`)、triage skill 已安装。`gh` 是 2.92.0,低于原生 `--parent` / `--blocked-by` 所需的 2.94,设置子 issue 与阻塞关系走模板里的 `gh api` 老写法
  - 与 `AGENTS.md` 的冲突:`/to-spec` 默认把 spec 发成公开的 GitHub issue,而 `AGENTS.md` 要求完整 spec 写进 `docs/specs/` 并等批准。选了保留 `AGENTS.md`,在 `docs/agents/issue-tracker.md` 里写明例外
  - 没验证的:外部 DeepSeek harness agent 的实现不在本仓库,不能保证它不监听 `ready-for-agent`(仓库里没有任何自动化引用它);这些 skill 本身(`/to-tickets`、`/triage`)还没有实际跑过
  - 没做:没建 `docs/adr/`(按需);没建 `wayfinder:*` 标签(用到 `/wayfinder` 时再建);没改 `AGENTS.md`

**2026-12-13**

- ✅ issue 改建到本仓库 `ai-daily`(不再用私有仓库 `curry-issue`),由 EC2 上的 DeepSeek harness super agent 监控,不再实现 Lightsail worker
  - 已改:`README.md`、`preferences/README.md`、`docs/tech-spec.md`、`docs/agent-playbook.md`、`deploy/issue-intake/` 的 README 与模板描述;`handler.py` 与测试不变(目标仓库来自 `IssueRepo` 参数)
  - ✅ 已完成并验收:`ai-daily` 开启 Issues;Secrets Manager 里的 token 换成只对 `ai-daily` 有 Issues 读写权限的(先换密钥再改栈,避免函数缓存旧 token);栈 `curry-issue-intake` 用 `update-stack --use-previous-template` 把 `IssueRepo` 改为 `CurryXuXiaoGang/ai-daily`(约 13 秒完成);真实 Discord 请求建出 `ai-daily` 的 issue #8,`project:ai-daily`、`source:discord` 标签由 GitHub 自动创建
  - 测试 issue #8 已关闭;`curry-issue` 仓库同日已无法访问(`gh repo view` 查不到),遗留 issue 无从迁移
  - ✅ DeepSeek harness super agent 已改为监控 `ai-daily`,端到端走通:Discord 请求“减少融资类的新闻推荐哈”→ issue #12 → agent 评论回执并开 PR #13 → 合并(`76349e4`,新增规则 `preferences/rules/r-20261213-fund.json`,`delta: -10`)。规则随镜像发布,合并后的自动部署已成功(run 49116019903),下一次 fetch/push 运行即使用新规则
  - 审查 PR #13 时发现并已由 agent 改掉的误伤:规则关键词是子串匹配、无词边界,`series a` 会命中 `time series analysis`,`a轮`/`a 轮` 会命中 `Kafka 轮询`、`Meta 轮番`;最终关键词为 `融资`、`funding`、`financing`、`获投`、`天使轮`、`种子轮`、`seed round`、`raises $`、`raised $`
  - 遗留(待决定,尚未改手册):agent 的实际行为与 `docs/agent-playbook.md` 不一致——分支名是 `agent/<描述>-<哈希>` 而非 `feedback/issue-<N>`;不按手册给 issue 加 `status:*` 标签(#12 只有 `project:ai-daily`、`source:discord`,评论里的 `<!-- dsh-superagent:... -->` 只是回复去重标记,不承载状态);PR 描述用 `AGENTS.md` 的四段(问题/方案/验收标准/验证)而非手册的“变更/来源/校验”模板;PR 合并后检查时 issue #12 仍是开放状态(手册要求合并后由 agent 关闭)。要么改手册对齐 agent,要么让 agent 按手册来(2026-12-14 已选前者,见上面的决策记录与当天进度)
  - 栈名 `curry-issue-intake` 与 issue 正文里的 `curry-issue:v1` 标记保持不变(改名要重建栈,标记是 agent 解析用的格式标识)

**2026-12-12**

- ✅ Fargate 部分已上线并验证（OIDC 修复后首次部署成功，应用栈 `ai-daily-app` 就绪）
  - 手动 `run-task`：fetch 约 4 分钟（372 个订阅源，抓到 18 条并评分，状态同步到 S3）、push 约 2 分钟（发出完整早报到 Discord），两次退出码 0
  - 调度已用 `workflow_dispatch -f schedules_enabled=true` 打开：fetch 每 60 分钟，早报 08:00、晚报 17:00（UTC+8）
  - 遗留：观察几次定时运行、抓取失败的约 10 个源是否比本机更差，已移到顶部 TODO
- ✅ Lightsail 反馈服务已上线并验证（实例 `curry`，Ubuntu 22.04，用户 `aidaily`）
  - `bootstrap-feedback.sh` 跑通：`dnews-feedback.service` 常驻、已连上 Discord Gateway、读到 AWS 凭证；`dnews-feedback-sync.timer` 启用，首次同步拉到 1 个 fetch 文件、`git pull` 无更新；在推送频道发请求后收到 issue 回执
  - 首次运行在步骤 6（`uv sync`）失败：`aiohttp` 要从源码编译，服务器没有 C 编译器（`No such file or directory: 'cc'`）。Ubuntu 22.04 系统 Python 是 3.10，不满足 `>=3.12`，uv 自己下载了 Python，而仓库没固定版本，选到的版本没有预编译包。修复：新增 `.python-version`（`3.12`，与 Dockerfile 和 CI 一致）；`uv --project` 会从项目目录往上找该文件，bootstrap、systemd 单元里的 `uv run --project` 都生效。未在全新机器上重测
  - `dnews-feedback.service` 没设 `PYTHONUNBUFFERED`，机器人的 `print`（"已连接"、分类/处理失败等）在 journald 里是块缓冲，排查"没回执"时看不到。模板新增 `Environment=PYTHONUNBUFFERED=1`，并补测试；已上线的机器需重跑 bootstrap（或手动加 drop-in）才生效
  - 运维手册补充：用有 sudo 的登录用户在任意目录运行脚本（不要放进 `/opt/ai-daily`，非空目录会让 `git clone` 失败）；以后重跑用 `/opt/ai-daily/scripts/bootstrap-feedback.sh`
- 🔧 首次部署（`deploy-fargate`）在 `configure-aws-credentials` 一步被拒：`Not authorized to perform sts:AssumeRoleWithWebIdentity`
  - 根因：该账号的仓库启用了 immutable subject（`gh api repos/<owner>/<repo>/actions/oidc/customization/sub` 返回 `use_immutable_subject: true`），令牌 `sub` 形如 `repo:<owner>@<owner_id>/<repo>@<repo_id>:ref:refs/heads/main`，而部署角色的信任条件写的是不带 ID 的旧格式；已有的 `mysecretary-github-deploy` 角色一直用带 ID 的格式，这是对照证据
  - 修复：管理员栈参数 `GitHubRepo` 改为 `GitHubSubjectPrefix`（默认带 ID 的前缀），信任条件引用它；测试断言默认值必须是带 ID 的格式；运维手册与排错表同步
- 🚧 部署配置改放 S3、Discord 凭据改放 `common_secret`、状态桶挪到管理员栈
  - `config.json`（不含凭据）放私有 S3 对象 `config/config.json`，`common_secret` 新增两个键 `aidaily_discord_webhook_url`、`aidaily_discord_bot_token`
  - 状态桶从应用栈（`ai-daily-app`）挪到管理员栈（`ai-daily-ci`），应用栈改为引用参数 `StateBucketName`
  - `src/state_sync.py` 新增 `CONFIG_KEY` 常量与 `fetch_config()` 函数及 CLI 子命令 `fetch-config`
  - `docker/entrypoint.sh` 新增第一步 `fetch-config`（失败即终止）
  - `scripts/pull_config.py` 重写：从 S3 拉 config.json，从 `common_secret` 取 bot token，`CONFIG_SECRET`/`ENV_SECRET` 参数改为 `--secret-id`
  - `scripts/bootstrap-feedback.sh` 环境变量改用 `COMMON_SECRET`（默认 `common_secret`）
  - `deploy/fargate/ci.yaml`：参数 `LlmSecretName` 改名为 `CommonSecretName`；新增 `StateBucket`；部署角色改为读 S3 config 对象（不读密钥值）；服务角色去掉 S3 `*` 语句
  - `deploy/fargate/template.yaml`：去掉 `StateBucket` 资源；`ConfigSecretArn`/`EnvSecretArn`/`LlmSecretArn` 合并为 `CommonSecretArn`；容器只注入 `DISCORD_WEBHOOK_URL`（不再有 `APP_CONFIG_JSON`/`DISCORD_BOT_TOKEN`）；IAM 用户新增 `config/config.json` 只读权限
  - `.github/workflows/deploy-fargate.yml`：从 S3 读 config.json（替代 Secrets Manager）；写入 `STATE_BUCKET_NAME` 环境变量；部署覆盖项改用 `StateBucketName`/`CommonSecretArn`；对值做格式校验防换行注入

**2026-12-11**

- 🚧 云端部署(Fargate + Lightsail)代码与文档已实现,待上线与验收
  - LLM 密钥来源：改用已有 JSON 密钥 `common_secret`（键 `deepseekapikey`），新增 `llm.secretKey` 配置项；`ci.yaml` 管理员栈新增参数 `LlmSecretName`（默认 `common_secret`），部署工作流从 config 读取 `llm.secretId` 并传给 `LlmSecretArn`，不再硬编码 `ai-daily/llm-key`
  - fetch/push:Dockerfile + 入口脚本(拉状态、跑任务、回传状态)、`src/state_sync.py`(S3 同步,`STATE_BUCKET` 未设置时为 no-op)、`scripts/_gen_schedule.py`(调度从 `config.json` 渲染)、`deploy/fargate/template.yaml`(应用栈)与 `ci.yaml`(管理员栈)、`deploy-fargate.yml`(合并后部署)
  - 反馈服务:游标镜像到 S3、`dnews-feedback-sync.timer`(每 10 分钟同步 fetch 文件与 `git pull`)、`scripts/bootstrap-feedback.sh`(幂等,机器可擦掉重建)
  - 设计见 [`docs/superpowers/specs/2026-12-11-fargate-deployment-design.md`](superpowers/specs/2026-12-11-fargate-deployment-design.md),计划见 [`docs/superpowers/plans/2026-12-11-fargate-deployment.md`](superpowers/plans/2026-12-11-fargate-deployment.md),运维手册见 [`deploy/fargate/README.md`](../deploy/fargate/README.md)
- ✅ 反馈改为 issue 驱动的偏好入库(取代 2026-12-10 的本地状态写入路径)
  - 应用:过滤 → LLM 分类(request/chat)→ 调 Lambda;不碰 GitHub;回执带 issue 链接
  - Lambda `issue-intake`(`deploy/issue-intake/`,标准库 + CloudFormation 模板)在私有仓库 `curry-issue` 建 issue,按 `dedupe_key` 去重,接口与项目无关
  - 偏好改为仓库里的 `preferences/` 文件(rules / prefs / sources),`scripts/validate_preferences.py` 与 `.github/workflows/validate-preferences.yml` 负责校验;fetch/push 与各板块改读该目录
  - 退役 `state.py` / `ops.py` / `parser.py` 与 `feedback_parse` 提示词;新增 `classifier.py` / `intake.py` / `cursor.py` / `preferences.py`
  - 新增 `docs/agent-playbook.md`(worker/agent 约定)与 `scripts/protect-main.sh`(由用户运行以开启 `main` 保护)
  - 设计见 [`docs/superpowers/specs/2026-12-11-issue-driven-preferences-design.md`](superpowers/specs/2026-12-11-issue-driven-preferences-design.md),计划见 [`docs/superpowers/plans/2026-12-11-issue-driven-preferences.md`](superpowers/plans/2026-12-11-issue-driven-preferences.md)
- ✅ Lambda 已部署(函数名 `ai-daily-create-github-issue`,CloudFormation 栈名 `curry-issue-intake`),并用真实 Discord 完成端到端验收:建 issue、`dedupe_key` 去重、机器人回执、闲聊不触发、回复 RSS 推送时 issue 带出所属订阅源且不含文章原文
  - 部署注意:`aws cloudformation deploy` 对未传的参数沿用栈内旧值,已有栈改函数名必须显式传 `FunctionName=...`
  - 其余验收:`preferences/` 读时调分(合法规则生效、封顶/下限、`block`、非法文件只警告,磁盘上仍是原始分;用已有 fetch 数据与 fetch 实际调用的函数验证,没有跑真实 fetch,以免触发 LLM 与 Discord 推送)、`validate-preferences` 检查(合法文件通过、非法文件失败)均已通过;`main` 保护此前已开启(必须走 PR、必选检查 `validate-preferences`、禁止强推与删除)
  - 修复 `scripts/protect-main.sh` 末行 `$CHECK）` 在 macOS bash 3.2 + UTF-8 下被当成变量名的一部分,`set -u` 报错、退出码非 0(保护本身已应用成功),并补回归测试
  - 未完成:Lightsail worker 尚未实现,issue 暂时只会停在 `curry-issue`,无法验证"worker/agent 按手册开 PR"
- 待办(不在本次范围):Lambda 部署脚本、CloudWatch 自动建 issue、Lightsail worker 实现、pytest CI

**2026-12-10**

- ✅ Discord 回复反馈:在推送频道回复即可增删订阅源、调整评分规则与偏好
  - 新增 `src/feedback/`(state / parser / ops / sources / handler / bot / apply)与常驻服务 `dnews-feedback.service`;`daily-news feedback` 子命令
  - 评分规则为读时视图(磁盘只存原始分),偏好段落注入 5 个选择类提示词,订阅源增删叠加在 `config.json` 之上
  - fetch 产出的条目新增 `source_url`,用于"删掉这个源"按回复内容反查来源
  - 新增依赖 `discord.py`;`config.json` 新增 `feedback` 段与 `llm.prompts.feedback_parse`;`.env` 新增 `DISCORD_BOT_TOKEN`
  - 设计见 [`docs/superpowers/specs/2026-12-10-discord-feedback-design.md`](superpowers/specs/2026-12-10-discord-feedback-design.md),实施计划见 [`docs/superpowers/plans/2026-12-10-discord-feedback.md`](superpowers/plans/2026-12-10-discord-feedback.md)
- 已知遗留：本次环境无 uv，`uv.lock` 未重新生成（`pyproject.toml` / `requirements.txt` 已加 `discord.py`），需要在有 uv 的机器上运行 `uv lock`

**2026-12-09**

- ✅ LLM 支持 deepseek / claude 两种 provider
  - `llm.provider` 由摆设变为必填开关，仅接受 `deepseek` / `claude`；`src/llm.py` 新增 `_PROVIDERS` 默认值表与 `_setting`，去掉原 OpenAI 默认值（`gpt-4o-mini` / `api.openai.com` / `OPENAI_API_KEY`）
  - 新增 `llm.sso` 开关：为 true 时通过 `apiKeyCommand` 取 token，否则读环境变量；此前仅凭 `apiKeyCommand` 是否存在隐式判断，现在显式开关
  - `tests/run_llm_test.py` 的凭证检查改走 `_resolve_api_key`；`conftest` 示例配置改为 deepseek
  - 已有配置迁移：`provider: "openai"` 需改为 `deepseek`；本地使用 claude 的改为 `claude` 并加 `sso: true`
- ✅ 消除"同一设置要配两处"的隐患
  - 推送定时器时区：`scripts/_gen_units.py` 的 `cron_to_oncalendar` 按 `timezone_hours` 输出带时区后缀的 `OnCalendar`；此前 `OnCalendar` 按服务器系统时区触发而应用按 `timezone_hours` 判定早/晚报，UTC 主机上会互换。新增 `tests/pytest/test_gen_units.py`
  - `llm.prompts.immediate_push` 的代码默认值 `.txt` → `.md`（原默认指向不存在的文件，配置省略该键会 `FileNotFoundError`）
- ✅ AWS 部署支持从 Secrets Manager 读取 LLM key
  - 新增 `llm.secretId`（纯文本密钥）与可选 `llm.awsRegion`；`src/llm.py` 新增 `_fetch_secret`（boto3 延迟导入、线程内执行、带锁进程内缓存），取凭证优先级 `sso` > `secretId` > 环境变量；本地模式不变，仍读 `.env`
  - 新增依赖 `boto3`（`pyproject.toml` / `requirements.txt` / `uv.lock`；lock 用 uv 0.13.13 重新生成，`revision` 由 3 变为 5，其余仅新增 boto3、botocore、jmespath、s3transfer）
  - `scripts/install.sh` 的 LLM 校验失败提示补充 Secrets Manager 排查方向
  - 实例角色需 `secretsmanager:GetSecretValue`；仅迁移 LLM key，webhook / GitHub token 仍在 `.env`
- 已知遗留：`test_main.py::TestCalculatePushTimes::test_calculate_with_offset` 与当前时刻有关——期望日期按 UTC 算、被测代码按 `timezone_hours` 算，在 UTC+8 的 00:00–08:00 之间运行会失败（改动前即存在）

**2026-12-08**

- ✅ 支持本地运行：`llm.apiKeyCommand`（每次调用前执行命令取 token）+ `push.log` 日志推送平台（替代不可达的飞书）
  - `src/llm.py` 新增 `_resolve_api_key`；`src/push/log.py` 新增 `LogPlatform` 并在工厂注册
  - 新增可选 `llm.max_tokens` 透传：部分网关未传时默认 4096，28 条评分需约 6.8k 输出 token，被截断（`finish_reason=length`）后解析失败；DeepSeek 默认上限更高所以此前未暴露
  - `call_llm` 文本输出自动剥离整段外层 ``` 围栏（新增 `markdown_utils.strip_outer_code_fence`）：Claude 会把带 frontmatter 的输出包进 ```markdown，导致标题解析失败
  - `requirements.txt` 补上漏掉的 `beautifulsoup4`、`requests`（与 `pyproject.toml` 对齐），无 uv 时可直接 `pip install -r`
  - `config.json.example` 新增 `push.log`；README 补充 `apiKeyCommand`、`max_tokens`、`log.enabled` 与 TLS 证书导出说明
- 已知遗留：`tests/pytest/test_main.py` 的 `TestMainStartup` 两个用例在 pytest 下会被 argparse 读到 pytest 自身的 argv 而失败（改动前即存在）

**2026-05-22**

- ✅ 推送 metadata 统一改造：晚报与即时消息也走 frontmatter（之前只有早报）
  - `prompts/digest.md` 增加 frontmatter（title/lead/highlights），删除正文「开头一句话定调」段
  - `prompts/insights.md` frontmatter 增加 `lead`（综合三段的 60-100 字前言）与 `highlights`（2-3 条卡片重点）
  - `prompts/immediate_push.md` 将 `# 标题` 迁到 frontmatter `title` 字段
  - `src/llm.py` 新增 `parse_digest_with_metadata` / `parse_immediate_push_with_metadata`，统一 `_parse_frontmatter` 帮手；移除 `extract_title_from_content`
  - `src/sections/rss/section.py` 返回三元组 `(body, metadata, err)`；早报丢弃 digest metadata，由 insights 段覆盖
  - 晚报现在拥有个性化标题 + lead + highlights，与早报对齐


**2026-05-17**

- ✅ 早报扩展板块上线：在 RSS digest 之上叠加 GitHub Trending / Hacker News / 跨板块洞察三段，仅 `schedule.morning_cron` 命中时触发，晚报维持纯 RSS 行为
- 设计与实施详见 [`docs/extra-sections-design.md`](extra-sections-design.md) 与 [`docs/superpowers/plans/2026-05-17-extra-sections.md`](superpowers/plans/2026-05-17-extra-sections.md)

**2026-05-15**
- 优化提示词，修复长时运行下的新闻报告措辞趋同问题

**2026-05-14**
- [x] 外置定时（已切换到 systemd timer）
- [x] 系统服务一键运行（`scripts/install.sh`）
- 使用uv进行python项目管理
- 配置变更：`config.json` 新增 `log.retention_days` 字段
- 新增 `daily-news` 系统级包装脚本：装在 `/usr/local/bin/daily-news`，提供 `start/stop/restart/status/logs` 等命令，封装 systemctl/journalctl 调用细节

**2026-03-08**
- 新增 LLM 异常通知：`compose_digest`、`generate_immediate_push` 与 `score_batch` 的错误会通过现有推送渠道发送简单告警
- 优化批量评分容错：`score_batch` 在批次返回数量不匹配时会按 `link` 回收可用结果，并聚合错误返回给调用方
- 移除 `generate_immediate_push` 的 fallback 内容，生成失败时由调用方告警并跳过本次即时推送
- 新增启动前 LLM 可用性检查：主程序在启动 fetch/push 双循环前先探测 LLM 接口，失败则直接退出
- 修复 pytest 中遗留的旧推送平台命名问题，将 `wecom` 测试更新为当前 `feishu` 实现

**2026-03-03**
- 采用 MIT 许可开源项目，添加 LICENSE 和 NOTICE 文件
- 更新 RSS 源说明，致谢 BestBlogs 项目

**2026-03-02**
- 修复RSS延迟漏读问题：新增 fetch_lookback_minutes 参数，fetch时读取过去更长一段时间的RSS条目进行去重
- 新增飞书 Webhook 推送支持：使用卡片消息格式，支持 Markdown 渲染
- 新增测试脚本 test_fetch_lookback.py
- 更新 cleanup_old_files 函数支持 notify 文件清理

**2026-03-01**
- 优化评分系统：通过更新 score 提示词提升评分质量
- 即时推送去重：新增 notify-*.md 文件存储即时推送，LLM 调用时传入近期推送上下文避免重复
- 汇总推送优化：新增 push_context_days 配置，汇总推送时传入近期推送上下文进行去重
- 修复 score 类型问题：确保 LLM 返回的 score 为整数类型
- 完善测试脚本：添加上下文参数和保存功能

**2026-02-28**
- 初始化项目，MVP 已完成，支持 RSS 抓取、LLM 评分、定时推送、即时推送。
