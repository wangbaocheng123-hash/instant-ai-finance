# ADR-0117 机器人日报使用 ChatGPT 原生定时

- 日期 2026-12-27
- 状态 本地实现，待正式发布与 ChatGPT 定时环境验收
- 关联 [ADR-0030](ADR-0030-chatgpt-direct-cloud-mcp-oauth.md) 和 [ADR-0113](ADR-0113-robot-gpt-report-intake.md)

主人要求由其 ChatGPT 账号内的原生定时任务定时检索、生成、推送日报并回传即时 AI。旧生产 Codex 的定时器和服务已删除。日报、修订、失败记录和统计继续使用机器人报告库。

新增 `/mcp/robot-gpt`，提供领取、提交和登记失败三个工具。专用 OAuth 签发地址为 `/oauth/robot-gpt`，授权复用现有主人身份、五分钟一次性授权码和 PKCE 校验。30 天令牌绑定专用资源与 `robot.reports.write` 权限。主人 Cookie、机器人回传令牌与现有资料智能体只读令牌使用各自的边界。OAuth 客户端和一次性代码摘要存放在项目 Git 外 `robot-monitor/robot-oauth.db`。

日期、来源字段、幂等重传、任务租约和保留有效版本均由现有报告库验证。即时 AI 页面链接到 ChatGPT 定时列表，在本站显示实际收到的日报状态。ChatGPT 侧需要实测计划执行的写入权限与两日真实报告的入库和幂等回执。保留既有私有令牌接口供已授权手动操作。
