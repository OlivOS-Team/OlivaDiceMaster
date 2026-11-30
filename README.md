# OlivaDiceMaster
Become master.

此项目为 `青果核心掷骰机器人` `V3.0` 以上版本 `大师模块` 项目仓库

## 主模块
- [OlivaDiceCore](https://github.com/OlivOS-Team/OlivaDiceCore)

## OOPM 更新源

`.oopm list` 与 `.oopm show` 只查询，不会下载或安装。默认先访问 `https://api.dice.center/OlivaDiceVer/`；网络、TLS 或 HTTP 请求失败时，再读取 [OlivaDiceCore 官方索引](https://raw.githubusercontent.com/OlivOS-Team/OlivaDiceCore/main/OlivOSPlaginManager.json)。自定义 HTTPS 索引不会切换到官方索引。

`.oopm get` 和 `.oopm update` 优先下载镜像包。旧索引内官方镜像的 HTTP 地址会在请求前改为 HTTPS；主下载源不可用时，只尝试索引中插件名、版本和 SVN 一致的 `github` 备用条目。所有下载和重定向都要求 HTTPS。插件包须返回 HTTP 200、通过 ZIP 和清单校验，才会替换目标位置的 OPK。`.oopm update` 不会因索引滞后而降级本地插件。

自动版本探测仅将账号标识发往 `https://api.oliva.icu/checkout/`，不跟随重定向。若有账号关闭自动更新，则不进行探测。连接沿用 Requests 的系统代理、`NO_PROXY` 及证书设置；使用自建 CA 时，请让管理员将受信的 CA 集合配置到 `REQUESTS_CA_BUNDLE`，不要关闭验证。两个源都失败时，按提示区分网络、TLS、HTTP 状态或响应格式错误。
