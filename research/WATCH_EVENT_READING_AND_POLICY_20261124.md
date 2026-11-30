# 重点事件中文阅读与利率政策提醒修复

日期：2026-11-24。开发基线669cc54，已上线功能基线536a674/0.35.2。当时为0.36.0/schema17候选；现已于2026-12-01正式发布，最新结果见文末。

## 原问题与源码证据

- WatchEventsPanel.ts直接渲染event.title/signal.title，未标记标题观察目标；只有新闻标题经过VisibleTitleTranslation。三个板块的外链都使用普通HTTPS和_blank，未复用iPhone Chrome交接。
- fed_calendar.py会构造“美联储中文人物前缀：英文议题”，原“含中文就跳过”让一些英文主题残留。仅中文和公司/模型专有名词缩写仍须避免无效付费请求。
- service._upsert_entry原先先_queue_notifications，再lock_policy_entry。政策锁定后90分没有用于当前通知；CNBC默认trust_level=3也不满足一般通知等级4门槛。这是代码与隔离数据库复现，不是假定已读取某条正式手机通知轨迹。

## 实现

- VisibleTitleTranslation改用明确的news:/watch:类型引用；WatchEventsPanel为利率线索、官方日程、罗盘事件及候选新闻提供标题目标，仍由同一单请求协调器管理。原位更新、精确原题匹配、0.35.2加载覆盖修复及原文保留继续工作。
- watch_translation.py按kind/key读取原始标题、校验预期原题，仅发送该标题；GET只读缓存。schema17在原短期库增加72小时watch_title_translations，与新闻缓存双向复用、共同日用量和全局锁；原清理过程删除过期缓存。不把日程写入新闻库，不改原事件/政策标题、备注、日期或监测状态。
- BrowserReading.ts只构造用户点击的公开链接，iOS使用googlechromes/googlechrome交给Chrome。主入口通过Google网页翻译请求中文，另有Chrome原文与普通浏览器备用。凭据、私网、令牌查询不传Google；保留公开code参数。普通新闻的Chrome交接仍保持，未抓正文或改浏览器设置。
- 利率政策补齐QE/QT、缩表/扩表、联邦基金和基点表达；日历预告保持独立，非利率裁员/cost cut排除。六个既有优先来源显示健康、暂停、延迟和错误，不以无信号冒充监测正常。
- 通知使用最终评分，已核验域名、时效有效、至少90分政策候选可从等级3发现源进入提醒，原渠道等级与主人限制保持。通知明确待核验，包含中文央行/线索类型；按政策key/hash/channel去重，原Web Push发送锁与队列保持。没有真实推送或改罗盘代码。

## 公开渠道只读核实

独立请求美联储货币政策、讲话、证词三个原有RSS，均HTTP200/15条；没有读取正式新闻库、凭据或推送。取到的Feed首项原时区标注分别为11月18日19:00 GMT（北京时间11月19日03:00）、11月20日17:15 GMT（北京时间11月21日01:15）与7月14日12:30 GMT（北京时间当日20:30）；证词旧内容不因当前可达而被当作新发布或补推。以上只是Feed元数据，不冒充原始首次发布时间。

本任务只读回环日历诊断为connected，4个已确认/1个待定时间、三日程来源ok、待投递/失败0；这不证明政策消息覆盖全部来源或手机已收到。证据在Git外public-sources.json；正式数据未修改。

## 验收与实际限制

新增后端检查覆盖三种事件类型、已知ID/预期标题、原题和备注不改、GET与中文零模型请求、缓存跨新闻/事件复用、共享预算、失败计数、TTL清理、升级幂等及主人/可见协议。新增政策检查覆盖表述范围、最终优先级、已有手机通道/重复转载去重及来源正常/失效/暂停/延迟，手机发送使用合成sender。

