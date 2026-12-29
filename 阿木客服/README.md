# 阿木客服

独立运行的 Windows 客服评论工作台。此目录仅用于代码、说明和模拟测试。与同仓库其他应用无共享数据库、端口、后台任务或发布动作。

## 从这里开始

- 桌面使用者阅读 [使用说明](使用说明.txt)。新电脑优先用原电脑生成的迁移包。
- 手机、云端和桌面上的 Codex 接手前阅读 [本目录约定](AGENTS.md)、[当前状态](STATUS.md)、[任务](TASKS.md) 和 [变更记录](CHANGELOG.md)。
- 工作台由 Windows 原生窗口、WebView2、Python 标准库和 SQLite 组成。源代码不含任何客户资料。点击检查更新时访问当前仓库 main 的阿木客服子目录，确认后仅替换程序文件。

## 开发和本地构建

在本目录执行下列命令。构建目标应是仓库外的新位置，使用 Windows 10/11 x64、.NET Framework 4.7.2 或更新版本和 Microsoft Edge WebView2。构建脚本从 Python 官方站和 NuGet 下载校验过摘要的运行库和界面组件。常规使用无需安装 Python，不依赖云服务器。

~~~powershell
python -B -X utf8 tests/test_desk.py
.\build.ps1 -Target (Join-Path $env:TEMP 'AmuDesk-New')
~~~

用户私有品牌图由本机通过构建参数 -IconPng 传入，源码构建缺省使用木字图标。保持 PNG 在仓库外。应用目录和备份内的品牌文件均属本机资料。

## 评论来源与边界

使用经授权的文字、表格、JSON 或截图。按评论编号、账号和作品去重，缺失编号时用可用字段做近似去重。以用户标识识别重复咨询，昵称不作为稳定身份。文档支持[评论列表](https://developer.open-douyin.com/docs/resource/zh-CN/mini-app/develop/server/basic-abilities/video-id-convert/video-review-data/comment-list)、[楼中楼](https://developer.open-douyin.com/docs/resource/zh-CN/mini-app/develop/server/basic-abilities/video-id-convert/video-review-data/comment-reply-list)与[定向回复](https://developer.open-douyin.com/docs/resource/zh-CN/mini-app/develop/server/basic-abilities/video-id-convert/video-review-data/video-comment-reply)的适配。小程序评论列表文档当前标注暂不开放，真实账号能力以平台核准及实测为准。普通分享链接仅用于回看作品。

本地筛选综合规则与字符片段近邻分类器。手动改分类作为后续相似例句，非生成式大模型。批量生成只写草稿。没有有效授权时只支持复制内容、打开作品和手动核对。Skydive 使用可见界面和快捷键，见 [Windows 操作说明](https://help.openai.com/en/articles/20001745-using-skydive-on-mac-and-windows)。
