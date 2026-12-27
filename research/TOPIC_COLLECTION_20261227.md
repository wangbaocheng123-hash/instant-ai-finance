# 自由题材与分平台采集复核

2026-12-27，北京时间。本地 0.43.0 候选。取数依据、边界及回退见 ADR-0118。

## 开源项目怎样取得数据

| 仓库与核对版本 | 具体源码 | 本次采用的思路 |
|---|---|---|
| [TrendRadar](https://github.com/sansan0/TrendRadar/blob/8ee26026ba6c11dec41a95fb3895a7162876caa1/trendradar/crawler/fetcher.py)，GPL-3.0 | fetcher.py 的 DEFAULT_API_URL 默认指向 NewsNow 的平台榜单服务 | 统一调度和关键词过滤。聚合方有自己的刷新时间，不能替代单个账号检查 |
| [NewsNow](https://github.com/newsnext/newsnow/blob/a9e1fc04febbf0c5c6388a43e37156478d0c2f0b/server/sources/toutiao.ts)，MIT | server/sources/toutiao.ts 的 defineSource 按平台提取标题和链接，此前核对见 ROBOT_PLATFORM_SOURCES_20261227.md | 独立采集器、统一记录、故障隔离 |
| [RSSHub](https://github.com/DIYgod/RSSHub/tree/5151c3233bc7bacfaecc6e4f01aba2b60022d683/lib/routes)，AGPL-3.0 | douyin/user.ts 和 kuaishou/profile.ts 读取主页。xiaohongshu/user.ts 中 getUserFeeds、getUserWithCookie 按可用权限读取笔记。weibo/keyword.ts、weibo/user.ts 区分检索和指定账号。youtube/channel.ts 指向官方频道订阅 | 小红书、快手、微博允许各自启用回环授权订阅。YouTube 可按频道订阅。没有安装 RSSHub、复制源代码或读取用户浏览器登录数据 |
| [hot-search-crawler](https://github.com/solarhell/hot-search-crawler/tree/429747ef99ad20342a6f983d0be062a7c21d6994/internal/source)，MIT | weibo.go、douyin.go、xiaohongshu.go 各自实现 Fetch 和结果解析。检查了该提交的 LICENSE 及 [公开榜单](https://solarhell.github.io/hot-search-crawler/latest.json) 的 boards、ok、fetched_at、items、rank、url | 复用其对外发布的标题和榜位，不引入仓库代码。一次读取，逐榜校验时间、成功状态和平台域名；空结果、超两小时、未覆盖该窗口、上游限流均不能记为零热度 |

[YouTube 官方搜索](https://developers.google.com/youtube/data/reference/rest/v3/search/list)按词检索需独立 API 授权。没有借用机器人频道密钥。[Meta Page 主页帖子](https://developers.facebook.com/docs/graph-api/reference/page/published_posts)须具有对应主页的读取能力。没有创建应用或购买服务。上述渠道只收集允许读取的公开元数据，页面内容及外部标题均按数据处理。上游仓库和锁文件保持原状。

## 联调记录

三个题材均由本机回环服务通过 POST /api/topics 建立新任务。通过实际请求与 SQLite 的 hits 关联表核对。表中关联数包含非命中候选，不能用作相关文章数。截图使用隔离任务的返回结果，未将截图、实际标题、作品原文、环境变量或库文件加入 Git。

| 题材及时间 | 请求与实际入库 | 结果 |
|---|---|---|
| 足球，14:58:03，任务 75643109a4ca4dfa8fcf3f929fe69f53 | 七个公开来源返回 HTTP 200。谷歌 100 条，BBC 31 条，卫报 236 条，CNBC 30 条，彭博 11 条，必应当时空结果，科技社区榜单 30 条。任务关联 173 条 | 近 24 小时命中 10 篇，8 家来源，固定样本 1/149。热榜未进入分母 |
| 芯片，15:14:10，任务 0ff3863900ef426f8037e833a4436740 | 首次在 14:58:14 查询，必应中文组合词空结果。改用英文别名补充中文检索。15:14 复测先返回已有 60 篇，谷歌 100 条、必应 11 条、科技社区榜单 30 条均 HTTP 200，其他直连依各自限速复用。关联 391 条 | 63 次原始命中，62 篇，55 个估计事件，34 家来源。7 日窗口仅有可用的近 72 小时新闻明细，固定样本关注度为空。独立博主库 4 条真实作品摘要经回环签名提交，重复批次逐项返回 duplicate。命中 1 人的 4 条线索，无完整覆盖，回应率、评论增量均为空 |
| 高铁、铁路，15:08:15，任务 1c07f40b232c4bb99a80c461fe66f9c6 | 必应 11 条、BBC 32 条、卫报 240 条、CNBC 30 条、彭博 11 条，均 HTTP 200。任务关联 306 条 | 9 篇、8 家来源。14:50 的第三方微博和抖音各核对 20 个榜位，分别命中 1、0 条；小红书上游限流，未补零 |

实际微博网页仅返回访客验证，另一路返回 403。两条已有 YouTube 频道的官方公开订阅均返回 503。快手、小红书和微博指定账号未配置授权订阅，Facebook 未配置主页许可。抖音接收端和授权历史回传只在隔离环境联调，未从本机连接北京正式浏览器或启用新后台程序。没有把这些检查报告为既有平台全部可用。

## 验收方式

- 专项测试 product/tests/test_topic_monitor.py 运行 14 项。含同名不同人、单人十篇、56 人中 50 人查全、32 人回应、76 篇、64% 和 15/7/6/4 四类观点，首响合计、无快照、回退、撤回、修订、断点重领、防重放、历史保留、分组和订阅、平台与新闻隔离。
- client/instant-ai/tests/topic-monitor-browser.cjs 用构建目录和本机隔离响应目录运行。依次读取 actual0.json、actual1.json、actual2.json，分别为新闻、双渠道、含平台的 view 响应。使用真实响应回放测试界面和请求乱序。320、390、1440 像素均通过。robot-monitor-browser.cjs 验证 390 和 1280 像素下的机器人历史、日报、17 个板块以及独立刷新。
- 事件关联、观点、阶段、地点和语种基于明确的标题词及文本规则。跨语种、隐喻和复合事件可能漏并或误并。检索条件和涉事博主观点可人工纠正。活跃博客库受现有作品可读范围限制。主页仅部分覆盖时不计算完整回应率。公开平台的接入条件、调度和回退见 docs/TOPIC_MONITOR_RUNBOOK.md。

## Windows 验收结论

- TypeScript 与 Vite 0.43.0 正式构建、16 项 Node 契约全部通过。浏览器实际使用构建后的静态资源。手机导航随新增抓取入口增至 10 项，对应契约已同步。原刷新、机器人日报和新题材浏览器通过。
- Python 3.14.2 的隔离专项 14 项通过。全量 485 项里 439 项通过，26 项跳过，16 项错误、4 项断言失败。同环境未改动的 5d69eb0 共 471 项，26 项跳过、15 项错误、4 项断言失败。两次有 18 项共同未通过，涉及 Windows 数据库删除文件占用、POSIX 文件权限、符号链接及中文报时运行环境。基线有一次原录音接口连接中止，候选有两次原博主及模型资料接口连接中止。两项候选连接中止及手机壳契约单独重跑 3 项通过。没有放宽原服务的文件权限或删除测试。
- 本地签名回环测试先见一次 Windows 未读请求体导致的连接中止，已在新路由限制请求大小、读完有界请求体后再返回登录拒绝，随后通过 14 项专项和完整回归里的对应测试。生产 Linux 检查仍须正式发布时执行。

## 0.43.1 渠道状态实测

北京时间 15 时 38 分在本机 Git 外隔离目录运行 Monitor、topic_channels.first_checks 和 probe，通过主人操作 channel_feed 增加 nvidia-blog 后用 channel_check 检测。Google 和 Bing 的检测词为「机器人」。新建查询与持续监测均为零。没有接入云端库或北京程序。

| 线路 | 结果 |
|---|---|
| 谷歌、必应新闻 | HTTP 200，各有 100、10 条可用条目 |
| BBC、卫报、科技社区、CNBC、彭博 | 依次为 32、241、29、30、12 条 |
| 微博、抖音第三方榜单 | 各 20 个可核对榜位 |
| 目录中新增的 NVIDIA 官方博客 | HTTP 200，18 条 |
| 小红书第三方榜单、微博热搜直连 | 分别为上游限流和访客验证。未覆盖记为异常 |
| 抖音实时检查与资料回传 | 专项测试核对心跳过期、恢复和工作回执。隔离库无真实心跳，保留待接入 |

此处只说明当时本机连通情况。各数字表示成功解析的条目，不能作为主题命中数或云端健康证明。测试覆盖查询不被检测污染、空数据、限流、重复请求、独立榜单、重新启动、持续任务范围和账号输入边界。浏览器使用上述脱敏检测快照，新增 YouTube 账号按钮流程使用测试替身，不能据此推断真实 YouTube 接口可用。真实授权状态以实际部署后界面为准。
