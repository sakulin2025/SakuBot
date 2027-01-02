---
name: system-control
description: 管理 SakuBot、动态加载或重载插件、导入导出插件包、绑定源码目录和编译应用、开发和发布第三方插件，以及安排重启后继续任务。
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

变更通过框架持久化队列执行，返回 operation_id 只代表已接收，不代表成功。主智能体提交的变更在本轮结束且记录保存后执行，不能在当前轮循环等待。同一轮提交且投递开关相同的待通知操作全部结束后，主智能体收到一条汇总唤醒。用 `wake_event_info` 查看 `management_operations` 中的操作 ID 和状态，再用 `system_operations` 查询各项结果与日志。停用系统管理会取消尚未执行的 Agent 管理请求，当前正在执行的操作仍会收尾。

插件扫描只发现程序，不会执行；明确指定 enable 才启用。重载会清理插件的工具、页面、触发源和声明的智能体。默认等目标插件任务完成，force=true 会中断任务，须有明确理由。基础能力不能单独停用或重载，需要时安排系统重启。`list`、`scan`、`dev_status` 和 `marketplace_candidates` 是即时读取；`dev_enable`、`dev_bind`、`dev_unbind` 和本地插件 `dev_exit` 立即执行并返回更新后的源码状态，不进入队列；其余动作会排队执行。

## 插件包

- 导入使用 `action=import`，`path` 为 ZIP 插件包的容器内路径，例如上传文件路径或导出产物的 `/data/workspace/artifacts/...zip`；默认不启用也不导入配置数据，`include_data=true` 才恢复包内数据。同名插件存在时拒绝覆盖。
- 导出使用 `action=export` 和 `id`，结果在 `/data/workspace/artifacts/plugin-<id>-<operation>.zip`；默认只含程序，`include_data=true` 才包含配置与业务数据，可能含密钥，只在用户要求时导出并按指定目标交付。

## 从源码创建插件

主智能体可调用 `system_plugins(action="create", path="/share/plugins/demo")` 从已有源码目录创建第三方插件。目录须位于持久挂载的 `/share` 或 `/data/workspace` 下，根目录包含 `plugin.json` 和 `__init__.py`。系统读取清单的短 ID，拒绝同名覆盖，编译页面、安装依赖并默认启用插件。传 `enabled=false` 可初始禁用。两种方式均自动开启开发状态并绑定该目录。任务在本轮结束后执行，通过 `system_operations` 确认结果。后续修改源码后使用 `dev_apply`。

## 插件开发状态

1. 用 `system_plugins(action=list)` 查已安装的完整 ID 和发行绑定。仅第三方插件可开发。调用 `dev_enable` 开启开发状态，再调用 `dev_bind`，传入 `id` 和 `path`。目录必须是持久挂载的 `/share/...` 或 `/data/workspace/...` 下的绝对路径，直接包含 `plugin.json` 和 `__init__.py`。禁止路径穿越和符号链接。请勿直接编辑运行目录。
2. 绑定不替换程序。用 `dev_status` 检查变化，显式调用 `dev_apply` 才从当前文件构建 SDK 页面、校验依赖并替换运行快照。用 `dev_unbind` 解除目录绑定。`dev_enable`、`dev_bind`、`dev_unbind` 和本地插件的 `dev_exit` 立即生效并返回更新后的源码状态，不创建系统任务；`dev_apply`、市场插件的 `dev_exit`、转换和市场更新排队，当前轮结束后通过 `system_operations` 查看结果。
3. 退出前告知用户后果并取得确认。`dev_exit` 必须显式传 `confirm=true` 和布尔值 `clear_data`。本地插件保留快照，传 false。市场插件移除实例后重新下载绑定发行包，只有用户明确要求清除配置和数据时才传 true。普通市场更新用 `marketplace_update`。
4. 转换前调用 `marketplace_candidates`，多个目标时请用户选择来源与发布者。`convert_marketplace` 传 `id`、`source_id`、`package_id`。普通插件必传 `enter_development`，false 立即迁移到发行版，true 安装发行版后进入未绑定开发状态。已开发插件省略此参数，保留运行快照和源码绑定。市场发布仍走独立的 PR 流程。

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
