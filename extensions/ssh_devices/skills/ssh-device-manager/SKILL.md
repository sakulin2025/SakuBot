---
name: ssh-device-manager
description: 管理 SSH 设备、公钥和 MCP 管道，并通过工作空间 ID 操作远端文件。需要通用命令时使用框架工作空间 Shell。
# generated skill entries
functions: {"ssh_device": {"backend": "ssh_device", "timeout": 120}, "ssh_file": {"backend": "ssh_file", "timeout": 120}, "ssh_mcp": {"backend": "ssh_mcp", "timeout": 120}, "ssh_public_key": {"backend": "ssh_public_key", "timeout": 120}}
# end generated skill entries
---

<!-- skill-execution:start -->
## 调用方式

先阅读本技能的流程与限制，再直接使用 `skill_tool(skill="ssh_devices.ssh-device-manager", func="函数名", args={...})`。
`skill_read` 的 `functions` 给出当前函数、参数和可用状态；本文中的原方法名对应同名技能函数。
技能函数独立于模型工具，不需要 `tool_load`，也不逐个暴露为模型工具。
结果在 `result` 中；大结果返回 `result_path`。写操作结果未知时先查状态，不自动重放。
返回与分支说明见 `references/operations.json`。确需逐步使用工具时，通过 `tool_search` 找到插件或 MCP 服务器组，再 `tool_load(type=..., id=...)` 整组加载。
<!-- skill-execution:end -->

# SSH 设备与连接

使用插件工具完成设备登记和连接管理。设备登记后会出现在框架工作空间列表中，按实际 ID 选取目标。

## 优先使用已有 MCP 管道

访问设备前先调用 `ssh_mcp(action="list")` 或框架 `mcp_servers`，优先复用已配置、可用且能满足任务的 MCP 管道。使用返回的完整 `source_id` 调用 `mcp_tools(action="list", server_id=...)` 查看能力，再用 `mcp_tools(action="load", server_id=..., names=[...])` 显式加载所需工具，同一轮即可直接调用。能力满足时复用该连接。

没有适用的 MCP 管道时，使用框架的工作空间 Shell 或插件 SFTP。调用结果不明时先核实目标状态，再决定后续操作。

## 管理 SSH MCP 连接

- `ssh_mcp` 支持 `list/get/add/update/remove/connect/disconnect/reconnect`，配置由 SSH 插件持久保存，并动态声明到框架。框架 MCP 页显示自管理连接，不能编辑或删除；修改声明使用 `ssh_mcp`。
- 先从 `ssh_device list` 取得实际设备 ID，复用已登记的地址、账号、公钥与主机指纹，不让用户重新手填 SSH 身份。仅缺少设备记录或首次公钥信任时沿用下述登记流程。
- 远端 stdio：`ssh_mcp(action="add", device=实际设备ID, details={"name":"用途名称","mode":"stdio","command":"远端可执行程序","args_json":"参数的 JSON 字符串数组","enabled":true})`。可选 `cwd`、`env_json`、`platform`、超时及 Agent/工具范围。配置和依赖来自已知信息；不要虚构可执行路径，也不要自动安装远端软件。Windows 使用 `node.exe`、`python.exe` 等解释器，将脚本路径放入参数；cmd/ps1 包装脚本应显式选择对应解释器。
- 远端 HTTP(S)：mode 为 `streamable-http`，设置远端视角的 `url`，例如其环回服务地址。SSH 隧道负责可达性和 SSH 验权；服务要求的 HTTP 认证继续使用 `headers_json`，TLS 证书验证保持开启。
- HTTP 服务必须预先运行，url 包含实际 MCP 路径，例如 `http://127.0.0.1:8765/mcp` 或 `http://[::1]:8765/mcp`。回环地址和 localhost 的解析属于 SSH 服务端所在网络环境；Windows HTTP 模式不启动 PowerShell，也不需要 platform/command/cwd/env_json。服务端须允许 TCP 转发，出现权限错误时按 hint 检查 OpenSSH 配置，不自动修改。Windows 桌面 MCP 由交互用户进程提供 HTTP 端点，隧道不改变其会话或权限。
- 新建默认停用；用户要求立即连接时设 `enabled=true`。保存返回的完整 `source_id` 交给 `mcp_tools` 加载。查询不返回环境变量或请求头中的凭据；更新密钥字段留空保留，`"{}"` 清空。
- 框架主动暂停的连接不会被插件重声明自动恢复。状态显示框架暂停时，通过 `mcp_manage(action="connect",server_id=...)` 恢复；不能依靠反复创建声明绕过暂停或权限限制。

