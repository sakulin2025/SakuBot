# SakuBot 插件市场

市场仓库维护可审核的源码快照，默认仓库为 `sakulin2025/sakubot-marketplace`。初始化使用 [市场模板](../marketplace-template/README.md)，上架见[提交指南](../marketplace-template/CONTRIBUTING.md)。

## 身份与来源

市场条目由 `source_id + package_id` 标识。清单的 `name` 和索引的 `id` 是短 ID，市场包 ID 为 `短ID@小写发布者`。市场可同时收录 `weather@alice` 和 `weather@bob`，本地只能安装其中一个。停用仍占用短 ID。作者显示名没有授权含义。

新安装和预装使用短 ID。已有安装保留原运行时 ID，市场列表通过 `runtime_id` 返回匹配的本地实例。只有市场源与包 ID 均匹配才可更新。本地转换仅绑定同短 ID 的发行包，保留目录、状态、会话源、事件绑定和脚本。开发中的插件保留快照与源码绑定，普通插件安装所选发行版。已有其他同名安装时拒绝转换。

市场只展示安装、更新、兼容及短 ID 冲突状态。启停、配置与故障状态在插件管理页查看。市场源本身是信任边界，添加第三方市场前应确认维护者和发布流程。插件代码与 SakuBot 运行在同一个进程中。

## 发布与分发

PR 只提交 `plugins/<publisher>/<id>/` 下的源码。校验工作流使用基准分支脚本核对提交者、变更范围、版本、清单、入口、语法、依赖和页面。合并后，发布工作流从本地源码提取元信息，按源码指纹复用未变条目。先发布带版本号的独立 ZIP，再更新 main 的 `index.json`。已存在的同版本同修订 ZIP 必须逐字节相同。手动运行同一工作流可重建所有包。开发者原仓库可选，安装和检查更新均不依赖该仓库。

索引使用 `schema_version: 2`，包含 `registry` 和 `plugins`。每条记录至少包含 `id`、`publisher`、`package_id`、`version`、`revision`、`web.build`、`artifact.url`（HTTPS）和 `artifact.sha256`。展示名来自 label，兼容范围来自 requires.sakubot。支持自定义图片图标（根目录 `icon.{svg,png,webp,jpeg,jpg}` 或 `plugin.json` 的 `icon_file`，≤ 64 KiB，`.svg` 经静态白名单审查），构建时将内嵌 `icon_data` 供未安装前展示，原图标文件随发行包安装；同时保留 `icon` 预设名兼容旧版客户端。索引不再携带认证标签、Stars 或 Git 引用。旧版索引缓存与 v2 分开保存。

## 页面与构建修订

标准 sdk 页面由市场使用锁定的框架 SDK 编译，prebuilt 页面直接使用作者提交的 web/dist，none 不携带页面。允许在 web/public 或预构建 dist 内携带已声明用途和来源的 WASM。详见[市场构建指南](../marketplace-template/README.md)。PR 试编译和正式编译都使用断网容器，发布权限只授予单独的发布任务。

客户端按插件版本、构建修订号依次比较。作者更新版本后从 r1 开始。仅 SDK 变化时，同版本可以发布 r2 等修订。市场发行包中的 sakubot-release.json 必须匹配索引的 package_id、version、revision 和 web 信息。相同版本与修订的摘要变化会被拒绝。旧版无修订记录按 r0 比较，保留本地程序直至管理员更新。市场包只接受 web/dist 页面，不在本机编译。本地开发目录继续使用本机 SDK。

## 安装和更新

控制台接口均使用管理员 Bearer 令牌。

| 接口 | 行为 |
|---|---|
| GET /api/plugin-marketplace | 聚合市场索引和本地安装信息 |
| POST /api/plugin-marketplace/refresh | 强制刷新，可指定 source_id |
| PUT /api/plugin-marketplace/settings | 保存多源、索引镜像、安装包镜像和可选 GitHub Token |
| POST /api/plugin-marketplace/install | 提交 source_id、package_id、可选 enable 和 use_mirror，返回操作 ID |
| POST /api/plugins/{id}/development/marketplace_update | 校验发行版本与摘要后更新 |

