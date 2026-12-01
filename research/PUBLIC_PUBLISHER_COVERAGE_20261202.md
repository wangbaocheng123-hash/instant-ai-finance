# 五家媒体公开渠道核查与补齐

日期：2026-12-02，北京时间。开发基线`d9216525a148aed13d2b920ac12899e027ca67fa`，开发验收时生产应用`0.37.0`；所有者随后明确发布，`0.38.0/schema18/a00a0ad`已于本日正式上线，实际发布记录见下文。决策见[ADR-0099](../docs/decisions/ADR-0099-public-publisher-headline-coverage.md)。

## 核查结论

| 媒体 | 生产代码已有配置 | 新增公开线路 | 隔离样本入库 |
|---|---|---|---:|
| 彭博 | 全球媒体及黄金矿业Google综合发现，非专业终端 | `bloomberg-markets-public`：官网市场RSS | 18 |
| 路透 | 全球媒体及黄金矿业Google综合发现，非授权专线 | `reuters-public-discovery`：原站域名Bing新闻索引 | 12 |
| 财新 | 中国财经查询中有“财新”关键词，没有专门线路 | `caixin-public-discovery`：原站域名Bing新闻索引 | 12 |
| 法新社 | 未见专门线路或定向关键词 | `afp-public-discovery`：官网英文新闻索引，排除企业分发稿 | 8 |
| 联合早报 | 未见专门线路或定向关键词 | `zaobao-public-discovery`：`.com.sg`及`.com`原站新闻索引 | 12 |

“已有”来自只读生产源码及仓库，不等于已接收特定报道；没有读取受保护的正式新闻数据库、登录文件或主人浏览器会话，也不根据截图评论判断媒体准确率、客观性或订阅价格。

## 实际网络与资料边界

运行证据仅在`/tmp/instant-ai-publisher-coverage-20261202/`，公共响应、短期数据库和日志未进入Git。

- `https://feeds.bloomberg.com/markets/news.rss`正常转到`https://www.bloomberg.com/feeds/markets/news.rss`，200/XML/20条，采用最后这个官网地址。来源标注包含11月30日至12月1日近期内容及两条11月旧稿；不依赖返回排序判定新旧。
- `https://www.bing.com/news/search`的四个指定域名查询均200/XML/12条：`site:reuters.com`、`site:caixin.com`、`site:afp.com/en`、`site:zaobao.com.sg OR site:zaobao.com`。只读取它明确提供的RSS，不请求其`apiclick`地址；本地解出原站URL并校验。
- 试查的财新RSS索引200但跳到404页面，早报`/rss.xml`404，路透旧`/tools/rss`401，法新社官网直接请求403。这些入口不能作为可用新闻源注册；没有改UA或代理绕过挑战，没有抓取会员正文。
- AFP官网同时包含原创新闻与`external-communications/infos`企业分发稿。原始12条中4条属于后者，均在投影前排除；本次没有把“Inside AFP”机构宣传RSS当成财经新闻流。
- 财新Bing元数据曾返回“手机财新网”“财新网图片频道”“wenews.caixin”等栏目身份。真实响应首次验收发现该拆分，随后以已校验原站统一为“财新”，增加回归后再次隔离入库通过。综合索引的发布方解析顺序不被全局替换。

这些是免费公开元数据发现路径，不是无限、无延迟或全量覆盖承诺。实际样本索引各12条，可能延迟或遗漏；原站会员文章仍按其权限阅读，没订阅也不能在即时AI读到会员全文。

## 源码复用和行为

内部复用基线为上述固定提交的`product/instant_ai/collectors.py::parse_feed/parse_bing_news_feed/collect_source`、`database.py::seed_sources`、`service.py::_source_schedule/_select_due_source_rows/_upsert_entry/query_items`、`publishers.py::resolve_publisher_identity`。不复制新的第三方源码、不安装依赖或侧车，`UPSTREAM_LOCK.yaml`六仓版本保持。

