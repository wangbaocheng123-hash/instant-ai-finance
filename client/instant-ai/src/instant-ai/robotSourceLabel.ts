const labels: Record<string, string> = {
  hn: '黑客新闻科技社区',
  'hn-top': '黑客新闻科技热榜',
  'hn-search': '黑客新闻机器人讨论',
  'stack-robotics': '机器人专业问答社区',
  'bluesky-top': '蓝天社交热榜',
  'v2ex-hot': '开发者社区热门话题',
  'github-trending': '开源代码热门项目',
  'gtrends-us': '谷歌热搜 · 美国',
  'gtrends-jp': '谷歌热搜 · 日本',
  'gtrends-kr': '谷歌热搜 · 韩国',
  'gtrends-de': '谷歌热搜 · 德国',
  'gtrends-tw': '谷歌热搜 · 台湾地区',
  'ieee-spectrum': '国际电气电子工程师学会科技媒体',
  'cnbc-top-news': '美国消费者新闻与商业频道头条',
  'cnbc-finance': '美国消费者新闻与商业频道财经',
  'open-robotics': '开放机器人社区',
  'automationspraxis-de': '德国自动化产业新闻',
  'ifr-press': '国际机器人联合会公开新闻稿',
  'arxiv-robotics': '机器人学公开预印本',
  'ros2-releases': '机器人操作系统 2 官方版本',
  'moveit-releases': '机器人运动规划工具官方版本',
  'crossref-robotics': '机器人论文登记库检索',
  'gdelt-robotics': '全球媒体事件数据库',
  'wikimedia-robotics': '英文维基百科机器人学阅读量',
};

export function robotSourceLabel(key: string | undefined, name: string): string {
  return (key && labels[key]) || name;
}
