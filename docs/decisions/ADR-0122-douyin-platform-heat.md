# ADR-0122 抖音平台热榜纳入机器人综合热度

2026-12-27，0.44.2 开发分支采纳。调整 ADR-0115 的抖音小时取样和 ADR-0120 的抖音补充样本约定。其他渠道及 ADR-0116 的固定新闻与平台各半权重不变。

## 背景和决定

主人要求抖音以平台维度与百度热搜、今日头条并列。之前第三方热榜已经进缓存，但在计算平台平均值前被排除。指定博主的观点只能回答特定账号如何表态，无法代表平台。复用 [已有第三方热榜](https://solarhell.github.io/hot-search-crawler/latest.json) 中的 douyin 榜单，不申请新接口，不增加抓取频率，不取登录态或授权外内容。单独标明抖音官网直连的可用性。

## 范围和存储

- 既有题材调度约每 600 秒检查一次共享榜单，完成探测后通知机器人库读取已提交缓存，常规采集循环可再次读取。校验成功标志、两小时新鲜度、域名、名次、唯一链接和标题。失败留空或保留当日有效记录并标示故障。
- 每期抖音榜按上游实际秒级北京时间标识。沿用 hotlist_snapshots 和 hotlist 的 hour 文本键，抖音新版保留时分秒。已采用旧小时键的过渡小时沿用原桶，避免重复统计。其他渠道保持原规则。hourly 和日覆盖仍按小时去重。每日独立话题按链接去重。排名指标小时内先取各期倒数排名和的均值，再按覆盖小时计算日均。
- 机器人运行库在 Git 外，幂等添加 hotlist_values 表，仅记录命中主题可用的上游整数热值，用于展示每日峰值，不换算播放、讨论、发帖数，不进入综合热度。继续使用已有备份。旧库只读时允许缺少新表。
- meta.douyin_heat_from 只在首次初始化时写入北京日期。此前日期使用 v1 的 11 个原有来源，生效日及以后使用 v2 的 12 个来源。抖音占比为当日命中观测次数除以当日有效观测榜位，作为一个来源与其他可用平台等权平均。有效样本零命中可计零，缺采不计零。跨统计范围不连线。微博、小红书补充榜及博主观点不参与。
- 今日头条个别榜位返回同站文章而非聚合页。继续按 ClusterIdStr 去重，核对 HTTPS、固定主机和数字文号，专题仍核对同一聚合 ID。移除跟踪参数。站外链接不接收。

## 证据、验收和回退

复用 instant-ai-finance 提交 85f789d2aebf42575015b3807d00ccd7fb8975d4 中 product/instant_ai/topic_channels.py 的 probe、topic_platforms.py 的 boards 与 _board_data、topic_monitor.py 的 Monitor._notify_news、robot_monitor.py 的 _shared_snapshot、project_topics、_activity_series、opinion_evidence、robot_platforms.py 的 read_toutiao 和 client/instant-ai/src/instant-ai/RobotOverview.ts 的 sources。未复制新的上游代码或引入依赖。

隔离联测时 21:10:27 北京时间的抖音榜可核对 20 个不同位置。下一轮检查取得 21:30:47 的新一期，加入隔离库早前一份样本后共 3 期、2 个小时段、60 个榜位，重读无虚增。21:27 获取的今日头条 50 个榜位里第 3 条为文章，原解析整榜失败，修复后用原响应重放得到 50 个不同聚合 ID。测试库、网页响应与截图位于仓库外。详见 test_robot_dashboard.py、test_robot_platforms.py、robot-monitor-browser.cjs。

发布前备份机器人库。回退应用时同步回退静态资源与缓存。旧版按每条记录作为一小时，不能直接用于解释新版抖音明细。需要回退统计时，在停写和备份验证后使用上线前副本，并另存升级后增量。未执行生产迁移或回退。

## 官方渠道评估

[抖音开放平台查询热点视频](https://developer.open-douyin.com/capacity-center-page/capacity-detail/7180573594794065975)允许网站应用申请能力。[实时热点词说明](https://open.douyin.com/platform/resource/docs/openapi/data-open-service/hot-video-data/get-current-hot-words/)列出的应用权限为 hotsearch，需申请，接口不依赖个人登录，文档提示榜单约每两小时更新。未申请、未启用该接口。个人登录仅适合在官方界面人工核对同一榜单。[抖音用户服务协议](https://www.douyin.com/draft/douyin_agreement/douyin_agreement_user.html?id=6773906068725565448)对自动获取内容设有限制，不接管浏览器登录态。未验证第三方来源对抖音数据的再授权范围。
