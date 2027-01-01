# 阿木客服

独立运行的 Windows 客服评论工作台。此目录仅用于代码、说明和模拟测试。与同仓库其他应用无共享数据库、端口、后台任务或发布动作。

## 从这里开始

- 桌面使用者阅读 [使用说明](使用说明.txt)。新电脑优先用原电脑生成的迁移包。
- 手机、云端和桌面上的 Codex 接手前阅读 [本目录约定](AGENTS.md)、[当前状态](STATUS.md)、[任务](TASKS.md) 和 [变更记录](CHANGELOG.md)。
- 工作台由 Windows 原生窗口、WebView2、Python 标准库和 SQLite 组成。源代码不含任何客户资料。

## 三个板块与版本检查

0.7.0 起，左侧「评论管理」可展开或收起。切换到「木工知识库」或「视频发布」时保留所选平台和作品。切换平台时仍停留在原板块。知识库按范围显示作品知识和通用知识。视频发布只保留入口与范围显示。

每天首次打开时，工作台在后台查询本仓库 main 的阿木客服版本。同日再次打开时复用成功结果。只有发现新版才显示左下角提示。断网不影响本地操作，仍可在「数据与版本」手动检查。用户确认后复核提交、备份并替换白名单程序文件，重启生效。详见[导航与每日版本检查](docs/ADR-0006.md)。

## 开发和本地构建

在本目录执行下列命令。构建目标应是仓库外的新位置，使用 Windows 10/11 x64、.NET Framework 4.7.2 或更新版本和 Microsoft Edge WebView2。构建脚本从 Python 官方站和 NuGet 下载校验过摘要的运行库和界面组件。常规使用无需安装 Python，不依赖云服务器。

~~~powershell
python -B -X utf8 tests/test_desk.py
.\build.ps1 -Target (Join-Path $env:TEMP 'AmuDesk-New')
~~~

用户私有品牌图由本机通过构建参数 -IconPng 传入，源码构建缺省使用木字图标。保持 PNG 在仓库外。应用目录和备份内的品牌文件均属本机资料。

## 评论来源与边界