常规索引缓存 15 分钟，失败退避 2 分钟，支持 ETag 和 SQLite 缓存。过期缓存可浏览，安装和更新要求有效索引。GitHub Token 仅用于 GitHub API 和 Raw 索引，不发往安装包、第三方镜像。安装包镜像沿用设置键 `git_mirror`，只重写 GitHub 下载地址，仍验证原始摘要。

插件更新状态由服务端统一计算并持久化，插件管理页与市场页共用同一份结果。后台每 15 分钟按各自缓存 TTL 检查系统发行版与插件市场；打开概览页触发系统与插件检查，进入或刷新市场页也会唤醒统一检查。`POST /api/update-check/run`（控制台“检查更新”）强制刷新两者，`GET /api/update-check` 保持系统更新字段兼容。系统与插件检查独立缓存、独立记录错误，单个来源失败不会阻止其他结果；源临时失败时保留上次成功的更新提示。更新按钮只执行现有的 `marketplace_update` 流程，不自动安装。

发布镜像包含八个市场插件和离线依赖。首次离线导入后默认禁用，后续随绑定市场更新。旧预装插件在启动时迁移来源，不替换程序，不恢复被主动删除的插件。旧非市场安装保留运行快照，原开发状态需重新绑定目录。

开发与身份转换见[系统管理](system-control.md#插件开发状态)。

## 镜像构建

```sh
docker build --target development -t sakubot:local .
docker build --target release -t sakubot:release .
docker build --target release --build-context market-dist=../sakubot-marketplace/dist -t sakubot:release .
```

开发目标不拉取市场，不生成预装插件页面和离线依赖。发布目标读取固定提交的市场索引，下载八个已编译的发行包，校验摘要和发行信息后直接解包，另行准备 Python 离线依赖。指定 market-dist 上下文时只读取本地索引和 ZIP，不回退远程仓库。GitHub Actions 固定两个架构共用的 MARKET_REF。正式发布前先将独立市场仓库迁至 v2 并完成市场发布。

本机开发可将市场的 dist 目录只读挂载至 `/opt/sakubot-marketplace`。挂载只覆盖默认仓库 main 分支的默认索引，其他来源按配置访问。重新构建本地市场后刷新即可。移除挂载恢复远程索引。

本地构建 release 时，可额外传入 `--build-context wheel-cache=/path/to/wheels`，指向可信的目标架构 wheel 文件目录。解析器先按插件依赖和 `extensions/requirements.lock` 离线解析，缺少匹配的包时再联网获取。开发镜像跳过该步骤。

## 市场维护插件与发布助手

每个市场都可以用保留发布者 `root` 维护自己的插件。市场卡片和详情显示“市场维护”，仅表示该市场的维护关系。添加第三方源前应确认来源可信。相同短 ID 共用安装位置，应选用稳定且不同的市场缩写，例如 `sbp_devtool@root` 和 `demo_devtool@root` 可同时安装。用户自行决定安装、启用、更新与卸载。

在 SakuBot 市场安装 `sbp_devtool@root`，在插件设置填写 GitHub 发布令牌并启用。令牌需要能读取市场、推送投稿分支、创建与查询 PR、查看检查结果。没有市场写权限的账号还需能创建和写入个人 Fork。令牌保存在插件数据目录，请保护数据目录和备份。

主 Agent 使用技能目录中该插件的 `publish` 技能检查账号，并从容器可见的独立 Git 仓库生成预览。确认账号、目录、版本、提交和文件清单后再提交。预览有效期 15 分钟。市场管理员为本市场投稿时指定 `market_owned=true`。再次投稿会复用该账号和插件尚未关闭的投稿分支。预检只做静态检查，页面编译和最终校验由市场 CI 完成，合并仍需人工处理。
