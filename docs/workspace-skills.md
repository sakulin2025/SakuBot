# 工作空间与 Skill

版本：0.10.1。

## 持久化目录

```text
data/
├── workspace/
│   ├── AGENTS.md
│   ├── notes/
│   ├── projects/
│   ├── artifacts/
│   └── tmp/
├── skills/
├── plugins/
└── plugin_data/
```

框架自动创建这些基础目录。AGENTS.md 仅在缺少时建立默认内容，不覆盖用户修改。目录在宿主机是 ~/ContainerService/napcat/data/sakubot，容器中是 /data。内置插件仍随镜像分发，外部插件保存在 data/plugins。

工作空间由框架提供持久文件服务，通过内置 workspace 插件暴露 AI 工具和页面；插件页面和路由来自插件声明，停用即撤销。Skills 索引由框架提供，读取工具由 skills 插件注册。插件使用公共 API。

## 文件管理

页面在左侧“插件 / 工作空间”。支持目录、搜索和分页、创建目录或文本文件、UTF-8 文本编辑、上传下载、移动重命名、删除。上传重名文件先显示覆盖确认。符号链接显示为不可操作条目。

工作空间上传按块写入临时文件，完成后用版本检查提交。二进制文件可下载。页面没有自动保存，只有显式保存。弹窗不因点击遮罩或 Esc 关闭。

文件工具：workspace_list、workspace_read、workspace_write、workspace_edit、workspace_patch、workspace_mkdir、workspace_move、workspace_remove。所有路径相对于工作空间，禁止绝对路径、路径穿越和符号链接。默认删除仅处理空目录；recursive=true 才递归删除。

list 返回 path、items、total、offset、has_more。条目包含 name、path、type、size、modified、version。read 返回带行号的 numbered_content、原文 content、version、size、binary、offset、next_offset、total_lines、has_more；offset 从 0 开始，limit 最大 500 行，单次文本最多约 60000 字符。超过页长度使用 next_offset，不按固定行数猜测下一页位置。超长单行使用文件下载。

局部修改不再要求 version 相同。workspace_edit 按 old 唯一匹配，workspace_patch 接受 hunks=[{start_line,old,new}]，按原文重新定位漂移的行号，所有修改块验证通过后一次写入。原文变化、不唯一或修改块重叠才报冲突。整文件覆盖可传 base_content 比较完整正文，或继续提供 version；移动删除和页面覆盖保留版本保护。版本根据 inode、大小、纳秒修改时间和状态时间生成。新文件可省略 version，已存在时拒绝直接覆盖。

冲突会返回 HTTP 409，重新读取并合并后再保存。文件页保留当前编辑内容，提供“重新读取”操作。目录版本用于检测目录自身和直接条目的变化，不代表整个子树的内容快照。显式递归删除仍会删除选定目录的完整子树。

所有 Agent 共用文件，单例上下文各自独立。重置不清理文件，tmp 不自动清理。框架文件操作使用进程内锁及原子替换；外部程序直接改文件不参与该锁，版本检测降低无意覆盖，工作空间不是进程沙箱。

## Skill 文件

独立安装：`data/skills/example/SKILL.md`。
包插件内置：`插件目录/skills/example/SKILL.md`。

```markdown
---
name: 示例技能
description: 需要某类操作流程或资料时使用。
---
# 示例技能

按需读取 references/guide.md，再使用对应工具完成工作。
```

YAML 元数据要求 name 和 description 为非空字符串，支持标准 YAML 多行语法。SKILL.md 最大 128 KiB。附属资料可放 references、scripts 等子目录；读取不会执行脚本。

完整 ID：`插件ID.技能目录名` 或 `local.技能目录名`。目录 ID 支持字母、数字、下划线和连字符。中文展示名放在 name。插件自带目录名以外也可显式注册：

```python
self.skill("example", Path(__file__).parent / "guides" / "example")
self.remove_skill("example")
```

加载包插件时自动扫描 skills 的直接子目录，显式同 ID 声明优先。插件停用、删除或重载时自动撤销声明，重新启用再注册。加载后新增目录在下次技能目录查询、检索或读取时自动发现；现有 SKILL.md 的修改在后续读取时生效。启动时的目录或文件读取失败保留为候选，后续访问自动重试，不需要重载整个插件。失败项目在管理页显示原因与待重试状态，恢复后自动清除。显式 remove_skill 的撤销不会被重扫恢复。独立技能目录按需扫描，无需重启。

