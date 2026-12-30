---
name: system-control
description: 管理 SakuBot、动态加载或重载插件、导入导出插件包、从 Git 安装或手动更新第三方插件、开发和发布第三方插件，以及安排重启后继续任务。
# generated skill entries
functions: {"system_config": {"backend": "system_config", "timeout": 120}, "system_operations": {"backend": "system_operations", "timeout": 120}, "system_plugins": {"backend": "system_plugins", "timeout": 120}, "system_restart": {"backend": "system_restart", "timeout": 120}, "system_startup_wake": {"backend": "system_startup_wake", "timeout": 120}, "system_status": {"backend": "system_status", "timeout": 120}}
# end generated skill entries
---

<!-- skill-execution:start -->
## 调用方式

先阅读本技能的流程与限制，再直接使用 `skill_tool(skill="system_control.system-control", func="函数名", args={...})`。
`skill_read` 的 `functions` 给出当前函数、参数和可用状态；本文中的原方法名对应同名技能函数。
技能函数独立于模型工具，不需要 `tool_load`，也不逐个暴露为模型工具。
结果在 `result` 中；大结果返回 `result_path`。写操作结果未知时先查状态，不自动重放。
返回与分支说明见 `references/operations.json`。确需逐步使用工具时，通过 `tool_search` 找到插件或 MCP 服务器组，再 `tool_load(type=..., id=...)` 整组加载。
<!-- skill-execution:end -->

通过 system_status、system_plugins、system_config、system_operations、system_restart 和 system_startup_wake 操作框架。只有主智能体可调用这些管理函数。

## 操作与结果

变更通过框架持久化队列执行，返回 operation_id 只代表已接收，不代表成功。主智能体提交的变更在本轮结束且记录保存后执行，不能在当前轮循环等待。操作结束后会自动唤醒主智能体回报操作 ID 与状态，再用 system_operations 查询结果和日志。停用系统管理会取消尚未执行的 Agent 管理请求，当前正在执行的操作仍会收尾。

插件扫描只发现程序，不会执行；明确指定 enable 才启用。重载会清理插件的工具、页面、触发源和声明的智能体。默认等目标插件任务完成，force=true 会中断任务，须有明确理由。基础能力不能单独停用或重载，需要时安排系统重启。`list`、`scan` 和 `git_check` 是即时读取，不进入队列；其余动作会排队执行。

## 插件包与 Git 安装/更新

- 导入使用 `action=import`，`path` 为 ZIP 插件包的容器内路径，例如上传文件路径或导出产物的 `/data/workspace/artifacts/...zip`；默认不启用也不导入配置数据，`include_data=true` 才恢复包内数据。同名插件存在时拒绝覆盖。
- 导出使用 `action=export` 和 `id`，结果在 `/data/workspace/artifacts/plugin-<id>-<operation>.zip`；默认只含程序，`include_data=true` 才包含配置与业务数据，可能含密钥，只在用户要求时导出并按指定目标交付。
- Git 安装使用 `action=git_install`，支持 `url`、`ref`、`subdir`、`enable`。默认不启用；`url` 不能内嵌账号或令牌；`ref` 留空时在安装时解析并固定默认分支，后续检查和更新不重新解析远程 HEAD；`subdir` 留空时使用根目录或自动识别唯一子包，多包必须指定。
- Git 安装与更新只接受包含 `plugin.json` 和 `__init__.py` 的包目录，先在暂存目录克隆、校验语法/清单/依赖/`requires.sakubot` 兼容范围与符号链接，再发布程序或替换旧版。页面源码会在暂存目录用当前镜像内置 SDK 构建；自动安装声明的 Python wheel，不执行 `npm install` 或插件安装脚本。依赖冲突或构建失败时保持旧版。删除时清理不再使用的托管依赖，禁用时保留。

## 使用 Git 开发插件