## MCP 连接与 GUI 权限排障

诊断 MCP 时先读取 `phase/progress/deadline_at`、`error` 和最近 200 行 `stderr_tail`。`ready=true` 才表示完整工具发现成功，连接中的零工具不是就绪结果。`allowed_agents/tools` 接受逐行字符串或字符串数组；超时必须为数值秒数。

GUI 程序需要目标用户桌面：macOS 首次在桌面给实际 CuaDriver app/daemon 完成辅助功能、屏幕录制等 TCC 授权；不能假定 SSH 或 Terminal 的权限等价。Windows 报 Session 0 时保留原话，指导用户在交互会话启动 daemon；Cua Driver 可从桌面执行 `autostart enable/kick`，SSH 侧使用同用户 `mcp --socket \\.\pipe\cua-driver`。也可使用交互进程的 Streamable HTTP 端点。不要自动创建任务、修改系统权限或反复裸启动；不能因连接/调用结果不明而换通道重放写操作。详细步骤见插件 README。

## 提供公钥并登记设备

1. 用户索要 SSH 公钥、表示想让你连接设备时，调用 `ssh_public_key`。原样给出公钥；可同时提供返回的 `trust_command`，让用户在目标设备的目标账号下执行一次。私钥由插件保管，不索要用户私钥或登录密码。
2. 接着收集设备名字、描述、地址、用户名。已知的信息直接复用，只问缺失项。可以一句话询问：“给这台设备起什么名字、主要做什么、连接地址和用户名分别是什么？”
3. 不主动询问端口。用户没有说明时使用22；若用户提供非默认端口，包含在 SSH 命令或地址里，也要识别并记录。
4. 信息齐全后调用 `ssh_device(action="add", details={"name": ..., "description": ..., "address": ..., "username": ...})`，仅在用户提供端口时增加 `port`。不要虚构字段。更新已有设备先列出记录，用明确的设备 ID 调用 `update`，避免重复登记。
5. 告诉用户已保存的设备名字和连接信息。添加记录不代表连接成功。用户要求连接或开始远程任务时，按目标用途调用框架 Shell 或 SFTP。

## 在 SSH 工作空间执行

1. 调用 `workspace_list_sources` 取得设备的 `workspace_id`，格式为 `ssh_devices:<设备 ID>`。
2. 调用 `workspace_switch(workspace_id=...)` 设置本轮默认目标，或者只给一次 `workspace_shell` 调用传入 `workspace_id`。
3. 用 `workspace_shell(command=..., description=..., cwd=...)` 执行。Windows 使用 PowerShell，Linux/macOS 使用 POSIX sh。每次执行有独立进程，`cwd` 相对于远端用户主目录。通过 `wait_seconds=0` 启动多条独立后台任务，用任务 ID 查看和停止。
4. 如果返回 `remote_state=unknown`，先核实远端状态，再决定是否重新执行。切回本地容器使用 `workspace_switch(workspace_id="local")`。

## 文件操作与传输

- 用同一个 `workspace_id` 调用 `ssh_file`。相对路径基于远端 SFTP 默认目录，Windows 可以使用盘符和反斜杠路径。上传传本地共享工作空间相对路径 `local_path` 和远端 `path`，下载传远端 `path`。
- 工具默认等待 5 秒，`wait_seconds` 接受 0–30 秒。文件自动分块，设备的 `file_timeout`（默认 60 秒）限制单次 SFTP 响应的等待时间。持续取得进展时可以继续传输。
- 使用返回的 `workspace_id` 和 `transfer_id` 调用 `transfer_status` 查看状态、已传字节、总量和百分比。进度也出现在「SSH 设备 → 文件传输」。用 `transfer_cancel` 停止。
- `status=completed` 表示成功。下载成功返回本地 `workspace_path` 和 `artifact`。传输超时或中断后先核实远端文件。设备连接配置变更、移除或插件重载会中断受影响的传输。
