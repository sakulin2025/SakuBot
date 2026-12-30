# 系统能力与扩展（0.20.0）

## 所有权与生命周期

基础能力放在 sakubot/system：workspace、memory、skills、utilities、messaging。它们使用统一注册接口，但由系统独立发现和加载，不依赖 settings.plugins 的可选启用列表。基础能力无法停用、删除或单独重载，基础加载失败会暂停运行并显示错误。函数保留原名、工具追踪来源保留内部模块 ID，函数目录 API 显示“系统”来源。

Office 是可选内置插件。QQ 和 Mattermost 随镜像预装到 `data/plugins`，默认关闭。已有部署首次升级时仅补齐缺失程序，保留启用状态和数据，之后删除不会自动重装。第三方标签只列出 data/plugins 中的扩展；第三方可以即时启停、重载、导入、导出、从 Git 安装并手动检查/更新，以及确认删除。新部署不预先选择可选插件，基础网页聊天能力自动可用。

### 预装仓库与更新

[预装插件清单](../extensions/README.md#预装仓库)各自使用 `sakulin2025/sbp-<插件 ID>` 仓库。Docker BuildKit 构建时解析每个 main 分支当前的提交，命中本地 Git 缓存时复用已有内容。无法确认远端版本时构建失败。构建阶段仅导出提交中的文件，编译页面并将来源、分支和提交写入镜像内的 `/app/preinstalled/sources.json`。无需在运行时联网完成首次安装。

初次部署默认关闭插件。既有数据卷只为已记录的预装副本补充 Git 来源，保留用户绑定的其他仓库和已有程序。无法确认旧版提交时标记为本地有改动。插件卡片的 Git 入口可检查并拉取更新，更新前核对本地修改提示。重建镜像不会自动替换已安装插件，也不会恢复已删除插件。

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

## Git 安装与更新

首期支持可信管理员从 HTTP(S)、SSH、git 或 file Git 仓库安装与更新第三方插件，只执行显式操作：不自动后台更新、不在启动时更新。普通插件可换源或切换分支，预装官方源只读，可另设开发源。`ref` 留空时在安装时解析并固定记录默认分支名，后续检查、更新使用已记录的分支，不会重新解析远程 HEAD。私有仓库沿用容器已有 SSH key 或 Git 凭据，不接受 URL 内嵌账号、密码、令牌、查询参数或片段。

接口：

- `POST /api/plugin-git/install`，正文 `{url, ref?, subdir?, enable?}`，默认 `enable=false`；参数先校验再进入系统管理操作队列，返回 `operation_id`。
- `GET /api/plugins/{id}/git-check`，只读同步检查远程提交和页面 SDK 版本差异，返回 `commit`、`remote_commit`、`update_available`、`page_rebuild_required`/`sdk_changed`、`local_modified`、`sdk_version`、`current_sdk_version` 等。
- `POST /api/plugins/{id}/git-check` 接收目标参数 `{mode, url?, ref?, subdir?}` 或空对象，返回目标、提交关系、领先和落后数量、警告及检查凭据。
- `POST /api/plugins/{id}/git-update` 传 `check_token`，`git-switch` 还需原样传入目标参数。有警告时须额外确认 `confirm=true`，`force` 只控制任务中断。
- `POST /api/plugins/{id}/git-set-dev` 保存未使用的开发源，传 `{url, ref?, subdir?}`。`git-remove-dev` 传空对象移除。详见[开发与换源](system-control.md#使用-git-开发插件)。

安装与更新先在 `data/temp` 暂存目录浅克隆，解析精确 commit，定位根目录或唯一子包（多包必须指定 `subdir`），校验 `plugin.json`、`__init__.py`、Python/JSON 语法、符号链接、路径、文件数（上限 5000）、展开体积（上限 150 MiB）、`requirements.txt` 依赖和 `requires.sakubot` 兼容范围。仅接受包目录，不支持单文件插件；忽略 `.git`、`node_modules`、`.venv`、`__pycache__`、`.env` 等。同名程序、系统能力、内置或已移除插件 ID 会被拒绝。

页面处理采用混合方式：仓库包含 `web/index.html` 时在暂存目录使用运行镜像内置的 `/app/plugin-sdk/build-page.mjs` 构建页面并记录为 `source`；仅包含 `web/dist/index.html` 时接受预构建结果并记录为 `prebuilt`；两者都存在时从源码重新构建。安装或更新不会执行 `npm install`、`setup.py`、仓库安装脚本或安装系统包。Python 依赖自动解析安装，依赖冲突或框架版本不兼容会拒绝操作并列出原因。缺少运行镜像 SDK 时源码页面构建失败，旧版插件保持不动。

安装默认不启用，启用失败会移除新程序与来源记录。更新先完成拉取、校验和页面构建，再等待旧插件任务结束，使用事务临时备份并替换程序；替换或加载失败恢复旧程序、旧来源记录与原启用状态。更新只替换程序目录，保留 `plugin_data`、KV 业务数据和原启用状态；依赖声明变化时提示重启。删除插件时清除 Git 来源绑定。来源记录保存在控制 KV，不写入插件目录；界面、日志、操作结果和公开 API 仅展示脱敏仓库地址。

## 本次交付

按会话要求不运行测试，不导入/导出/删除真实插件作为试验；仅执行构建与部署加载确认。升级前完整备份 data 与旧运行程序到 data 外 backups。

## Python 依赖管理

每个插件在包根目录的 `requirements.txt` 中逐行声明所需的 PyPI 包、版本范围、extras 和环境条件。不要依赖其他插件偶然安装的库。只安装兼容当前 Python 和平台的 wheel，拒绝 URL、VCS、路径、pip 参数和源码安装。所有插件共享解释器，仅安装可信来源的插件和依赖。

- Git 安装与更新、ZIP 导入合并全部已安装插件的声明，包括禁用的插件。先用镜像和本地 wheel 离线解析，缺包时才访问包索引。框架与已有手动安装包版本受保护。解析失败会拒绝变更。
- `/data/plugin_dependencies/.managed` 存放框架安装的包和用于离线重建的 wheel。不要手动修改。依赖变更先在临时目录完成，启用失败时回退。删除插件会离线重新计算依赖，清理不再需要的直接和间接依赖。禁用不清理。旧版直接安装在 `/data/plugin_dependencies` 的包仍可用，不会被自动删除。
- 镜像构建从预装仓库导出的 `requirements.txt` 收集依赖，用 `extensions/requirements.lock` 约束版本，按目标平台生成 `/app/plugin-wheels`。首次预装可离线完成。启动时按实际安装清单优先离线恢复，旧部署缺少其他依赖时尝试从包索引补齐，不会重装已删除的插件。删除插件不会改变镜像自带的 wheel。
- 正在运行的插件可能仍引用原模块。更换已加载的库，尤其是二进制扩展后，建议重启 SakuBot。