- 增加五个来源至40，可信度3/5、标题/日期/链接范围、摘要清空；媒体名与内部采集通道分离。证据增加许可范围、采集角色、索引提供者和时间依据，明确时间由原Feed或搜索索引标注。
- 只对媒体域名内的HTTPS/默认443无凭据URL进行投影，拒绝域名后缀伪装；AFP额外限制主机和新闻路径。200的HTML错误页抛出明确错误；真正空索引、只含排除稿件的结果可以正常为0；只有外站链接的非空结果报错。
- 主循环仍五分钟；彭博成功间隔十分钟；Bing六源每轮最多两条、每源至少十五分钟，包含原两条韩国媒体线路，避免同时轰击一个上游。Google原一轮一源/一小时和所有源429指数退避不变。官方政策来源保持优先，源失败隔离。
- 旧来源的主人停用、ETag、失败次数、下次重试在重复注册后保留。复用原URL去重、分类/标题检索/短期淘汰和通知规则，没有另建用户、记忆写入或新闻服务。
- 路透/彭博利率标题仍使用已有政策候选核验与去重路径，不降普通推送门槛，不把市场加息预期改成正式决议，不更改或发布罗盘。

## 验收

| 项目 | 实际结果 |
|---|---|
| 新增专项 | 13项，包含五源范围、真实域名约束、栏目身份、AFP稿件排除、错误页/空结果、原停用重试状态、六源三轮公平、检索/过期/重复/原政策通知 |
| Python最终完整回归 | 403项，55.785秒，400项通过，3项可选跨仓HTTP集成未启用；没有失败 |
| TypeScript/Vite | 0.38.0构建通过；10个既有发行资源摘要一致，source map未复制 |
| 前端原契约 | 10项通过；本轮没有更改页面交互或启动付费翻译 |
| 真实公开Feed隔离入库 | 原始68条→过滤AFP分发稿4条后64条→丢弃彭博超过7天的2条→62条，发布方正确为五家，摘要0；铜标题检索2条 |
| 重复两轮 | 新增0，原规范URL保持；不声称不同URL/不同语言的所有事件会自动合并 |
| 既有政策链路 | 真实样本在隔离库形成2条待核验政策线索；没有调用真实罗盘接收器或手机Push |
| 正式环境边界 | 只读健康0.37.0/主人登录保护；未发布、未改正式库、未发送测试通知；北京/罗盘/社区未操作 |

第一次完整回归提前于发行资源同步启动，曾读到旧0.37.0的Service Worker版本标记而失败1项；源码构建并同步后重新完整执行，最终结果以上表和`python-final.log`为准。没有把失败运行算作通过。PowerShell在本机不可用，未运行依赖Windows/H盘的记忆脚本，也未把Linux检查当作Windows现场验收。

网络状态、原响应哈希和示例日期在`*-*.json/*.body`，最终隔离入库证据为`real-feed-replay-proof.json`，最终回归`python-final.log`，构建`client-build.log`、前端`frontend-contracts.log`。这些均为Git外证据。

## 正式启用与回滚

所有者已于本日明确“发布”，一次既有固定发布器安全快进b14df89→a00a0ad357e04cd490da95b56bfab95dd9609b26，服务器403项55.908秒（400通过、3项可选跨仓跳过），05:58:18 CST即时AI重启。公网/回环0.38.0、10静态资源/9后端摘要、7匿名私有GET401、30天主人会话、内部诊断公网404及通道复检READY均通过。其余7个相关服务InvocationID保持；未发布罗盘、连接北京、写合成生产消息或发测试推送。

正式40源及五条新源代码定义已核对，启动仍复用原seed注册，不要求主人另建定时任务。受主人认证与运行目录权限保护，本轮未读取正式源启停/最近成功和新闻条目；原停用保持有代码与隔离回归证据，不能称为直接读取正式表已验收。正式来源页的五个名称/成功时间与自然消息继续P3-PUBLISHER-COVERAGE-01，不用隔离62条冒充已在线采集；手机实收属于原有独立待验项。

独立日历诊断显示12月与旧金山源ok，2027年1月官网日程页404使state为partial，待投递和失败交接均0。本次日历采集模块未改，不为通过发布验收修改其状态，也不把这次实际partial写成connected。正式发布证据仅在`/tmp/instant-ai-publisher-release-20261202/`，含baseline、publish.log和release-proof.json。

来源行注册后不会因旧版seed缺少它就被删除；如紧急停用，使用既有主人认证`POST /api/sources/{id}/toggle`，不手工删除资料或误以为仅回退Git就能移除来源。原短期数据到期自然清理。

## 公开原站参考

[彭博市场Feed](https://www.bloomberg.com/feeds/markets/news.rss)、[财新会员帮助](https://corp.caixin.com/m/caixinhelp/)、[法新社文字产品](https://www.afp.com/en/our-offer/text)、[法新社官网分区](https://www.afp.com/en/homepage)、[早报官方电邮介绍](https://www.zaobao.com.sg/newsletter-signup)。这些页面只支持各自服务和公开范围的说明，不证明即时AI拥有付费新闻服务授权。
