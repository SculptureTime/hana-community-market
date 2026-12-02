# Hana Community Market

非官方个人维护的 HanaAgent v2 社区扩展索引。每天 UTC 02:17 自动更新，亦可手动运行 Actions。客户端添加：
https://raw.githubusercontent.com/SculptureTime/hana-community-market/main/index.v2.json

自动发现 GitHub 的 hana-app、oh-apps、oh-plugin 主题仓库，以及 repositories.json 中配置的补充仓库；发现后直接进入自动校验，不需要人工逐个批准。repositories.json 可选 blocked_repositories 数组，用于明确排除仓库（同时下架其缓存条目）。

只发布正式 Release 中带 .entry.json 且匹配 ZIP 的条目；核对来源、版本、声明权限结构、大小、SHA-256、ZIP 路径及解压规模，不执行扩展。支持带 v 前缀、平台后缀的 ZIP 文件名以及 URL 编码；多个候选优先依据 GitHub 提供的 SHA-256 匹配。官方 Global 已收录条目不重复发布。已有条目发生权限变化、发布者变化、降级或同版本换包时拒绝更新并保留旧版。官方索引失败时不覆盖现有市场。

discovery.json 记录每个仓库的发布、官方重复、部分成功或拦截状态及具体错误；待处理项目下一次自动重试。自动校验不等于源码安全审计，不保证社区扩展无恶意代码；安装前仍需检查来源及权限，尤其是本地进程、文件和网络访问权限。兼容性由作者声明。

本地测试：python3 -m unittest discover -s tests -v

### 非标准发布包兼容

扩大搜索到 hana-plugin、openhanako-plugin、hanaagent-plugin 主题以及 HanaAgent/openhanako 插件和应用名称、描述。无 .entry.json 时，单一正式 Release ZIP 必须含根目录 manifestVersion 2 的 manifest.json、已编译的 JS 入口、有效版本和完整 app/ 权限声明；依据 ZIP 实际 SHA-256 生成索引（发布者使用 GitHub 仓库 owner）。同 SHA-256 的重复附件选择标准文件名。旧版 v1、不同平台的多个包、只有源码的项目仍不直接上架，discovery.json 记录原因及可用下载链接或源码结构。不会下载执行或构建第三方源码，不宣称旧版兼容。自动校验不替代客户端真实安装测试。

同一 Release 同时包含 App ZIP 和配套 Skill ZIP 时，逐包检查大小、SHA-256、路径与结构；仅在确认只有一个合格 App 且其他包具有明确 Skill 结构时上架 App，不自动发布 Skill。多个不同的 App 包或无法识别的附加包仍阻断。ZIP 安全检查会记录首个问题路径，不放宽路径约束。
