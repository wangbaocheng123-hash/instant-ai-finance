# ADR-0124 机器人信息的直接样本、公开引用和研究资料

2026-12-27，0.44.4。沿用 ADR-0123 的扩展采集机制。目标是增加实际取得的资料，保留来源和口径。固定样本、排行和综合权重不变，不新增曲线。

## 来源和核实办法

| 来源 | 可采范围 | 运行方式 |
|---|---|---|
| [安川电机](https://www.yaskawa-global.com/feed) | 企业官方新闻，仍需命中机器人语境 | 每 180 分钟 |
| [Europe PMC](https://europepmc.org/RestfulWebService) | 机器人研究，按题名查询最近 30 天首次发表日期。保留 MED、PMC 和 PPR 记录号及原链接，PPR 标作预印本。研究记录可能包含同文不同版本 | 每 6 小时，按日期降序取至多 500 条 |
| [GitHub Releases](https://docs.github.com/en/rest/releases/releases) | NVIDIA Isaac Lab、Isaac ROS、Hugging Face LeRobot、Google DeepMind MuJoCo、ROS Nav2。过滤草稿和预发布。软件版本发布只证明发布行为 | 每天每库最多 15 条，回看 120 天 |
| [GitHub Issues](https://docs.github.com/en/rest/issues/issues) | Isaac Lab、LeRobot 和 Nav2 各取最新 40 项，排除拉取请求和仓库不符的链接 | 每 180 分钟 |
| [DEV](https://dev.to/api/articles?tag=robotics&per_page=50) | robotics 标签公开文章，作者观点未独立核实 | 每 120 分钟最多 50 条 |
| [Mastodon 标签时间线](https://docs.joinmastodon.org/methods/timelines/) | mastodon.social 可见的 robotics、humanoidrobot、humanoid、机器人和ロボット公开样本。humanoid 还要有机器人语境。拒绝非公开、敏感、转发和标签不符内容。只留人工查阅需要的标题片段和永久链接 | 每小时每个标签最多 40 条，跨标签按原链接去重 |

上述均为有界样本，不能视为全网发帖量、平台总量或已验证的技术突破。按北京时间分别记录发布时间与取得时间。新增 GitHub 任务复用现有主机，站内请求串行，同轮共享 robots.txt。遇 403、429 时该批剩余同站任务暂缓，读取限流重置时间、秒数及连续失败次数决定下次尝试。其他站点独立进行。

## 五个平台

- [TikTok Display API](https://developers.tiktok.com/docs/en/tiktok-api-v2-video-list) 限授权用户，读取最近一页公开视频。服务端令牌文件变量 INSTANT_AI_TOPIC_TIKTOK_TOKEN_FILE，需 video.list。未使用限定研究资质的 Research API。
- [Facebook Page](https://developers.facebook.com/docs/graph-api/reference/v27.0/page/published_posts) 沿用既有读取器，已接收的相关公开题材结果只读复用。若配置 INSTANT_AI_ROBOT_FACEBOOK_PAGE 数字主页和 INSTANT_AI_TOPIC_FACEBOOK_TOKEN_FILE，可每小时读该授权主页一页。不能任意读取个人动态。
- [Instagram 专业账号](https://developers.facebook.com/docs/instagram/platform/instagram-api/changelog/) 只读取持有人授权的媒体一页，令牌变量 INSTANT_AI_TOPIC_INSTAGRAM_TOKEN_FILE。所有令牌均由服务器读取，沿用 topic_platforms.private_key 的文件约束，不在浏览器、URL 或 Git 中存放。
- [X](https://docs.x.com/x-api/getting-started/pricing) 未开通新计费渠道。X 与[微信视频号](https://channels.weixin.qq.com/)支持授权导出和公开引用。未核实到适合本项目免授权取得微信视频号全站动态的官方接口，不使用公众号文章代替。仅保留可辨认的 weixin.qq.com/sph 公开分享链接，无法确认的内容不计原帖。
- 五个平台均识别有权使用的服务端快照。未配置时不主动探测私人账号，不请求任何付费接口。微信视频号分享短链无法证明指向同一作品的其他分享地址，去重界限为分享标识。
- 从已取得的行业 RSS、Hacker News、Open Robotics 及新增讨论中识别具体作品链接，移除追踪参数，不追踪跳转，不访问个人主页。引用按引用页日期展示，同时保留引用页和目标链接。引用本身不能证明原帖日期、内容、可用性或热度。授权样本按平台及作品标识去重，引用按平台、作品标识、引用页去重，计数取不同作品标识。

## 复用、存储与回退

基于本仓库 9bb559ae682ed280b6725d15c1b6e81ebd1ead03，复用 product/instant_ai 下 robot_monitor.py 的 tick、_ingest_feeds、_observe 和 rebuild_days，robot_sources.py 的 fetch、robots_allowed 和 parse_entries，robot_opinion.py 的 _save 以及 topic_platforms.py 的 facebook、private_key。无外部源码复制、新依赖或付费订阅。接口文档仅用于核对请求格式。实际端点和预算见 robot_sources.py 的 ROBOT_PROJECTS、RELEASE_FEEDS、DISCUSSION_FEEDS 和 RESEARCH_FEED。

在 Git 外的既有机器人库幂等新增 social_posts、social_refs 和索引。只保留必要元数据，按需查阅，不采个人资料，不用于模型训练。meta 保存授权来源运行状态和题材游标。沿用已有备份，旧程序可忽略新增表。回退保留数据，停止本版新增请求。新增数据仅通过原有主人会话查看，回环诊断仅输出状态、数量，不返回标题、链接、密钥或账号。原 ChatGPT 任务、罗盘、北京服务和 YouTube 配置均不修改。

## 开发环境实测

12 月 27 日实际取得 Europe PMC 432 条文献记录，含 48 条预印本，分布在 11 月 28 日至 12 月 26 日。五个仓库正式版本共 21 条。一次三库测试取得 20 条开发问题，后续复核第三库遇到 403 限流。另一轮 DEV 50 条、Mastodon 84 条，重放无增长。已追溯 X 和 Instagram 各一个公开引用，不能算直接抓取。授权原帖读取使用隔离测试数据验证格式和权限边界，未冒充线上实收。线上情况另记 STATUS.md。