工作空间提供 workspace.files。“插件与工具 / 技能”列出系统技能、已启用插件的技能和独立技能；只提供正文和附属文件查看，无写入、编辑、删除或开关操作。

## 模型加载

工作空间约定按需读取。开始涉及工作空间文件的任务时，可用 `workspace_read(path="AGENTS.md")` 了解约定。通过 `skill_search` 用关键词或语义发现技能，再用 `skill_read` 读取正文、functions 函数与参数；通过 `skill_tool` 执行。需要逐步交互时使用 `tool_search → tool_load(type,id)` 按插件或 MCP 服务器整组加载；技能函数不需要加载工具组。

- skill_list(query?, offset=0, limit=50)：当前人格可见技能，最多 100 条一页。
- skill_read(id)：完整 SKILL.md、元数据与附属文件索引（最多 500 项）。
- skill_read_file(id, path, offset=0, limit=200)：读取指定参考文件，按行分页。

Skills 是框架基础能力；所属业务插件不可见时，不提供其技能读取或执行。插件内置技能还需要其所属插件对该人格可见。不存在新的管理员或会话权限层。

不全量注入技能目录或正文；完整正文作为工具结果按需加载，可能参与后续历史压缩。停用技能不会抹除已经写入历史的工具结果，但后续索引和读取立即撤销。读取技能不会执行代码；skill_tool 只执行显式声明的具名入口，并继承调用者权限。

## 接口

所有管理接口使用现有管理令牌。

| 接口 | 行为 |
| --- | --- |
| GET /api/skills | 当前已发现技能和无效技能记录 |
| GET /api/skills/{id} | 技能正文和附属文件索引 |
| GET /api/skills/{id}/file?path=... | 附属文件分页正文 |
| GET /api/extensions/workspace/files | path / offset / limit / query |
| GET /api/extensions/workspace/file?path=... | 编辑器文档与版本 |
| POST /api/extensions/workspace/file | path / content / version |
| POST /api/extensions/workspace/mkdir | path |
| POST /api/extensions/workspace/move | path / destination / version |
| POST /api/extensions/workspace/remove | path / version / recursive |
| PUT /api/extensions/workspace/upload?path=...&version=... | 原始二进制请求体 |
| GET /api/extensions/workspace/download?path=... | 附件下载 |

文件的写入、移动和删除记入 workspace 追踪日志；AI 工具调用另有框架调用记录。页面操作与 AI 工具共用版本检查和文件服务。


## Shell 工作空间

工作空间文件与 Shell 工具均常驻，不需要 tool_load；仍遵守当前 Agent 的可见插件与工具权限。

用 `workspace_list_sources()` 查询当前目标和可用工作空间，`workspace_switch(workspace_id)` 切换本次 Agent 运行的默认目标。新运行默认 `local`；主 Agent 在当前运行内接入新来源后，需要重新确认原远程选择。各来源权限沿用所属插件的可见性。列表由游乐场「工作空间」展示，控制台读取 `GET /api/system/workspace/sources`。

`workspace_shell(command, description, cwd='', timeout=3600, wait_seconds=10, notify=true, workspace_id=可选)` 在当前目标执行，显式 ID 只影响该条命令。程序调用默认 `local`，远程目标须显式传 ID。command 与 description 必填，description 是一句话用途。wait_seconds 可选，默认10秒，范围0～30秒；0立即返回后台任务。等待窗口内结束直接返回结果，否则返回 running、background=true 和具体 id，原进程继续运行，不会为了转后台重新执行。

timeout 是命令的总运行上限，默认3600秒，范围1～604800秒，与等待时间独立。所有分支返回 id、status、description、exit_code、timed_out、output、output_bytes、truncated 等字段；运行中的 exit_code 为 null。输出持续排空，保留前48 KiB与后16 KiB。短任务已返回结果时不另发完成唤醒；转后台的任务默认结束后唤醒主 Agent，notify=false 可关闭。

