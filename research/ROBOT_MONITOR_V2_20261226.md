# 机器人信息监测 V2.0 首期选型与验收

2026-12-26。分支 feature/robot-industry-monitor。当前目标是先上线真实采集和日度积累，逐步扩充可比样本。

## 开源评估

版本为实施当日可核实的最近正式发布或源码快照。没有 GitHub 最新 release 的仓库以已核实提交定位。评估使用公开源码目录、构建配置和运行说明。本轮没有复制开源项目代码或安装额外服务。

| 对象 | 已核实版本与许可证 | 主要源码证据 | 适配与成本 |
| --- | --- | --- | --- |
| [Media Cloud Story Indexer](https://github.com/mediacloud/story-indexer/tree/43e7f01a1f56743baca2a1dab53e3030837895b4) | 43e7f01 · Apache-2.0 | indexer/workers/fetcher/rss-puller.py、rss-queuer.py、sched.py、docker/docker-compose.yml.j2 | 采用固定媒体目录、发现与长期计数分离的思路。完整索引需队列和索引服务，现有主机不部署。独立 Search API 有配额和注册条件，未接入。 |
| [Apache Nutch](https://github.com/apache/nutch/tree/bb5df9c8cc23b17078377700f7417611470ab6d5) | 1.23，源码 bb5df9c · Apache-2.0 | CHANGES.md、src/plugin/feed、src/java/org/apache/nutch/fetcher | JDK 17，分布式模式有 Hadoop 成本。小白名单不需要部署。 |
| [Scrapy](https://github.com/scrapy/scrapy/tree/5a327c210739f002b1ab422f1d1a4b332df826a3) | 2.20.0 · BSD-3-Clause | scrapy/core/scheduler.py、scrapy/spiders/sitemap.py、scrapy/downloadermiddlewares/robotstxt.py | Python 可接，需独立事件循环与维护。首期复用现有 HTTP、限速、RSS 和 robots 机制。 |
| [Trafilatura](https://github.com/adbar/trafilatura/tree/195a969613c8f262128b7238b534d372a56db2f5) | 2.4.0 · Apache-2.0（仓库许可证） | trafilatura/core.py、pyproject.toml | 正文和元数据提取可作为获准的单站补充。首期只保存标题与出处，不安装。 |
| [RSSHub](https://github.com/DIYgod/RSSHub/tree/2b7d0f22a1f79c6f33794ac1cfe8bf84b5b9c2cf) | v2026.12.26-9026.g2b7d0f2 · AGPL-3.0 | lib/magpie/feed.ts、lib/routes/apnews/sitemap.ts、docker-compose.yml | 有大量转换器，单路由的访问与使用条件仍须审核。直接使用发布方订阅，不额外部署。 |
| [gdelt-doc-api](https://github.com/alex9smith/gdelt-doc-api/tree/41220163fbab99982e4dca3a05d25a95b49896d7) | 1.12.0 · MIT | gdeltdoc/api_client.py、filters.py | 原始 TimelineVolRaw 适配已实现，实际接口目前从生产区返回 429。只保存确认的 UTC 日计数，失败退避。 |
| [NewsNow](https://github.com/newsnext/newsnow/tree/a9e1fc04febbf0c5c6388a43e37156478d0c2f0b) | v0.0.44 · MIT | server/sources/baidu.ts、server/sources/bilibili.ts | 热榜插件结构作参考。项目授权不等于平台数据授权。首期使用已核验的 HN 和 Bluesky 公开接口。 |
| [DailyHotApi](https://github.com/imsyy/DailyHotApi/tree/d634267ac3407cd43f5f6f9397bef43279296c97) | v2.0.8 · MIT | src/routes/baidu.ts、src/routes/bilibili.ts | 同上，未引入项目运行时或其取数逻辑。 |
| [TrendRadar](https://github.com/sansan0/TrendRadar/tree/a0bf3b4e759b1cc60b0605126548309b46d5700f) | a0bf3b4，另见 UPSTREAM_LOCK 历史锁 · GPL-3.0 | trendradar/crawler/fetcher.py、trendradar/core/scheduler.py、config/timeline.yaml | 关键词与趋势的输入类型作参考。情绪模型能力未在本环境验证。独立实现轻量规则。 |
| [Datasketch](https://github.com/ekzhu/datasketch/tree/64a419ae937be5a4732753c114c367766581e60e) | v2.1.0 · MIT | datasketch/minhash.py、datasketch/lsh.py | 参考 MinHash/LSH 算法，少量候选用标准库实现可复核版本，无数值库开销。 |
| [Common Crawl](https://index.commoncrawl.org/) | 集合目录已读到 CC-MAIN-2026-51；cc-index-server 4e6af49，API 未标注代码 SPDX | https://github.com/commoncrawl/cc-index-server/blob/4e6af49748e0f7e3dffaf738baf66b8cf683e376/README.md | 索引按 URL 从网页存档取样，无法直接提供全文主题统计。历史网页还须逐站审核，不批量下载。 |

## 首批来源与频率

- 固定 v1 为即时 AI 已有 CNBC 头条及 CNBC 财经公开 RSS，加 IEEE Spectrum 全栏目 30 分钟。固定口径是公开频道样本，不代表全球全量。
- 扩展使用现有即时 AI 相关证据，加 [Open Robotics 公共 RSS](https://discourse.openrobotics.org/latest.rss) 60 分钟。可追溯到原 URL、上游频道、入库时间和规则版本。
- [Hacker News 官方榜单 API](https://github.com/HackerNews/API) 与 [Bluesky 公共 API](https://docs.bsky.app/) 各按小时观察前 12 名。当前不接微博、抖音等缺已复核授权的聚合路由。按已观察榜位保存，平台发帖量未知。
- [HN 搜索](https://hn.algolia.com/api) 每小时最多 12 条，[Crossref REST](https://www.crossref.org/documentation/retrieve-metadata/rest-api/) 每日最多 15 条，实际结果与论文元数据分列。忽略搜索返回的全站估算条数。日文、韩文、德文和中英文均有规则，首期主动检索词仍以英文为主。
- [arXiv cs.RO](https://rss.arxiv.org/rss/cs.RO)、[ROS 2 releases](https://github.com/ros2/ros2/releases)、[MoveIt 2 releases](https://github.com/moveit/moveit2/releases)、[IFR 新闻稿](https://ifr.org/ifr-press-releases/) 每日。只保存公开链接、标题和日期。开发实采复核 IFR 公开目录，包括全球在用工业机器人与专业服务机器人销量报告的历史发布日期。
- GDELT 每 12 小时到期并按失败退避。[Wikimedia Pageviews](https://doc.wikimedia.org/generated-data-platform/aqs/analytics-api/) 每日，开发源返回 403，没有凭据替换、绕过或零值。Media Cloud 与 Common Crawl 暂不开历史新闻回补。GDELT 若恢复，外部 UTC 原始统计留在独立序列。

12 个新增接入规格由每轮最多 3 个并行工作者处理，另从原新闻库读取固定 CNBC 两路。HN 单轮最多 1 个清单和 12 个条目，Crossref 最多 15 条结果。绑定固定 HTTPS 域名、严格同站取数、守 robots、保留响应大小/超时边界、来源失败后延迟重试。保存公开标题和链接，网页文字永远是数据。费用为现有服务器资源，没有开通额外订阅或模型调用。

## 当前限制及后续

- 固定媒体仅少量英语渠道，200–500 个为后续建设目标。应逐批验证许可、健康和时间戳并开始新固定样本版本。当前扩展曲线可保留更多语言来源的早期线索。
- 标题去重和有限跨语种规则覆盖的是高相似报道和一部分明确型号事件。产业倾向是标题线索，不能替代全文语义和人工核实。IFR 公开经营统计以发布数计，企业订单、交付传闻仍在待核组。估计的事件数不能当成审计后的全量。
- [深交所披露](https://disc.static.szse.cn/disc/disk03/finalpage/2026-05-19/16f1274a-c629-47f5-b186-794e757e3f85.PDF#page=1)核实 159530。尚无本模块正式授权的价格、成交量及点时历史序列，暂不绘制行情，未运行 1、5、10、20 日收益测试、不输出预测。历史研究使用首次观察时间、当时规则与滚动样本外窗口，再扣除可解释的资讯覆盖变化。
- 手机浏览器和桌面可独立切换时间及日期追溯。真实采集数量和线上核验以生产回执为准，模拟测试仅进入临时库和浏览器隔离请求。

## 正式验收

2026-12-26 21:36:16 北京时间，固定发布器启动 0.42.0，提交 cb8c7cc。447 项本地后端检查含三个真实隔离 HTTP 联调全部通过。服务器 447 项（444 通过、三个可选跳过），16 项前端检查及生产资源一致。桌面和 390 像素的页面、来源追溯、首次等待和关键词规则模拟通过。博主重连浏览器和公网两模块认证检查通过。

首轮 22 个来源中 17 个读取正常，包括全部三个固定来源和两个热榜。扩展样本当日记录 1 条去重信息，主动检索当日 1 条；固定样本当时无符合条件的机器人报道。GDELT、Wikimedia、GitHub 两个发布接口和 Crossref 现场暂未成功。前三类分别保留自己的时间轴。正式数据与回执在运行目录，抓取样本与验证记录在 Git 外 `/tmp/instant-ai-robot-v2`。