使用经授权的文字、表格、JSON 或截图。按评论编号、账号和作品去重，缺失编号时用可用字段做近似去重。以用户标识识别重复咨询，昵称不作为稳定身份。文档支持[评论列表](https://developer.open-douyin.com/docs/resource/zh-CN/mini-app/develop/server/basic-abilities/video-id-convert/video-review-data/comment-list)、[楼中楼](https://developer.open-douyin.com/docs/resource/zh-CN/mini-app/develop/server/basic-abilities/video-id-convert/video-review-data/comment-reply-list)与[定向回复](https://developer.open-douyin.com/docs/resource/zh-CN/mini-app/develop/server/basic-abilities/video-id-convert/video-review-data/video-comment-reply)的适配。小程序评论列表文档当前标注暂不开放，真实账号能力以平台核准及实测为准。普通分享链接需要先在浏览器里打开，获取完整作品网址。

本地筛选综合规则与字符片段近邻分类器。手动改分类作为后续相似例句，非生成式大模型。批量生成只写草稿。没有有效授权时只支持复制内容、打开作品和手动核对。Skydive 使用可见界面和快捷键，见 [Windows 操作说明](https://help.openai.com/en/articles/20001745-using-skydive-on-mac-and-windows)。

## 木工知识库

0.7.1 起，在「木工知识库」点「打开文件夹」可查看 `资料/知识库`。文件按木工知识分类保存，作品按平台细分，回复按咨询类别细分。用户可以扩展子目录。备份与迁移保留所有普通文件和空目录。知识条目仍由用户在工作台内核实录入。详见[知识资料与迁移](docs/ADR-0007.md)。

点「木工知识库」维护知识，也可以在评论详情中点「加入知识库」。填写常见问法和标准回复，选定适用作品，预览后确认启用。对答案不确定时存为待确认。评论列表的「知识与审核」可筛选用材提问、未匹配的问题、冲突、已生成、待审核和需复核的草稿。按作品检索后，点「批量生成草稿」核对数量和样例，再逐条检查。知识使用本地规则匹配并复用已确认的标准回复，不依赖外部模型。见[知识与审核设计](docs/ADR-0003.md)。

~~~powershell
python -B -X utf8 tests/test_knowledge.py
~~~

## 浏览器工作流

视频号可点「获取最新作品评论」或「选择其他作品」。Chrome 或 Edge 助手优先识别视频号助手首页的「最近视频」，也支持作品管理中的已发表列表。未找到明确入口时会提示点击所选视频的评论气泡。助手核实单篇作品编号后才读取评论。暂仅通过离线测试，真实后台布局待验证。见[视频号作品与评论核对](docs/ADR-0010.md)。

小红书可直接点「获取最新笔记评论」，用 Chrome 或 Edge 打开当前登录账号的创作后台，从已发布笔记中按发布时间识别最新一条。也可点「选择其他笔记」手选，不用先填网址。若浏览器拦截了新窗口，按提示点对应笔记的封面即可继续。首次使用需授权创作后台，识别范围及限制见[从创作后台选择笔记](docs/ADR-0009.md)。

在单个平台点「浏览器获取」或进入「全部平台」点「多平台获取」。选中已打开的作品或输入完整链接，确认后按站点排队。选择已有作品时可带入已核对的作品网址。内置浏览器支持抖音、小红书。Chrome 和 Edge 的 0.8.4 助手还支持按需授权视频号、哔哩哔哩。请先在「连接或更新助手」生成助手，再到扩展管理页重新加载。登录及验证由用户处理。视频号的手动链接入口接受带明确数字编号的网页作品详情。四个平台的适配范围、离线测试和新增平台的步骤见[多平台评论获取](docs/ADR-0008.md)。

任务启动后可以关闭获取面板，主工作台保留进度入口。程序退出即停止，已读数据会保留。页面显示数与实际数、缺失和近似去重都需要核对。图片使用文本占位。外部浏览器连接和截止条件见 [设计决定](docs/ADR-0002.md)。更新扩展代码后需在浏览器扩展管理页重新加载。功能验证边界见 [当前状态](STATUS.md)。

~~~powershell
python -B -X utf8 tests/test_browser.py
node --check app/scan.js
node --check app/worker.js
node --check app/launch.js
~~~

可选的模拟网页测试需要 Node.js 和 jsdom，仅开发时使用。在仓库外安装 jsdom 26.1.0，将 NODE_PATH 指向该测试环境的 node_modules 后运行 `node tests/test_scan.cjs`、`node tests/test_bili.cjs`、`node tests/test_wxv.cjs`、`node tests/test_sites.cjs`。此测试使用构造的网页结构，不连接真实平台。

## 抖音最新作品

在「记录与设置」选 Chrome 或 Edge，填本人主页显示的抖音号。已安装旧助手时在扩展管理页重新加载一次。「获取最新评论」随时可用。自动获取仅在距上次开始获取抖音评论满 24 小时后的首次打开时执行。首次无记录只建立计时。手动获取、未读全、失败或停止均会重新计时。核实范围和网页排序假设见 [浏览器任务设计](docs/ADR-0002.md)。

下列测试均使用构造的数据。后两项需要上述 jsdom 测试环境和 Node.js（已用 24 系列验证）。最后一项通过随机本机端口运行真实的桌面连接和助手代码，模拟浏览器标签页、时间延迟与网页，使用临时数据库。

~~~powershell
python -B -X utf8 tests/test_latest.py
node tests/test_latest.cjs
python -B -X utf8 tests/latest_transport.py
~~~

## 平台与作品

在顶部选择平台和作品。抖音优先使用该账号已识别的最新作品。要合看所有来源，进入「全部平台」筛选，再点「进入对应平台处理」查看原评论。各平台均保留文件导入入口。默认按当前范围统计，回执与人工确认分开显示，只有作者同楼留言时先核对。详见[平台、作品与回复依据](docs/ADR-0005.md)。

## 咨询与逐条回复

「待处理咨询」和「新增咨询」支持七种互斥问题分类。可按木材、技术、购买、定制、产品、售后和其他咨询筛选，并在单条详情中调整或恢复自动识别。分类用于整理队列，知识答案仍需匹配原作品及实际问题。切换平台和作品时重置类别，进入多作品视图可查看各条来源。

点「待处理咨询」查看选定平台与作品各批次中仍需处理的咨询。点「新增咨询」仅看最近一次读取的新问题。审核通过后用「开始回复」锁定并复制。回原作品核对并处理，确认结果后登记。疑似已回复、无法确认身份或回执不明时先核对。旧助手仍由工作台去重，重新加载 0.5.0 助手后可跳过旧正文。详见[增量和回复设计](docs/ADR-0004.md)。

下列界面测试使用临时目录、模拟剪贴板和本机 Python，依赖上述 jsdom 测试环境，不连接平台。

~~~powershell
python -B -X utf8 -m unittest discover -s tests -p "test_*.py"
node tests/test_flow.cjs
~~~
