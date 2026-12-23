---
name: 工作空间与 Shell
description: 创建或维护项目、笔记、草稿、报告，执行本地或远程命令时使用；说明直接 Shell、共享文件协作及文件 API 的版本检查。
# generated skill entries
functions: {"workspace_edit": {"backend": "workspace_edit", "timeout": 120}, "workspace_list": {"backend": "workspace_list", "timeout": 120}, "workspace_list_sources": {"backend": "workspace_list_sources", "timeout": 120}, "workspace_mkdir": {"backend": "workspace_mkdir", "timeout": 120}, "workspace_move": {"backend": "workspace_move", "timeout": 120}, "workspace_patch": {"backend": "workspace_patch", "timeout": 120}, "workspace_publish": {"backend": "workspace_publish", "timeout": 120}, "workspace_read": {"backend": "workspace_read", "timeout": 120}, "workspace_remove": {"backend": "workspace_remove", "timeout": 120}, "workspace_shell": {"backend": "workspace_shell", "timeout": 60}, "workspace_shell_list": {"backend": "workspace_shell_list", "timeout": 120}, "workspace_shell_stop": {"backend": "workspace_shell_stop", "timeout": 120}, "workspace_shell_wait": {"backend": "workspace_shell_wait", "timeout": 60}, "workspace_switch": {"backend": "workspace_switch", "timeout": 120}, "workspace_write": {"backend": "workspace_write", "timeout": 120}}
# end generated skill entries
---

<!-- skill-execution:start -->
## 调用方式

工作空间的文件和 Shell 工具常驻，可直接调用 `workspace_shell`、`workspace_read`、`workspace_patch` 等，无需 `tool_search` 或 `tool_load`。本技能用于查阅流程和补充说明。
也可通过 `skill_tool(skill="workspace.files", func="函数名", args={...})` 调用同名后端；参数以当前工具定义或 `skill_read` 返回的 functions 为准。
返回与分支说明见 `references/operations.json`。写操作结果未知时先查状态，不自动重放。
<!-- skill-execution:end -->

# 工作空间与 Shell

本地文件区为 `/data/workspace`。Shell 目标由框架管理，包含本地容器和插件声明的工作空间。

1. 新一轮默认使用 `local`。调用 `workspace_list_sources` 查询当前目标和可用目录，用 `workspace_switch` 切换本轮默认目标。单条命令也可显式传 `workspace_id`。
2. 每条命令在选定目标启动独立进程，`cwd` 为该目标下的相对目录。持久目录和环境设定应放进同一条命令。文件工具作用于本地文件区，SSH 文件使用相同工作空间 ID 调用 `ssh_file`。
3. 项目资料放 projects/项目名，持续资料放 notes/，完成产物放 artifacts/，临时内容放 tmp/。先查看目录及相关文件，再修改。
4. 读取大文件时限制输出，例如 sed、head、tail；也可用 Python。工具输出最多保留约64 KiB，返回 truncated、exit_code 和 timed_out。
5. workspace_shell 必填 command 和 description（一句话用途）。wait_seconds 可选，默认10秒、范围0～30；到期未结束自动转后台并返回 id，0立即后台。timeout 是独立的命令总超时，默认3600秒，最多604800秒。等待到期不会终止或重启命令；任务结果带有执行目标 ID。
6. 执行脚本前先阅读并理解内容。skill_read 返回技能的 directory，可据此找到附属脚本。读取技能不会自动运行脚本。
7. 多名成员同时工作时明确各自的输入和产物路径，避免同时写同一个文件。Shell 写入不提供文件 API 的 version 检查。
8. 局部修改使用 workspace_patch(path, hunks=[{start_line, old, new}]) 或 workspace_edit(path, old, new)，不必提供 version。old 是带必要上下文的唯一原文，不带行号前缀；行号漂移不拦截，目标原文已变或不唯一才报冲突。整文件覆盖可提供 base_content 比较原正文，或继续提供 version；移动删除仍用版本保护。
9. 文件持久保留，重置 Agent 不会清理文件。Python 等程序仅限镜像中已安装的工具和依赖，缺失时先检查环境，不能假定程序存在。

目录版本：`workspace_list(path="tmp/example")` 返回的顶层 `version` 属于 tmp/example 目录本身，`items[*].version` 属于各子项。移动或删除 tmp/example 时直接使用顶层版本，不需要绕到父目录获取。`mkdir` 的版本仅对应创建时状态；目录内新增、删除或重命名条目后，先重新 list 再操作。分页或搜索不改变顶层 version 的含义。目录版本基于目录元数据，不是整棵子树内容的快照；递归删除前仍需检查目标范围。版本冲突后重新查看并判断，不要绕过版本检查。

## 后台任务

镜像已内置 curl（HTTP 请求和下载）、git（代码仓库）、jq（JSON 处理）、rg（快速搜索文件内容）、node 和 npm（JavaScript 与依赖管理）、ffmpeg 和 ffprobe（音视频处理和媒体信息）、sqlite3（SQLite 数据库命令行）。

- workspace_shell(command, description, workspace_id=可选, cwd='', timeout=3600, wait_seconds=10, notify=true)：在等待窗口内完成则返回结果；否则返回 running、background=true 和任务 id，原进程继续运行。wait_seconds=0 立即后台。直接传命令，不添加 &、nohup，不自行 daemonize。同时最多16个任务。
- workspace_shell_wait(id, message, wait_seconds=10)：主 Agent 等待任务，message 必填，先按 message_send 的配置和路由提交到主会话，再等待0～30秒。返回状态、实时合并输出和退出码；仍运行返回 running 及原 id。不要重复发送这条进度消息。协作 Agent 将进度与结果交回主 Agent。
- workspace_shell_list()：查看有权访问的任务、用途及工作空间，最近的在前。
- workspace_shell_stop(id)：停止任务并保留输出。远程 `remote_state=unknown` 表示远端退出尚未确认。

适合构建、下载、批处理、临时开发服务。后台任务独立于当前 Agent 回合和重置；结束后默认以主动事件唤醒主 Agent，附上发起 Agent、任务 ID、退出码和输出，无需轮询；notify=false 可关闭主动唤醒。不要在任务启动后声称已经完成。stdin 仍为 EOF，不提供交互终端。

插件停用、重载或容器正常关闭会停止任务；异常重启后未完成任务标为 interrupted，不自动重跑。任务记录和有限输出保存在 /data/shell_jobs，最多保留100条，每条最多保留前48KiB和后16KiB。持续输出约每秒保存一次，异常退出可能丢失最后一段输出。任务记录按所属插件的可见范围查询。

## 带行号的内容补丁

workspace_read 同时提供 content 原文与 numbered_content 行号视图（行号从1开始）。用原文构造修改块，例如：

```json
{"path":"projects/example/app.py","hunks":[{"start_line":12,"old":"timeout = 30\n","new":"timeout = 60\n"}]}
```

所有修改块相对于同一份文件；框架在当前文件唯一匹配每个 old，支持其他位置变化和行号漂移。验证所有修改块无冲突、无重叠后一次写入，返回 matched_line、shifted 和新版本。添加内容时把相邻原文包含在 old/new 中作为锚点；删除内容时 new 为空。多处匹配请扩大 old 的上下文，不根据过期行号猜测。

附件交付：workspace_publish(path, kind="auto", send=true) 发布共享工作空间文件；主 Agent 默认同时发送到主对话，协作 Agent 返回附件元数据交给主 Agent，URL有效7天，不删除原文件。不要把容器本地路径当 NapCat 或浏览器可访问的 URL。

处理工作空间文件时，可先用 workspace_read 读取根目录 AGENTS.md 中的约定。
