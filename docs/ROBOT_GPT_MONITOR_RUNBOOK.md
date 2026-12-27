# GPT 全球产业信息监测运行说明

## ChatGPT 原生定时任务

即时 AI 的「机器人日报回传」连接使用 `https://grandpaamu.com/mcp/robot-gpt`。在 ChatGPT 添加该专用连接，使用即时 AI 主人账号完成授权。授权范围 `robot.reports.write` 仅可领取、提交机器人日报及登记失败。连接采用单独签发的 30 天授权，过期后在 ChatGPT 重新连接。

正式定时设置在 [ChatGPT 定时任务](https://chatgpt.com/scheduled)。用同一个 ChatGPT 连接做真实回传，核对两个不同报告日的入库时间与修订，重传一份确认返回原回执。另须在 ChatGPT 定时环境中确认连接可执行写入。实测通过后，启用唯一一条「GPT 全球机器人产业日更」，每天北京时间 08:15 统计上一完整自然日。定时和运行记录在 ChatGPT 查看，报告和回执在即时 AI 查看。现有报告可用「请求更新所选日期」重新登记。

ChatGPT 先按指定日期调用 `claim_robot_report`，领取成功后自己联网打开并核对出处。使用本页 JSON v1 契约和领取回执调用 `submit_robot_report`。检索或校验失败时调用 `fail_robot_report` 登记原因。ChatGPT 会话中输出中文日报、核验过的来源和实际入库回执。收到 `already_delivered` 时报告当天已入库。

## 私有令牌接口和手动调试

1. 已授权的运维人员可用脚本测试回传接口。如未指定日期，优先领取主人手动请求，然后在北京时间 08:00 后领取上一自然日。
2. 用中文、英文、日文、韩文等检索产业事件。打开各报告引用的原始页面，核对发布时间、统计范围和事实。以企业、协会、交易所、官方项目或论文作为技术及商业事实的主要证据。主动发现列为扩展样本。复核同一事件的多语言和转发报道，合并在同一事件下。
3. 将报告写到 Git 外。服务端校验字段、日期与数字，复算样本统计，返回日期和修订号。执行器收到回执后即完成。无来源、联网失败或校验失败时按相应原因回报，页面显示最近成功报告及本次状态。
4. 在「机器人信息监测 → GPT 全球产业信息监测」核对日期、数据状态、报告版本、来源链接和双渠道对照。「请求更新所选日期」会登记一项待领取作业。支持手动运行一次同一执行器，也可以由已经接入的定时执行器领取。

### 令牌配置

- 在即时 AI 服务环境的 `INSTANT_AI_ROBOT_GPT_TOKEN_FILE` 指向一个权限为 `0600`、服务进程可读的私有文件。内容为密码学随机 Base64 URL 安全令牌，43 至 128 字符。由运营者在目标执行环境的私有凭据中配置同一令牌，脚本默认路径为 `~/.config/instant-ai/robot-gpt-token`。轮换时替换两端文件；如需立即停止回传，将服务端文件移出配置位置。日志、命令参数、会话提示、Git 和报告正文均避免放入令牌。
- 用目标授权执行环境手动跑一次真实回传，确认联网、领取、提交、相同请求重传、失败回报和页面版本。再运行一个不同日期，确认权限、回执、覆盖提示和旧报告保留。
- 一次临时故障在 15 分钟后可领取，未完成的领取一小时后过期，每日期最多三次。主人可以重新登记以重置次数。无授权回传时，页面显示等待或未收到状态。

示例命令在执行器中运行，`$work` 为有权限保护的 Git 外目录。仅在收到 `state=claimed` 后开始检索。

```bash
umask 077
work=$(mktemp -d)
python3 scripts/submit-robot-gpt.py claim > "$work/claim.json"
# 经联网检索核实后，把报告 JSON 保存为 "$work/report.json"。
python3 scripts/submit-robot-gpt.py submit --claim "$work/claim.json" --report "$work/report.json"
# 如已领取而搜索不可用，执行：
# python3 scripts/submit-robot-gpt.py fail --claim "$work/claim.json" --reason search_unavailable
```

手动指定历史日期使用 `claim --day YYYY-MM-DD`。改写已有报告前先用页面发起一次更新，由领取回执携带基准修订，避免旧结果覆盖新修订。传输超时可以用原领取和原报告文件重试。收到 `superseded` 表示旧回执仍可查，同时已有更新的生效版本。

## JSON v1 数据契约

内容为 UTF-8 JSON。请求体上限 192 KiB。统计区间是 `Asia/Shanghai` 目标自然日的半开区间，开始和结束都使用带时区的 ISO 8601。生成时间在该日期结束之后。无实际时分但来源有明确发布日期时只传 `YYYY-MM-DD`。只有能核对日期属于目标日的条目才计入日度样本。外部数据发布期和实际统计期写在指标口径。各文本使用单行。

| 字段 | 结构与规则 |
| --- | --- |
| `schema_version` | 整数 1。未知字段会被拒绝。 |
| `day` | 已结束的北京时间自然日。可补交最近 366 天。 |
| `window` | 对象 `start, end`，示例 `2026-12-26T00:00:00+08:00` 至 `2026-12-27T00:00:00+08:00`。 |
| `generated_at` | 带时区的报告生成时间。 |
| `scope` | 对象 `state, sample, method, regions, languages, confidence`。覆盖状态为 `complete`、`partial` 或 `unavailable`。样本名与统计方法须在相同口径中保持固定。 |
| `sources` | 至多 200 项。每项 `id, title, url, kind, published_at`。链接必须为可公开访问、无凭据的 HTTPS。来源类型为 `primary`、`media`、`research`、`dataset`。时间不详可为 null。 |
| `articles` | 至多 200 项。每项 `source_id, cohort, relevant, tone, categories, companies`。归属为 `fixed` 或 `discovery`。相关性为布尔值。情绪为 `positive`、`neutral`、`negative`、`unknown`。不相关条目的情绪为 `unknown`，分类和企业为空数组。 |
| `events` | 至多 60 项。每项 `id, title, kind, status, summary, source_ids`。类别为 `technology`、`commercial`、`risk`、`other`。状态为 `confirmed`、`announced`、`unverified`。至少关联一项本日相关条目。确认的技术、商业进展须有第一方或研究原文。 |
| `external_stats` | 至多 40 项。每项 `metric, unit, value, source_id, scope, reason`。有值必须有可追溯来源，`reason` 为 null。数值未知时 `value=null`，填写 `reason`。各统计单位按来源保留。 |
| `gaps` | 数据缺口字符串数组。覆盖部分或不可用时至少写明一项具体缺口。 |

固定样本建立后记录稳定的来源清单和样本版本。只在实际枚举各固定来源当日的全体条目，含与机器人无关的条目，且存在可复算分母时标记 `complete`。主动搜索或链接集合用 `discovery`，若只取得检索样本，覆盖标记为 `partial`。样本口径变更时修改样本版本，保留旧日数据。第三方指标须保留原始来源和单位。来源缺失用空值加原因，搜索引擎的约略结果量不入库为统计数字。

- 样本报道数和情绪统计来自实际列出的去重条目，包含固定和主动发现。事件按来源合并，默认独立事件数剔除 `unverified`。
- GPT 报道关注度是固定样本中去重机器人条目占全部去重条目的比例。热度以之前连续 28 个同口径完整日的平均关注度为 100。日变化和七日变化分别计算较 1 日和 7 日前的相对关注度。历史缺口、样本变化、基准低于 0.1% 时，保留空值和原因。
- 主页面现有历史趋势保留即时 AI 自主采集数据。GPT 页面显示独立热度以及样本报道数，两个渠道可比较，统计数字保持独立。同一规范化公开链接在交叉对照中出现一次，其余同标题候选需要核对。
- GPT 报告与数据发送者都不能保证外部出处真实。服务器校验引用关系和统计规则，报告可从页面打开原始出处复核。

## 本机验证与回退

使用 Git 外的临时 `INSTANT_AI_LIBRARY_ROOT` 和本机回环地址做隔离验收。脚本的 `--endpoint` 接受正式 HTTPS 域名或本机回环测试地址。生产报告通过读取主人认证的 `GET /api/robots/gpt` 核对，机器令牌只用于 `POST /api/robots/gpt/worker`。带主人登录及原有请求保护的 `POST /api/robots/gpt` 接收人工排队或经过校验的人工导入请求。

业务数据保存在 `robot-monitor/gpt-monitor.db`。由既有机器人轮询生成在线备份。恢复前先暂停回传并保存当前数据库。恢复整库须在停止应用时使用已校验的 SQLite 快照，防止 WAL 与旧快照混用。应用回退时保留该库，旧版自动采集可以继续使用自己的 `monitor.db`。
