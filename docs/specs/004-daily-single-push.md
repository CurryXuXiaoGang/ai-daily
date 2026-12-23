# 004 每天一次：07:30 抓取、08:00 早报

状态：**已上线**（2026-12-22 上线，12-23 验收通过）　日期：2026-12-22

术语见 [GLOSSARY.md](../../GLOSSARY.md)：**抓取任务**、**早报**、**晚报**、**汇总推送**、**即时推送**、**热点**、**回看窗口**。

## 问题

线上每天跑 24 次**抓取任务**（每小时一次），外加 08:00 早报、17:00 晚报，以及抓到**热点**时的**即时推送**。用户嫌费钱，只想要每天早上 8 点一次推送，其余先关掉；早报里的 GitHub / Hacker News / 洞察三个板块保留。

现状里有两处不能只改配置：

- **抓取任务只能按间隔调度**。`fetch_interval_minutes` 渲染成 `rate(N minutes)`，从部署时刻起算，不能指定"每天 07:30"。把间隔拉到 1440 分钟，抓取时刻会取决于哪天部署，早报可能先于抓取发出。
- **即时推送没有开关**。它在抓取任务里，`immediate_push_max_age_minutes` 只能收窄、不能关（发布时间未知的条目按新鲜处理，一直会触发）。

## 方案

**配置**（线上配置；示例配置默认不动，见"待确认"）

| 键 | 现在 | 改成 |
|---|---|---|
| `schedule.push_cron` | `["0 8 * * *", "0 17 * * *"]` | `["0 8 * * *"]`（只有一条时 `is_morning_push` 恒为真，早报带三个扩展板块，晚报消失） |
| `schedule.fetch_interval_minutes` | `60` | 删掉 |
| `schedule.fetch_cron`（新） | 无 | `["30 7 * * *"]` |
| `schedule.immediate_push_enabled`（新） | 无（等于开） | `false` |
| `sections.*.enabled`、`feedback` | — | 不动 |

**代码**

- `schedule.fetch_cron`：可选，格式与限制同 `push_cron`（只支持 minute/hour），按 `timezone_hours` 解释。与 `fetch_interval_minutes` 二选一，两个都配或都没配，在 `check_config.py`、`_gen_schedule.py`、`run_fetch_job` 三处都报错，错误信息点名这两个键。
- `scripts/_gen_schedule.py`：有 `fetch_cron` 时每条渲染成带 `ScheduleExpressionTimezone` 的 cron 调度（逻辑 ID `FetchSchedule1…`，命名与 push 一致）；用 `fetch_interval_minutes` 时输出与现在逐字一致。
- `scripts/_gen_units.py`：fetch 定时器在 cron 模式下复用 `cron_to_oncalendar` 渲染 `OnCalendar`。`loop` 模式（开发/调试）遇到 `fetch_cron` 启动即报错，不支持。
- `run_fetch_job`：cron 模式下 `interval` 取 1440，于是**回看窗口**固定是 1440（上限）、去重总是加载前一天的抓取文件。
- `schedule.immediate_push_enabled`：默认 `true`，行为不变。为 `false` 时抓取任务不生成、不发送**即时推送**，不调用 `generate_immediate_push`；**热点**照常评分入库，由**汇总推送**按 `fetched_at` 选中。

**文档**：`docs/tech-spec.md` 的 `schedule` 配置表与 cron→OnCalendar 一节、`README.md` 配置表（`fetch_interval_minutes` 不再"必填"）、`deploy/fargate/README.md` 的"改调度"一节、`docs/plan.md`（TODO 第一条、技术决策记录、开发进度）同步。

## 验收标准

1. 配置带 `fetch_cron: ["30 7 * * *"]`、`timezone_hours: 8` 时，`_gen_schedule.py` 渲染出一个 `cron(30 7 * * ? *)` 的 fetch 调度，带时区，没有 `rate(...)`；`push_cron` 只有一条时只渲染一个 push 调度、没有 `PushSchedule2`。
2. 只配 `fetch_interval_minutes` 时，`_gen_schedule.py` 的输出与改动前逐字一致。
3. `fetch_cron` 与 `fetch_interval_minutes` 同时配或都不配，三处都报错且点名两个键。
4. cron 模式下 `run_fetch_job` 的窗口为 1440 分钟，去重读前一天的文件。
5. `immediate_push_enabled: false` 时，本轮有 ≥ `hot_threshold` 的**热点**也不调用 `generate_immediate_push`、不发送、不写 notify 文件；条目照常写进抓取文件。缺省时行为不变。
6. systemd 渲染：fetch 定时器是带时区的 `OnCalendar`；`loop` 模式遇到 `fetch_cron` 报错。
7. 线上生效后：次日 07:30 UTC+8 有一轮**抓取任务**且在 08:00 前完成；08:00 收到一期**早报**，含三个扩展板块；17:00 没有推送；全天没有"AI Daily 快讯"。

