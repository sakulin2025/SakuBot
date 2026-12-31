# 系统能力与扩展（0.20.0）

## 所有权与生命周期

基础能力放在 sakubot/system：workspace、memory、skills、utilities、messaging。它们使用统一注册接口，但由系统独立发现和加载，不依赖 settings.plugins 的可选启用列表。基础能力无法停用、删除或单独重载，基础加载失败会暂停运行并显示错误。函数保留原名、工具追踪来源保留内部模块 ID，函数目录 API 显示“系统”来源。

Office 是可选内置插件。QQ 和 Mattermost 随镜像预装到 `data/plugins`，默认关闭。已有部署首次升级时仅补齐缺失程序，保留启用状态和数据，之后删除不会自动重装。第三方标签只列出 data/plugins 中的扩展；第三方可以即时启停、重载、导入、导出、绑定源码并编译应用，以及确认删除。新部署不预先选择可选插件，基础网页聊天能力自动可用。

### 预装与更新

发行镜像使用编译后的市场包。初次导入默认禁用，重建镜像保留已有程序和数据，不恢复主动删除的插件。

人格可见性只管理可选扩展，基础函数总是可用。系统声明的管理页面放“系统”，第三方声明的管理页面放“插件”；分组在后端页面声明时依据代码归属确定，前端按 manifest 分组，不写插件 ID 路由开关判断。

每个组件/插件最多声明一个管理页面；多功能在该页面中用标签组织。第二次声明页面直接报错，注册失败会清理已注册资源。插件卡片有页面时提供“页面”跳转，不显示页面数量。停用、删除后路由随声明解除。

## 文档处理归并

office 内部组合原 PDF、documents、spreadsheets 实现，保持16个函数名。一个可选开关，三个 Skill：office.pdf、office.documents、office.spreadsheets。旧 pdf.pdf、documents.documents、spreadsheets.spreadsheets 读取请求自动映射。

原启用列表中 pdf/documents/spreadsheets 自动合并为 office；人格中的引用同步映射，移除不再需要的基础能力开关引用。已有工作空间文件、配置和业务数据保留，原技能程序不再作为三个独立插件注册。

## 插件包

导出：GET /api/plugins/{id}/export?include_data=false。默认只含程序、清单和静态资源，跳过 .git、node_modules、.venv、__pycache__、.env；勾选“包含配置与数据”时加入 plugin_data/{id} 和该 ID 前缀的 KV。配置数据可能包含 Token、SSH 密钥等敏感信息，用户选择后下载到本机；不上传到第三方。不会打包框架模型供应商、全局人格、全局数据库、运行中的 Task 或依赖目录。

导入：POST /api/plugin-packages/import?include_data=false，原始请求体为 ZIP。支持上述导出格式，或只有一个 plugin.json 与 __init__.py 的目录包（可带单层外目录）。包 ID 必须与清单一致且不与系统能力重名；同名程序存在时拒绝覆盖。默认不导入状态，选择“导入配置与数据”后才恢复包内数据；已有状态被替换前备份到 data 外的 backups。程序先暂存再发布，校验路径、符号链接、重复文件、入口语法和体积。

导入后处于未启用状态，由用户开关启用。导入时自动准备声明的 Python 依赖，程序包不携带 Python 运行环境。启用失败会显示不可用状态及日志，不伪造加载成功。

格式：sakubot-plugin.json（format=sakubot-plugin, version=1, id, state_included）、plugin/ 程序、可选 plugin_data/ 与 state.json。压缩包上限50 MiB，展开上限150 MiB，最多5000项，导出使用相同上限。

删除：先点击删除，再在显式关闭的确认框中确认（DELETE 接口同时要求 confirm=true）；默认只删除程序，勾选“清除配置与数据”才删除插件目录数据及其 KV、Agent 历史/待注入上下文。删除时停止插件，解除工具/页面/订阅/Agent，取消该插件仍在排队的 wake。框架审计记录和插件自建的未知共享 SQL 表保留，不推测它们可以删除。

## 插件开发状态

1. 用 `system_plugins(action=list)` 查已安装的完整 ID 和发行绑定。仅第三方插件可开发。调用 `dev_enable` 开启开发状态，再调用 `dev_bind`，传入 `id` 和 `path`。目录必须是持久挂载的 `/share/...` 或 `/data/workspace/...` 下的绝对路径，直接包含 `plugin.json` 和 `__init__.py`。禁止路径穿越和符号链接。请勿直接编辑运行目录。
2. 绑定不替换程序。用 `dev_status` 检查变化，显式调用 `dev_apply` 才从当前文件构建 SDK 页面、校验依赖并替换运行快照。用 `dev_unbind` 解除目录绑定。写操作排队，当前轮结束后通过 `system_operations` 查看结果。
3. 退出前告知用户后果并取得确认。`dev_exit` 必须显式传 `confirm=true` 和布尔值 `clear_data`。本地插件保留快照，传 false。市场插件移除实例后重新下载绑定发行包，只有用户明确要求清除配置和数据时才传 true。普通市场更新用 `marketplace_update`。
4. 转换前调用 `marketplace_candidates`，多个目标时请用户选择来源与发布者。`convert_marketplace` 传 `id`、`source_id`、`package_id`。普通插件必传 `enter_development`，false 立即迁移到发行版，true 安装发行版后进入未绑定开发状态。已开发插件省略此参数，保留运行快照和源码绑定。市场发布仍走独立的 PR 流程。

## Python 依赖管理

每个插件在包根目录的 `requirements.txt` 中逐行声明所需的 PyPI 包、版本范围、extras 和环境条件。不要依赖其他插件偶然安装的库。只安装兼容当前 Python 和平台的 wheel，拒绝 URL、VCS、路径、pip 参数和源码安装。所有插件共享解释器，仅安装可信来源的插件和依赖。

- 市场安装与编译应用、ZIP 导入合并全部已安装插件的声明，包括禁用的插件。先用镜像和本地 wheel 离线解析，缺包时才访问包索引。框架与已有手动安装包版本受保护。解析失败会拒绝变更。
- `/data/plugin_dependencies/.managed` 存放框架安装的包和用于离线重建的 wheel。不要手动修改。依赖变更先在临时目录完成，启用失败时回退。删除插件会离线重新计算依赖，清理不再需要的直接和间接依赖。禁用不清理。旧版直接安装在 `/data/plugin_dependencies` 的包仍可用，不会被自动删除。
- 镜像构建从预装仓库导出的 `requirements.txt` 收集依赖，用 `extensions/requirements.lock` 约束版本，按目标平台生成 `/app/plugin-wheels`。首次预装可离线完成。启动时按实际安装清单优先离线恢复，旧部署缺少其他依赖时尝试从包索引补齐，不会重装已删除的插件。删除插件不会改变镜像自带的 wheel。
- 正在运行的插件可能仍引用原模块。更换已加载的库，尤其是二进制扩展后，建议重启 SakuBot。