浏览器390/1280px覆盖隐藏事件不请求、三类标题及中英混排、一个在途请求、开关/旧快照、Chrome中文/原文/备用链接、安全查询与原来源保持。既有英韩新闻加载回归、官方日历及政策界面同时检查。所有模型/推送均为合成，真实付费0，手机实际唤起Chrome、Google网页翻译及自然推送到达仍须现场验收。

初次完整回归发现schema17还需更新一处旧schema16断言，Chrome helper改写后旧发行检查还要求完整scheme文字；已对齐版本检查并保留明确的googlechromes://构造。中英混排进一步限定明确经济/会议主题，避免中文公司名加Microsoft/OpenAI时发起无意义请求。最终检查结果在本轮结束时追加。

## 边界

本轮没有发布器、服务重启、密钥读写、真实付费调用、正式数据库写入或真实手机测试通知；既有罗盘接收/报告任务保持，不新增回填服务。构建中间产物、截图、合成数据库、原始响应和日志均在Git外/tmp/instant-ai-watch-reading-20261124；仓库仅同步既有受跟踪静态发行资源。

## 最终检查

- 完整379项Python在84.200秒完成，2项可选跨仓因未设置COMPASS_SOURCE_ROOT跳过，其余通过。之后将Python中英文边界与JS ASCII边界对齐，受影响32项在6.222秒补核通过；含专有名不请求、英文经济主题、源标题不变、共享用量/TTL/升级和政策通知去重。不是实际模型权限测试。
- 既有10项前端契约、TypeScript/Vite0.36.0构建及10个正式静态资源逐字节一致；source map/ESM测试输出均留Git外。390/1280px重点浏览器及既有英韩新闻/加载覆盖回归通过；日历42项和政策28项界面回归通过（包含URL安全、股票code参数和原始来源）。
- 手机推送使用合成sender，检查in_app/Web Push各一次、相同转载无重复、中文央行/类型与待核验前缀；源等级3未全局上调，只有达到90分、受检域名和有效期政策候选进入这一入口，普通新闻门槛保持。
- 公开源实抓与生产只读健康是独立检查；生产仍0.35.2/536a674、30天主人登录保留、服务启动时间07:07:03不变。没有主动模型调用、真实测试推送、生产资料写入或发布。

复用源码依据为当前公共仓库669cc54d86023ece8f4a092710ed6a260e9e13db中的headline_translation.translate_headline、translation.TRANSLATION_LOCK/translate_items、VisibleTitleTranslation、service._queue_notifications/dispatch_web_push_notifications，以及ADR-0015已有Chrome URI交接。标准库SQLite/urllib和Google官方URI/网页翻译说明直接复用接口语义，没有复制第三方实现或增加包；六仓UPSTREAM_LOCK不变。


## 2026-12-01正式发布

按所有者“发布”执行预检、一次固定instant-ai-publish及复检，生产main从536a674安全快进ec3905dd6e5aba18aa959ed4ad8da3b6bd886c64。0.36功能源码与7d2f951一致，后续main中的北京1.3.2/1.3.3变更未由本次发布器部署到北京。服务器379项55.425秒通过（2项可选跨仓跳过）；07:19:02即时AI重启。

公网及回环均200/0.36.0/auth_required=true；10静态资源和9后端文件逐字节相等、SW0.36.0/no-cache、5私有GET和新闻/重点两个匿名翻译POST401、主人30天会话保持。系统只读进程元数据证实除即时AI外Caddy、罗盘三服务及北京网关InvocationID均不变；原环境文件路径保持，未读值。自然日历23:19:33UTC为connected，三来源ok、4已确认/1日期待定、待交付/失败0。未读取正式SQLite验证schema，schema17由发布版本代码和成功启动确认，不能冒充数据库实查。

证据仅在Git外/tmp/instant-ai-watch-reading-release-20261201：baseline.json、publish.log、verify.py、verification.log和release-proof.json。发布成功不替代手机实测；本轮主动付费调用/测试推送0，实际译文、iPhone唤起Chrome、Google网页翻译和政策手机送达继续待验。
