# 机器人热点获取渠道复核

## GitHub 项目源码对照

| 项目与本次版本 | 源码证据 | 复用决定 |
| --- | --- | --- |
| NewsNow v0.0.44，MIT | [a9e1fc04 · server/sources/toutiao.ts](https://github.com/newsnext/newsnow/blob/a9e1fc04febbf0c5c6388a43e37156478d0c2f0b/server/sources/toutiao.ts) 中的 `defineSource` 读取头条网页使用的公开接口。 [server/sources/github.ts](https://github.com/newsnext/newsnow/blob/a9e1fc04febbf0c5c6388a43e37156478d0c2f0b/server/sources/github.ts) 从公开 Trending 页面提取热门仓库。 | 采用逐来源适配和统一条目标识的模式。 |
| DailyHotApi 2.0.8 代码快照，MIT | [d634267a · src/routes/v2ex.ts](https://github.com/imsyy/DailyHotApi/blob/d634267ac3407cd43f5f6f9397bef43279296c97/src/routes/v2ex.ts) 和 [src/utils/getData.ts](https://github.com/imsyy/DailyHotApi/blob/d634267ac3407cd43f5f6f9397bef43279296c97/src/utils/getData.ts) 的 `handleRoute`、`get` 按来源取数并缓存。 | 保留独立的来源错误、定期重新采样和缓存边界。直接接入已实测的来源。 |
| RSSHub v2026.12.26-9026.g2b7d0f2，AGPL-3.0 | [2b7d0f22 · lib/routes/youtube/channel.ts](https://github.com/DIYgod/RSSHub/blob/2b7d0f22a1f79c6f33794ac1cfe8bf84b5b9c2cf/lib/routes/youtube/channel.ts) 提供频道路由和官方 Atom 链接。 [lib/routes/youtube/api/google.ts](https://github.com/DIYgod/RSSHub/blob/2b7d0f22a1f79c6f33794ac1cfe8bf84b5b9c2cf/lib/routes/youtube/api/google.ts) 读取上传列表并核对视频 ID。 | 参考官方上传列表接口，在现有 Python 服务内编写小型只读适配。 |
| TrendRadar 6.13.0，GPL-3.0 | [a0bf3b4e · trendradar/crawler/fetcher.py](https://github.com/sansan0/TrendRadar/blob/a0bf3b4e759b1cc60b0605126548309b46d5700f/trendradar/crawler/fetcher.py) 的 `DEFAULT_API_URL` 指向 NewsNow，按平台获取同类榜单数据。 | 参考分平台统计。平台响应和来源规则由即时 AI 自己核验。 |

四个项目使用独立浅克隆读取。此次仅复用公开接口和架构模式。原项目代码与许可证未并入即时 AI，未部署外部聚合实例。

## 直接采样

| 信号 | 已验证来源 | 保存的数据与计算 |
| --- | --- | --- |
| 有顺序的公开热榜 | 百度、Hacker News、Bluesky、今日头条 | 每平台每小时段保存一份实际返回的快照。匹配条目数 ÷ 实际观察的榜位数。日内话题按平台条目 ID 去重。加权分采用 1 ÷ 名次，并按成功观察的小时数归一。 |
| 热门列表 | V2EX、GitHub Trending | 保存实际读到的条目与主题计数，计算样本占比。列表次序仅用于遍历。 |
| 热门搜索 | Google Trends 美国、日本、韩国、德国、台湾地区 | 由官方 Trending now RSS 获取区域热词。分区保存观察小时、返回词数、机器人相关词与出处。样本分母是当天实际返回的热词位置，未将平台的搜索量估算用于统计。 |
| 公开讨论 | Hacker News 主题命中、Robotics Stack Exchange 问答 | 按发布时间归档的主帖、评论及回答。继续使用之前的独立口径。 |
| 指定视频频道 | YouTube Data API，当前待配置 | 只读展示波士顿动力和宇树科技公开上传及接口提供的单视频播放、点赞和评论数字。 |

用实际采集循环验证了全部 11 个小时快照来源。首次验收的几个通用榜单在该小时内未检出机器人命中，页面显示该次样本为零。时间覆盖未完成时标出缺口。没有回填未观察的历史榜单。

Google 公开导出依据见 [Trending now 官方帮助](https://support.google.com/trends/answer/3076011)。YouTube 频道发现依据见 [上传列表开发文档](https://developers.google.com/youtube/data/guides/implementation/videos)。

## 平台权限与后续验收

- 哔哩哔哩公开热门接口拒绝当前采集路线。网页只取得页面壳。抖音网页没有收到可验证的榜单数据。微博返回站点提示页。知乎和 Reddit 对目标路径有禁止规则。TikTok 与 X 尚无已核验的授权数据接入。页面按平台标记现状。
- YouTube 的频道 Atom 轮询路径当前不允许自动访问。官方 PubSub 文档所列地址测试只返回订阅说明。公开视频 API 无凭据时返回 403。现已编写正式接口适配和授权状态展示，已通过响应契约测试。真实 API 回执需要合法服务端凭据。
- Google 已调整 YouTube `mostPopular` 所覆盖的类别，机器人板块依赖指定频道。针对 YouTube 未授权的公开统计，只通过短时内存缓存展示 API 原值。跨视频或长期统计需要依据官方规则另行获得许可。参见 [API 版本记录](https://developers.google.com/youtube/data/revision_history) 和 [开发者政策](https://developers.google.com/youtube/terms/developer-policies)。
- 下一步优先接有明确授权的中文视频平台和具备机器人专门主题的公开数据源。连续记录足够的实际热点快照后，评估在同一平台、同一范围内的热点变化。
