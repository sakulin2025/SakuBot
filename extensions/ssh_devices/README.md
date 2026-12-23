# SSH 设备与 MCP 管道

访问设备时，Agent 必须先查询 `ssh_mcp` 或框架 `mcp_servers`，优先复用已配置、可用且能完成任务的 MCP 管道。使用 `mcp_tools` 显式加载后调用；没有适用的 MCP 管道时，可使用框架 Shell 和插件 SFTP。执行结果不明时先核实状态，不能改用 SSH 重复写操作。

## 配置与使用

SSH 插件页面增加 MCP 标签。`ssh_mcp` 也可完成全部声明管理，无需在框架重复手填 SSH 设备信息。

- `list/get`：查询脱敏连接，返回本地 id 和框架使用的完整 source_id。
- `add/update`：关联实际设备 ID，设置用途名称和访问方式；默认停用，请求立即连接时传 enabled=true。
- `connect/disconnect/reconnect/remove`：启停、重建传输或删除声明。重连不重放工具调用。

远端 stdio 的 mode 为 `stdio`，设置远端 command、args_json，可选 cwd、env_json 和 platform。程序必须以 stdio 方式运行并保持 stdout 为 MCP 协议输出；诊断写到 stderr。Linux/macOS 使用安全转义后的前台进程；Windows 使用独立 PowerShell 启动器转发字节流，command 选 node.exe/python.exe 等原生可执行程序，将脚本放入参数。cmd/ps1 包装器须显式指定对应解释器。框架不自动安装远端软件。

远端 HTTP(S) 的 mode 为 `streamable-http`，url 使用远端设备视角的地址；可填写环回服务 URL。连接通过仅绑定本地回环地址的 SSH SOCKS 隧道，保持原始 Host、URL 与 TLS 校验。SSH 负责设备认证与可达性；MCP 服务自身要求的 HTTP 凭据仍配置在 headers_json。SSH 服务需允许相应 TCP 转发，插件不自动改动服务端配置。

例如，先从 `ssh_device list` 取得实际设备 ID，再创建连接：

```python
ssh_mcp(action="add", device="实际设备ID", details={
    "name": "远端回环 MCP",
    "mode": "streamable-http",
    "url": "http://127.0.0.1:8765/mcp",
    "enabled": True,
    "headers_json": "{}"
})
```

URL 必须是完整 Streamable HTTP MCP 端点，包含实际路径；普通 HTTP 页面、原始 TCP 服务及旧式 SSE 地址不能直接使用。需要 Bearer 认证时，`headers_json` 使用 `"{\"Authorization\":\"Bearer TOKEN\"}"`。连接只管理 HTTP 会话与隧道，远端服务须预先启动；断开不会停止该服务。

### Windows 与回环地址

HTTP 模式在 Windows、Linux、macOS 使用相同的 SSH TCP 通道，不启动远端 Shell，也不使用 stdio 的 platform、command、cwd 或 env_json。Windows OpenSSH 的有效配置须允许本地 TCP 转发，例如 `AllowTcpForwarding yes` 或 `local`；同时核对 `DisableForwarding`、`PermitOpen` 和公钥上的转发限制。配置文件通常位于 `%ProgramData%\ssh\sshd_config`，由设备管理员维护，插件不自动修改或重启 SSH 服务。

`127.0.0.1`、`localhost` 和 `[::1]` 都从 SSH 服务端所在网络环境访问；localhost 的解析也发生在远端。服务只监听 IPv4 时使用 `http://127.0.0.1:8765/mcp`，只监听 IPv6 时使用 `http://[::1]:8765/mcp`；保留服务所需的主机名及 HTTPS 证书身份。WSL、容器、虚拟机有各自的回环地址，需要先使端点在 SSH 服务端的网络环境可达。

Windows 桌面控制类 MCP 应由已登录桌面的交互进程提供端点，SSH 只负责转发；转发不会将 Session 0 中的服务变成交互进程，也不会增加桌面权限。HTTP 认证与服务自身的访问控制继续生效。

建立 HTTP 连接时先打开并关闭一条目标 TCP 通道，以保留 SSH 服务返回的转发拒绝或目标连接失败原因；随后通过 SOCKS 承载全部 MCP HTTP 请求。诊断区分转发权限、目标监听地址、HTTP 401/403/404/405、响应超时与 TLS 证书问题。空闲 GET 通知流不使用工具调用的读取超时，POST 工具调用仍受调用超时限制。SSH 断线会立即结束传输并撤销就绪状态，重新连接不重放工具调用。

allowed_agents/tools 支持逐行 ID/原始工具名字符串或字符串数组，例如 `"*"`、`["*"]`、`["main"]`。超时和刷新间隔为 1～86400 的数值秒数，不接受字符串或布尔值。`args_json` 仍为 JSON 数组字符串，例如 `"[\"mcp\"]"`。未知字段、错误类型及数组元素都会返回具体字段路径，环境变量与请求头错误不回显秘密值。环境变量与请求头查询不返回原值，空字符串保留已有配置，"{}" 清空。

## 连接进度与进程诊断

`ssh_mcp list/get`、框架 MCP 查询和页面使用同一份状态。`ready=true` 表示初始化和完整工具发现、注册均已完成；`tool_count` 来自完整目录，不是预估值。服务确实不提供工具时显示“已连接（无工具）”。连接阶段包括 SSH 认证、系统识别、进程启动、MCP 初始化、工具发现；`progress` 显示等待时间、总连接超时与重试倒计时，`deadline_at`、`next_retry_at` 为 Unix 秒时间戳。

