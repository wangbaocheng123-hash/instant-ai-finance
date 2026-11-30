# 紫金回购公告到罗盘台账的通道核验

2026-12-01。即时AI开发基线551d0cd，正式版0.36.0/ec3905d；罗盘开发基线1d556219f0fda129a1cc26e2b99c4689102d4f29。新增0.37.0/schema18候选尚未正式发布。规则见ADR-0098。

## 实际缺口

只读插件确认罗盘“紫金数据”、紫流公开披露目录存在；插件没有回购台账写工具。随后读取源码：`mcp/zijin-buyback-service.mjs::getZijinBuybacks`仅返回静态快照，`local-bridge.mjs`只有GET，`deploy/cloud-dev/publish.sh`只复制Git外已核验文件。没有把即时AI新闻当成已建立的数据更新链路。

独立读取公司[A股栏目](https://www.zjky.cn/investor/Agu.jsp?nowPage=1)、[H股栏目](https://www.zjky.cn/investor/Hgu.jsp?nowPage=1)，均HTTP200；匹配3/10条相关披露。现场回购读取接口显示台账截至11月27日；[11月30日翌日披露](https://www.zjky.cn/upload/file/2026/11/30/3f8bb8e91a8945b3be11f0c9eb9bc3d0.pdf)的A股回购表已有新增，证明H股公告栏目也必须检查。官网只列披露日，不声称已经核实全球首发或精确发布时间。

## 复用及实现依据

- 即时AI551d0cd：`official_monitor::_fetch_official_channel`的HTTPS/白名单/公网检查；`collectors::store_raw`、来源状态/重试、`service::_upsert_entry(canonical_identity,analysis_override)`和原通知outbox、Web Push发送锁、`retention`清理。新增独立循环和短期交接表，不重建采集器或通知服务。
- 罗盘1d55621：`zijin-buyback-service::buildZijinBuybackView`的整数分、价格、日期及最终合计；`zijin-ownership-sources::parseOwnershipPdf`使用既有unpdf/pdfjs；`public-event-evidence::readPublicEventSource`及`chatgpt-event-transport::isPublicCallbackAddress`的固定公网地址和无重定向方式；原单主人loopback守卫与短期能力模式。新解析根据公开PDF字段独立实现，原有依赖与许可证不变。
- 新`zijin_buybacks.py`只传真实公告标识、标题、披露日和栏目。罗盘重新核对栏目与PDF，自行决定是否有可落账事实；初始静态快照保留，后续事实进入既有dataDir的独立公开JSON台账。既有备份脚本`cp -a DATA_DIR/.`覆盖该文件，没有把投资状态当公共台账。
- 确认后生成有稳定事实键的中文消息并复用原通知。公众号新闻标题、累计金额和实际买入日分别处理；无法解析/对账须提醒待核验，不能写入估算值。API回执、已核验台账和手机到达是三个不同结论。

## 验收记录

- 完整389项Python回归64.932秒全部通过，无跳过，含原日历/利率两条Python→Node跨仓链路和新增回购HTTP链路。随后补充修订公告清除旧回执、来源标签及相关防护，受影响11项补核通过。新回购链路用独立Node服务、真实本机HTTP、严格字段/来源守卫和合成公开数据，验证台账、确认、重启、重试及一次通知；未创建投资状态。
- 罗盘`./deploy/cloud-dev/check.sh`完整通过（含npm check/check:http和预览生成）；新增回购单测、共享正式桥HTTP的本机/代理拒绝与能力保护补核通过。精确金额、H/A重复、批准日不等于首次披露日、零实际买入、累计对账、不可变矛盾、过期令牌、重启和坏档案不拖累旧日历能力均覆盖。
- 实际公司方案、首次回购和11月30日翌日披露共3份PDF，通过既有unpdf离线提取与新核验器；三份均关联11月19日计划。只在隔离副本合并一个新买入日，再次合并新增提醒0。原PDF、页面、提取文字/坐标、精确数据及SHA证据全部在Git外，正式台账未写。
- 即时AI手机390/桌面1280px：来源健康、官网日期不冒充时刻、已更新/待核验分开、Chrome来源入口、无横向溢出与中文零模型请求通过。原重点汉化/单队列/Chrome回归及10前端契约通过。TypeScript/Vite0.37.0构建及10个既有发行资源同步；source map和测试产物没有进入Git。
- 罗盘手机390/桌面1440px：新计划零成交、精确逐日金额、待核验保留、可见一分钟自动更新、隐藏停止、日期选择和页面布局通过。预览是合成API，不能冒充正式数据、手机跳转或推送送达。

Git外证据目录：`/tmp/instant-ai-zijin-buyback-20261201`，含完整/专项日志、真实公开来源摘要、PDF校验、两端截图及构建证据。真实付费调用0、测试手机发送0；仅先前0.36.0发布已完成，新回购候选未执行任何正式发布器。

## 上线验收条件

本次新增涉及两个独立应用。明确授权两端发布后，先罗盘后即时AI；核对各自正式版本、公开资源、私有保护和原服务边界，再让自然公告轮次交接。应看到新增回购落入“紫金数据 → 回购计划”，即时AI黄金及重点出现同一事实，原Web Push设备收到一条有效提醒；若公告格式变化，看到待核验而不是伪造数字。手机实际送达另实测，不依赖锁屏容纳全文。不改持仓、基金计划或误差仪。

罗盘已检查并推送的代码检查点：`63960c49936b86b26b90afd861466b4d0674cf8f`（1d55621→63960c4），仅源码到origin/main，未调用罗盘正式发布器。即时AI候选的对应检查点以本报告所在提交为准；正式仍0.36.0/ec3905d，其他服务进程保持。
