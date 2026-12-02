# Hana Community Market

非官方个人维护的 HanaAgent v2 社区扩展索引。每天 UTC 02:17 自动更新，亦可手动运行 Actions。客户端添加：
https://raw.githubusercontent.com/SculptureTime/hana-community-market/main/index.v2.json

自动发现 GitHub 的 hana-app、oh-apps、oh-plugin 主题仓库，以及 repositories.json 中配置的补充仓库；发现后直接进入自动校验，不需要人工逐个批准。repositories.json 可选 blocked_repositories 数组，用于明确排除仓库（同时下架其缓存条目）。

只发布正式 Release 中带 .entry.json 且匹配 ZIP 的条目；核对来源、版本、声明权限结构、大小、SHA-256、ZIP 路径及解压规模，不执行扩展。支持带 v 前缀、平台后缀的 ZIP 文件名以及 URL 编码；多个候选优先依据 GitHub 提供的 SHA-256 匹配。官方 Global 已收录条目不重复发布。已有条目发生权限变化、发布者变化、降级或同版本换包时拒绝更新并保留旧版。官方索引失败时不覆盖现有市场。

discovery.json 记录每个仓库的发布、官方重复、部分成功或拦截状态及具体错误；待处理项目下一次自动重试。自动校验不等于源码安全审计，不保证社区扩展无恶意代码；安装前仍需检查来源及权限，尤其是本地进程、文件和网络访问权限。兼容性由作者声明。

本地测试：python3 -m unittest discover -s tests -v