1. 阅读 `/app/plugin-sdk/docs/plugin-development.md`，使用 `system_plugins(action=list)` 查看插件 ID、当前提交和 `source.active`。预装和市场插件通过 `source.marketplace.package_id` 绑定发行包，`source.dev` 是可选开发源。
2. 使用 `workspace_shell` 在容器的 `/data/workspace/projects/<id>` 克隆或初始化独立仓库。通过文件工具或 Shell 编辑、检查、测试，核对 `git status` 和 `git diff`，按用户授权提交和推送。不要直接修改 `/data/plugins`。部署读取 Git 提交，未提交文件不会随更新生效。
3. 本地开发可用 `file:///data/workspace/projects/<id>` 和已提交的分支，无需推送。普通插件使用 `mode=custom` 和 `url`，可传 `ref`、`subdir`。预装和市场插件使用 `mode=dev` 和相同的仓库参数，可指向 Fork 或同 ID 的其他实现。仅保存开发源用 `git_set_dev`，使用已保存开发源只需 `mode=dev`。编辑正在使用的开发源要切换并更新。切回绑定的市场版本只传 `mode=official`，之后可用 `git_remove_dev` 移除开发源。
4. 先调用 `git_check`，传 `id` 和拟切换的目标参数，检查当前来源时只传 `id`。核对 `commit`、`remote_commit`、`relation`、`ahead`、`behind`、`local_modified` 和 `sdk_changed`。只有目标领先才标记 `update_available`。市场包按插件版本和构建修订 marketplace.revision 比较，remote_commit 为安装包 SHA-256，版本见 marketplace.version。
5. 切换时用 `git_switch` 原样提交目标参数，更新当前源用 `git_update`。两者都要传 `id` 和本次 `check_token`。若 `warnings` 非空，向用户列明回退、分叉、无共同历史、未知关系或覆盖本地改动等风险，获得明确确认后才传 `confirm=true`。`force` 只允许中断任务。检查失效时重新检查，不能沿用旧确认。市场 ZIP 使用开发源切换，`git_unbind_marketplace` 仅适用于未迁移的旧 Git 绑定。
6. 变更排队，在本轮结束后执行。用 `system_operations` 查看结果。框架在暂存目录校验同名包、解析依赖并构建页面，失败时恢复原程序和来源。成功后保留启用状态、配置和业务数据，依赖变化时按提示重启。历史版本由 Git 管理，回退可切至明确的提交，无法撤销业务数据迁移或外部操作。

## 重启

system_restart 在主轮结束和其他 Agent 任务结束后通知监督进程重启，无需 Docker 控制权限。提供 reason、progress 和 resume：说明已经完成的操作、结果未知的操作和下一步目标。新进程会以去重的全新 wake 继续目标，不会恢复或重放旧协程、Shell 命令或工具调用。主智能体停用或模型未配置时，恢复唤醒会等待配置就绪。重启之间至少间隔 30 秒，15 分钟最多三次，不要形成自动重启循环。

## Docker 或宿主机重启前预约

需要在 Docker、Compose 或宿主机重启后继续任务时，按以下顺序操作：

1. 调用 system_startup_wake，传 action=schedule 和 prompt，写明启动后需要核对的状态和后续目标。
2. 等工具确认预约已保存，再在宿主机执行重启。可以只预约，由用户之后重启。
3. 新进程就绪后，预约产生一次新的主智能体唤醒。根据实际状态继续，避免重复预约同一次重启或重放结果未确认的操作。

用 action=status 查看，用 action=cancel 取消尚未投递的预约。一次只保留一个预约。只重启 SakuBot 工作进程时，system_restart 的 resume 可完成同一轮内部重启续办。

内置系统管理开关只控制框架正式管理接口，不隔离已有 Shell 或可信 Python 插件对文件系统的访问。

启动预约和内部重启续办会恢复调用当时的主会话源。投递开关默认继承调用当时的设置，可用 send_result_to_source 覆盖。目标未就绪时保留网页结果，不自动改发到其他会话。

开发插件时必须遵守插件开发文档中的文件规则。上传、下载、收发附件、存储与转换均无插件自设的文件大小上限。使用流式文件读写，保留上游错误并清理未完成的文件。