连接和工具调用期间持续保留最近 200 行 `stderr_tail`，处理 UTF-8、UTF-16/BOM、CRLF 及 PowerShell CLIXML，stdout 始终只用于 MCP 协议。失败的 `error` 包含阶段、原始原因、进程退出码（如已知）及 stderr；`hint` 提供已识别问题的处理路径。stderr 是整个 source 进程的输出，并发调用时不能据此断言某一行属于哪个调用。诊断只在授权查询及工具结果中提供，配置中的环境变量与请求头值会脱敏，不将原始 stderr 写入系统日志。失败调用不会自动重放。

## 工作空间和文件传输

每个已登记设备都动态声明为 `ssh_devices:<设备 ID>`。用 `workspace_list_sources` 查看，用 `workspace_switch` 设置本轮 Shell 目标，或给 `workspace_shell` 显式传 `workspace_id`。默认目录为 SSH 用户主目录，Windows 使用 PowerShell，Linux/macOS 使用 POSIX sh。每条命令独立运行，使用 `cwd` 指定初始目录。迁移旧持久终端调用时，将相关命令放进一次调用，或在各次调用显式提供 `cwd` 和环境变量。

`ssh_file` 用相同的 `workspace_id` 连接 SFTP。上传提供本地共享工作空间相对路径 `local_path` 和远端 `path`。下载提供远端 `path`，成功后返回本地 `workspace_path` 和 `artifact`。相对远端路径基于 SFTP 默认目录。

工具默认等待 5 秒，`wait_seconds` 支持 0–30 秒。使用 `workspace_id` 和 `transfer_id` 调用 `transfer_status` 或 `transfer_cancel`，也可在「SSH 设备 → 文件传输」查看进度。设备的 `file_timeout` 默认 60 秒，限制等待每次 SFTP 响应的时间，持续推进的传输可跨越该时限。上传中断后先核实远端文件。任务记录保留在当前插件实例中。

## GUI 程序的两个常见问题

### macOS TCC 归属

SSH 登录成功不等于获得辅助功能或屏幕录制权限。TCC 取决于真正执行桌面操作的 app/daemon 身份及启动链；不要假定给 Terminal 授权即可覆盖 SSH 子进程。Cua Driver 应使用已安装并保持签名身份的 `/Applications/CuaDriver.app`，先在目标用户桌面完成 CuaDriver 的辅助功能、屏幕录制和必要的自动化/直接截屏授权，让 `mcp` 代理到 app-owned daemon。可在该桌面使用 `cua-driver permissions grant`，再用 `permissions status --json` 确认 daemon 权限；不要由插件自动重置 TCC 或修改隐私数据库。

本项目可配置 `command=/Applications/CuaDriver.app/Contents/MacOS/cua-driver`、`args_json="[\"mcp\"]"`。完整工具发现成功不代表截屏授权成功，还需单独调用 `get_desktop_state` 检查图片。参见 [Cua 官方远程与权限说明](https://cua.ai/docs/cua-driver/guides/vms-and-remote)。

### Windows Session 0

OpenSSH 启动的进程通常位于非交互的 Session 0；增加 SSH 权限或换 PowerShell 参数不能提供交互桌面。遇到 `requires an interactive Windows user session` 或 `running in Windows Session 0`，应在已登录桌面的用户会话启动 GUI daemon：计划任务选择“仅当用户登录时运行”，或使用交互会话代理。不能仅启动任务后继续连接原来的 stdio 管道；SSH 侧还必须连接该交互进程的 IPC 或 MCP 端点。

Cua Driver 的具体路径是在 RDP/本地桌面执行 `cua-driver autostart enable`、`cua-driver autostart kick`，SSH 使用同一 Windows 用户，将 `args_json` 设为 `["mcp","--socket","\\\\.\\pipe\\cua-driver"]` 对应的 JSON 字符串。named pipe 属于该用户；不同账号即使看见管道也可能访问被拒绝。裸 `mcp` 在 Windows 会启动自身 runtime，不能解决 Session 0。也可以由交互进程提供 Streamable HTTP，再通过现有 SSH 隧道访问；原始 TCP 端口需要相应 stdio/MCP 桥接，不能直接当作 HTTP MCP。参见 [Cua 官方 Windows 指南](https://cua.ai/docs/cua-driver/guides/vms-and-remote#windows-over-ssh) 和 [微软交互式任务登录类型](https://learn.microsoft.com/en-us/windows/win32/api/taskschd/ne-taskschd-task_logon_type)。插件只报告和提示，不自动创建计划任务、变更登录策略或开启端点。

## 身份与生命周期

设备、公钥和主机指纹沿用现有 SSH 插件。首次信任按原流程完成，身份变更继续拒绝连接。MCP 使用专用连接池与独立通道，不创建终端会话记录，也不受终端 cwd、输出标记和空闲回收影响；同设备多个 MCP 可共用一条认证连接。

MCP 声明保存在插件数据目录的 mcp.json，设备登记保存在 state.json，密钥与 host_keys.json 保持原位置。更新或删除设备会撤销受影响声明、关闭旧通道，更新后重新声明，删除时移除关联 MCP 配置。插件卸载先关闭 MCP，再释放 SSH 资源。

框架 MCP 页将这些连接标记为插件自管理，不能编辑或删除。框架可暂停、恢复、重连及收紧工具范围；框架暂停不会被插件重声明清除。恢复框架暂停使用 mcp_manage connect，修改声明使用 ssh_mcp。

进程关闭按 stdin EOF、限时等待、终止进程/通道的顺序尽力清理，不保证清除已主动脱离的远端后台进程。连接失败可以重新建立通道，已提交的工具调用不会自动重放。

<!-- native-skills:start -->
业务函数使用 `skill_search → skill_read → skill_tool(skill,func,args)`，直接执行，不需要工具加载。逐步交互工具以插件或 MCP 服务器为单位，通过 `tool_search → tool_load(type,id)` 整组加载。
<!-- native-skills:end -->
