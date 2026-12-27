# ADR-0121 综合热度主图和持续监测状态

2026-12-27，0.44.1 开发分支采纳。替代 ADR-0120 中净值对照、专项净值采集及样本不足时自动切换指标的规定，保留其余统计口径和证据边界。

## 背景和选择

主人希望首页首先看到机器人产业综合热度，并立即知道每个题材是否正在按计划抓取。输入框可能是草稿，最近的查询可能只执行一次，机器人服务健康也不能说明抖音采集已经完成。仅用这些信号都会误报。沿用现有计划和回执，在主图旁边展示独立的实时任务列表，手机上紧随主图。

## 决定与影响

- 默认展示综合热度。保留原来固定新闻占比、可观测平台平均占比各半的公式。扩展新闻柱按日统计，任务结果按各自滚动窗口计量。缺数断线，一天只有一个点。查看历史日不会移动任务的时间窗口。
- 移除 159530 对照及其专用定时请求，保留数据库已有净值记录。来源列表、渠道健康和外部数据排除该旧来源。其他财经渠道、已有任务与采集频率不变。
- 在原主人认证的 POST /api/topics 增加只读 watch_status 操作。按 watches 的 ID 查找最近一轮 jobs，同秒用 rowid 排序，并读取 results、platform_results、aggregates 以及 dy.requests 对应的扫描状态和心跳。仅读取计数和状态，不返回作者清单、正文、租约或凭据。添加 jobs(watch,created) 索引。无需复制业务数据。
- 使用服务器时间。显示计划频率、下次调度和查询截止时间。暂停后隐藏下次时间。逾期超过 60 秒标明延迟。本地归档、沿用快照和实际外取分开计数。无完整回执时显示待回传或缺口，采集端心跳以原有 300 秒为准。任务状态接口失败时显示上次记录和更新时间。
- 面板在前台时约每 20 秒读一次状态，离开即取消。打开结果读取最近一次已保存作业。草稿、一次查询、回看结果和刷新都不创建计划。黄金看多看空快捷选择仅在用户点击后配置查询，需另选博主、保存计划。

## 复用证据和验证

沿用 instant-ai-finance 提交 3cb2c7fce05a0bbf95780fd9f8a57caa7ca3fd4c 的 product/instant_ai/topic_monitor.py 中 Monitor.open、dispatch、_queue、run_one、_freeze 和 cleanup，topic_douyin.py 的 online、claim 和 opinion，robot_monitor.py 的 project_topics、_activity_series 和 view，client/instant-ai/src/instant-ai 下 RobotOverview.ts 的 timeline、draw 和 TopicPanel.ts 的 read、run。无新增第三方依赖、付费服务或人工维护的状态副本。

验证见 product/tests/test_topic_monitor.py、test_robot_dashboard.py 和 client/instant-ai/tests 下两项监测浏览器回归。回退时同时恢复上一版应用、静态资源和缓存版本。旧应用可直接使用原表及保留的净值历史，新增索引可保留。
