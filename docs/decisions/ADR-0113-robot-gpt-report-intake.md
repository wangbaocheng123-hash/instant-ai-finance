# ADR-0113 即时 AI 独立 GPT 机器人监测回传

- 日期 2026-12-27
- 状态 接收服务已发布，生产凭据及日更等待启用
- 关联 ADR-0112 机器人产业监测

## 选型

即时 AI 持有认证的 HTTPS 接收地址。具备联网检索、受控出网和私有凭据的 GPT/Codex 执行环境可以领取日期、提交报告或回报失败。复用现有网站 HTTPS、单主人登录、机器人页面、样本链接和监测循环。接收令牌仅有机器人 GPT 作业权限，读取仍经过主人登录。

| 方案 | 结论 | 采用条件 |
| --- | --- | --- |
| 即时 AI 接收接口与已授权的执行环境 | 采用 | 由执行环境完成真实联网检索和 HTTPS 回传，凭据存于 Git 外。现有博主连接为只读。ChatGPT 定时任务需在目标环境中实证执行权限。 |
| 服务器主动调用 OpenAI Responses API | 备选 | 可用 web search，但模型和联网工具涉及独立用量。启用需另行批准成本与预算。 |
| GitHub 数据文件或数据分支 | 不采用 | Git 用于协作和发布。每日报告、凭据和运行数据应保留在即时 AI 运行目录。 |

[OpenAI Responses 的联网搜索](https://developers.openai.com/api/docs/guides/tools-web-search?api-mode=responses) · [OpenAI API 价格](https://developers.openai.com/api/docs/pricing) · [OpenAI 自托管执行环境说明](https://developers.openai.com/api/docs/guides/agents-api/environments/self-hosted)

## 数据生命周期

`robot-monitor/gpt-monitor.db` 在第一次合法领取或导入时创建，保存 GPT 报告、每日期的不可变修订和独立状态。同日下载重试以规范化内容判重，历史修订可按版本读取。提交变更需要基于当前修订。备份利用既有机器人任务的运行循环，在 `robot-monitor/gpt-backups/` 保留最近 14 份 SQLite 在线备份。回退应用版本时可以保留该库供恢复。

GPT 固定样本、主动发现条目、第三方原始口径和自主采集各自保留。仅用 GPT 固定样本计算报道占比及热度。自主采集的现有热度和任何 GPT 第三方统计不参与计算。两个频道的来源按公开规范化网址核对，跨媒体同标题留给人工核实，独立事件不相加。报告中的第一方证据关系经过契约校验，编辑判断和统计依据可从来源回查。

运维、数据契约及启用步骤见 [独立 GPT 监测运行说明](../ROBOT_GPT_MONITOR_RUNBOOK.md)。
