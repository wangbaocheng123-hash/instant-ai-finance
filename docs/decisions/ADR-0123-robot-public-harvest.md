# ADR-0123 机器人公开资讯和开发社区增量采集

2026-12-27，0.44.3 开发分支采纳。优先增加可核验的实际样本，沿用现有页面、分类规则、固定样本和热度计算方法。

## 复用与边界

沿用本仓库 85265d20976bc9eee4087fb3b60f392189f757dd 的以下实现。所有路径以 product/instant_ai/ 为基准。

- robot_monitor.py 的 run_monitor、tick、_ingest_feeds 和 _observe 承担调度、最多三个采集工作线程、条件请求、去重及入库。rebuild_days 按发布时间重建有新增的历史日期，保留实际读取时间和版本。不会把回补的新闻全记到采集当天。
- robot_sources.py 的 fetch、robots_allowed 复用 official_monitor.py 的 _fetch_official_channel，锁定 HTTPS 主机，按站点规则和请求预算采集。collectors.py 的 parse_feed 沿用已有解析、清洗和时区参数。新增两个列表解析器只读标题和日期，不继续访问条目链接。无有效日期或结构失效时记录失败，保留历史。
- robot_opinion.py 的 opinion_days、_save、snapshot 和 sources_for_day 接收论坛样本。继续用 Git 外的机器人库、备份和主人只读接口。无数据库结构迁移，无新依赖、第三方源码、账号、登录态或付费服务。数据仅供主人研究。跳过拒绝访问、需要额外授权、不可确认的页面，原始响应不进 Git。
- 新增资讯按 expanded 存放，重合的固定样本仍按原规则去重。限最近 30 天的有日期条目，保留来源、标题、原链接、发布日期、抓取时间。低频专栏不要求每日有数据。宽泛科技流只依据标题，过滤明确的聊天机器人和同名游戏。中日韩之外的来源地区未核实则留空。原有分类词库、热榜、博主采集、机器人固定样本及权重不变。

## 渠道和实测

下表为北京时间 2026-12-27 在隔离环境发起的实际请求。候选指列表解析后可供检查的条目，命中指在时间窗内通过原规则写入的记录，尚未跨来源合并。间隔为成功后的最短计划分钟数，原调度循环约每 15 分钟检查到期项目。完整 URL 与请求配置见 robot_sources.py 的 INDUSTRY_FEEDS。

| 资讯列表 | 间隔 | 候选 | 命中 |
|---|---:|---:|---:|
| [中国机器人网](https://www.robot-china.com/news/) | 60 | 126 | 16 |
| [OFweek 机器人网](https://robot.ofweek.com/) | 60 | 79 | 15 |
| [IT之家](https://www.ithome.com/rss/) | 30 | 60 | 2 |
| [cnBeta](https://www.cnbeta.com.tw/backend.php) | 60 | 148 | 1 |
| [Robot Start](https://robotstart.info/rss20/index.rdf) | 60 | 50 | 33 |
| [韩国机器人新闻](https://www.irobotnews.com/rss/allArticle.xml) | 60 | 50 | 46 |
| [AI Times](https://www.aitimes.com/rss/allArticle.xml) | 60 | 50 | 3 |
| [Heise](https://www.heise.de/rss/heise-atom.xml) | 60 | 150 | 1 |
| [Tech Xplore](https://techxplore.com/rss-feed/robotics-news/) | 60 | 30 | 20 |
| [Robohub](https://robohub.org/feed/) | 120 | 75 | 11 |
| [Robotics & Automation News](https://roboticsandautomationnews.com/feed/) | 60 | 15 | 2 |
| [IEEE Spectrum 机器人专栏](https://spectrum.ieee.org/feeds/topic/robotics.rss) | 120 | 30 | 9 |
| [TechCrunch 机器人专栏](https://techcrunch.com/category/robotics/feed/) | 120 | 20 | 4 |
| [英伟达机器人技术](https://blogs.nvidia.com/blog/category/robotics/feed/) | 120 | 18 | 3 |
| 合计 | | 901 | 166 |

对照上一轮隔离采集库的只读副本，扩展样本有效篇数从 23 增至 188。12 月 24 日 IEEE 两个列表有一篇链接相同，净增 165 篇。固定样本有效篇数保持 1。新增记录分布在 11 月 30 日至 12 月 27 日的 25 个日期，其中 12 月 27 日 3 条。重放同批结果没有新增。新闻篇数不等于独立事件数，也不能据此估算日均产量。两路韩国 RSS 未标时区的时间按 UTC+9 转换，显式时区优先。中国机器人网根据日期路径取日，OFweek 核对同一卡片的月日和链接年月，不填虚构时分。

## 社区取样与断点

- [Open Robotics 公开帖子](https://discourse.openrobotics.org/posts.json) 使用独立的帖子分页，区别于既有 latest.rss 新闻线索。每小时优先取最新页，其余轮次按 before 递减，每次最多一页、每页最多 50 条，补至北京时间今天及此前 30 天的边界。高峰期最新页与前次无重叠时优先补中间页。游标保存在 meta 的 ros-forum 项，与样本同事务提交。无效分页不推进，普通失败等待 30 分钟，403、429 或不允许访问时等待 12 小时。
- 仅记录可见的普通主帖与回复的编号、标题、时间、链接及类型，忽略隐藏帖、已删除帖和系统事件，不保存用户资料与评论正文。按帖子编号合并，无法直接证明完整覆盖，统一标为部分样本。没有观察到的数量留空。社区样本独立于新闻篇数，不能推算平台总量或全球讨论总量。
- 隔离验证按页推进测试库调度时间，真实请求 10 页，实际保留 496 个唯一帖子编号和 496 条唯一链接，涉及 215 个主题。11 月 27 日至 12 月 27 日有样本的 30 个日期共 168 条主帖、328 条回复。仅看含今天的最近 30 个自然日为 163 条主帖、320 条回复。重开测试库重读最新页，仍为 496 条，备份和主库 integrity_check 均为 ok。
- Google 新闻的候选检索地址未通过本次 robots 检查，Bluesky 搜索和 The Robot Report 返回 403，未纳入新增入口。抖音仍沿用既有公开榜样本，未取得全站发帖和评论。单次实测不证明长期稳定性或生产可访问性。

## 验证与回退

product/tests/test_robot_harvest.py 覆盖日期解析、错误页、内容预算、旧日期补入、重复采集、断点、分页缺口、隐私字段、访问限制及失败保留。发布后优先核对各源首次成功时间、之后一轮的新增以及社区游标推进。若回退，切回旧程序即可停止新增请求，保留既有观察、历史与备份。旧版仍可能展示已取得的扩展样本，不清库。
