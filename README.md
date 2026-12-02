# Hana Community Market

非官方个人维护的 HanaAgent v2 社区扩展索引。每天 UTC 02:17 自动更新，亦可手动运行 Actions。客户端添加：
https://raw.githubusercontent.com/SculptureTime/hana-community-market/main/index.v2.json

仅发布 repositories.json 白名单内的正式 Release、包含 .entry.json 及匹配 ZIP 的扩展；校验 SHA-256 和大小，过滤 Global 已收录条目。新发现的项目进入 discovery.json 待人工批准，不自动上架。校验不等于安全审计；安装前检查权限、来源。已有条目发生权限变化、降级或同版本换包时保留旧版。官方索引失败时不覆盖现有市场。兼容性由作者声明。仅下载元数据和 ZIP 校验，不执行扩展代码。

本地测试：python3 -m unittest discover -s tests -v