## 测试决策

只测外部行为，不断言内部调用次数。需要你确认的缝：

1. **`_gen_schedule.render_template` / `render_schedules`**（`test_gen_schedule.py`）：输入 `schedule` 字典，断言渲染出的调度表达式、时区、资源个数。能抓到 cron 与 rate 混淆、时区漏写；抓不到 CloudFormation 真正接受与否（`test_fargate_template.py` 已覆盖模板整体）。
2. **`check_config`**（`test_check_config.py`）：互斥校验与"能渲染成部署调度"。
3. **`run_fetch_job`**（`test_main_fetch_job.py`，夹具 `fetch_job_helpers.py`）：假订阅、假评分、假推送平台，断言窗口、去重、有没有发出**即时推送**。`immediate_push_enabled` 与窗口都在这一处测。
4. **`_gen_units`**（`test_gen_units.py`）：渲染出的 timer 文本。

不测：真实 EventBridge、真实 Fargate。

## 范围之外

- 评分成本优化、批次大小、`filter.min_score`。
- 晚报相关代码不删：多条 `push_cron` 仍按现有规则区分早晚报，只是线上不再配晚报。
- Lightsail 上的反馈服务不动。
- 抓取失败自动重试、补抓。

## 上线

先代码、后配置，反过来旧代码读不到 `fetch_interval_minutes` 会抛 `KeyError`：

1. 代码 PR 合并，GitHub Actions 部署（此时线上配置不变，调度也不变）。
2. 改线上 `config.aws.json`，`uv run --frozen python scripts/check_config.py` 校验，上传 S3。上传到重新部署之间旧的每小时调度还在跑，读到新配置时按 cron 模式处理，无害。
3. `gh workflow run deploy-fargate` 重新渲染调度（旧的 `FetchSchedule`、`PushSchedule2` 被 CloudFormation 删除，新的 `FetchSchedule1` 创建）。**这一步是共享基础设施变更，由你确认后再执行。**
4. 次日早上按验收 7 核对；`uv run --frozen python scripts/last_fetch_round.py` 看那一轮的状态与耗时。

## 风险与取舍

- **省不到 1/24。** 评分按**新条目**计，同一条只评一次，每天要评的条目数基本不变；省下的是每天少 23 次 Fargate 任务与 S3 同步、少一次晚报生成、不再有快讯生成。实际费用构成没有测过，不确定哪一项占大头。
- **抓取要赶在 08:00 前完成。** 一轮要评完 24 小时的全部新条目，耗时没有实测。早报不等抓取，晚了就读到不完整的数据。07:30 留 30 分钟，首次运行若超时，只改配置把 `fetch_cron` 往前挪。
- **单点失败。** 当天那一轮失败，早报缺内容，且次日 07:30 的窗口只回看到当天 07:30，失败那一天的前 24 小时条目拿不回来。CloudWatch 的失败 issue 会提醒，补救是手动跑一次抓取任务（窗口内的条目才能补回，所以要当天补）。
- **窗口缝隙。** 两次抓取不一定恰好隔 24 小时（Fargate 启动时刻有几十秒波动），发布在这一小段缝隙里的条目可能漏掉。窗口上限 1440 不能再加大（见 003），接受。
- **没有快讯。** 官方首发等**热点**要等次日早报，最长延迟约 24 小时。这是用户明确要求关掉的。

## 待确认

1. `config.json.example` 要不要也改成每天一次？默认**不改**（它是给别人的通用模板，保持现有行为）；新键只在 tech-spec、README 里说明。
2. 抓取时刻 07:30 是否合适？没有耗时数据，默认 07:30，上线后按实测调整。