初始 cwd 相对于所选工作空间的默认目录，本地为 `/data/workspace`，SSH 设备为远端用户主目录。目标身份决定文件与网络访问范围。每次是独立非交互进程，stdin 为 EOF，cd、环境变量和虚拟环境不跨调用保留。直接传前台命令，不使用 &、nohup 或自行 daemonize。

`workspace_shell_wait(id, message, wait_seconds=10)` 供主 Agent 等待已有任务。id 与 message 必填；先验证任务和等待参数，再将 message 按 message_send 相同的配置、主会话响应源与显式目标路由提交，网页同步，然后等待最多30秒。配置不向源发送时同样遵循该设置。返回 submitted 与 response_id 说明消息已提交，不保证外部源已送达；不要重复发送。仍运行返回 running 与原 id，不启动新命令。该进度消息也计入现有进度汇报策略。协作 Agent 将进度与结果交回主 Agent。

插件程序的 `await self.workspace.shell(command, cwd='', timeout=60)` 保留原有有界前台执行语义。需要新式等待转后台时使用 `await self.workspace.shell_runner.submit(command, description, cwd='', timeout=3600, wait_seconds=10)`。Shell 写入不提供文件版本检查，多 Agent 需要协调共同文件。

### 目录版本

`workspace_list` 和公共 `workspace.list()` 返回顶层 `path`、`version`，代表正在浏览的目录；每个 `items` 条目中的 version 只代表对应子项。可直接列出目标目录取得移动或删除所需的版本，空目录同样适用，无须列出父目录。查询过滤和分页不改变顶层版本的含义。

`mkdir` 返回创建时的版本；目录条目新增、删除、重命名后，应重新 list 该目录。列表构建期间检测到目录版本变化会报错，调用方重新获取即可。目录版本仍为目录自身的元数据版本，不等同于递归内容快照。

## 后台 Shell

镜像内置 curl、git、jq、rg、node、npm、ffmpeg、ffprobe、sqlite3 和 CA 证书。workspace_shell 已合并前台与后台入口，workspace_shell_run/start/status 已移除，不保留内部别名或参数转接。依赖旧前台结果的自动化脚本通过保存新版本迁移，改用原生 Python 文件或进程 API；新工具调用必须显式处理 running 分支。历史源码版本保留作审计，绑定和私有状态保持原样。

`workspace_shell_list` 返回最近有权访问的任务及用途，`workspace_shell_stop(id)` 停止任务并返回已保留输出。任务提交后固定 `workspace_id`，切换目标后仍按原任务 ID 等待或停止。全部目标共用最多 16 个活动任务。容器内停止会清理进程组，远端关闭会请求终止并释放通道。远端返回 `remote_state=unknown` 时先核实实际执行结果。文件编辑、发布及网页文件操作使用本地共享文件区，SSH 文件使用 `ssh_file`。

状态为 running、completed、failed、timed_out、cancelled、interrupted。记录保存在 /data/shell_jobs，输出约每秒落盘，完成立即保存；异常退出可能丢失最后一段输出。重启将遗留 running 标为 interrupted，不自动重跑。

低层程序接口 shell_runner.start/list_jobs/job/cancel_job 保持兼容；start/list_jobs 同步，submit/job/cancel_job 异步。job 默认不等待、不发送消息，Agent 使用 workspace_shell_wait。

## 后台任务完成事件（0.15.5）

工作空间插件管理通知循环，Shell 服务仅保存完成记录及通知状态。完成、失败、超时、取消和重启恢复为 interrupted 均可触发事件；以 shell-result:任务ID 作为幂等事件 ID，先入持久队列再标记已通知，避免重启重复入队。主 Agent 暂停时事件等待，恢复后处理。插件卸载停止通知循环，重新启用后补入未通知结果。后台任务不自动重跑。

公共 Shell.start 的内部参数 _completion 可记录 agent_id、actor、run_id；插件工具自动填写，不由模型指定。Shell.pending_notifications()/mark_notified(id) 由通知方使用。

## 统一检索与执行

技能支持关键词、语义和混合检索、具名 Python 脚本及调用者权限约束。见 [技能执行与检索](skill-execution.md)。skill_list 保留分页兼容；技能页可选择语义模型并查看执行入口。
