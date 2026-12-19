# MCP 客户端

MCP 客户端集成于框架，在「插件 → MCP」管理手动连接、查看插件动态声明的连接。框架仅作为客户端，不提供 MCP Server 端点。

## 配置归属

| 来源 | 配置持有者 | 框架 MCP 页 |
| --- | --- | --- |
| 手动连接 | 框架 `/data/mcp.json` | 增删改、启停、重连、工具选择 |
| 插件声明 | 所属插件 | 配置只读、禁止删除；可暂停、恢复、重连和收紧工具范围 |

自管理项目显示所属插件和「管理」入口。修改或删除须通过所属插件的页面或管理工具。后端同样拒绝跨归属的编辑和删除。插件声明的 ID 与其所属插件组成完整 `插件ID:本地ID`；手动连接保持原 ID。

框架只在 `managed_overrides` 保存插件连接的暂停和工具排除选择，不复制远端地址、SSH 身份或插件凭据。框架恢复连接不能越过插件的停用状态；工具选择只能收紧插件允许的范围。声明撤回后不再显示，运维选择保留供同一来源重新声明时使用。

## 手动连接与 Agent 工具

- Streamable HTTP：填写完整 URL、可选请求头 JSON，例如 `{"Authorization":"Bearer ..."}`。
- SSE：传输方式选择 `SSE`（API 为 `transport="sse"`），填写完整事件流 URL，例如 `https://example.com/sse`，可选请求头与 Streamable HTTP 相同。使用传统 HTTP+SSE 协议，由服务端的 `endpoint` 事件提供消息提交地址；不要填写普通网页或 Streamable HTTP 的 `/mcp` 地址。
- stdio：填写容器内命令、参数 JSON 字符串数组、可选工作目录与环境变量 JSON。命令不经过 Shell，依赖须已存在于容器。
- 新建默认停用；启用后异步连接，失败指数退避，最长 120 秒。连接、调用超时和工具刷新间隔以秒计。
- 环境变量和请求头查询时隐藏；更新时留空保留，`"{}"` 清空。配置文件使用本地可信服务的权限模型，文件内为明文。

SSE 复用现有权限、工具组加载、目录刷新、断线退避和结果处理。连接超时约束事件流建立、初始化及首次发现；空闲 SSE 流不按调用超时断开，消息 POST 和工具等待仍受超时约束。使用 [官方 SDK 的 SSE 客户端](https://github.com/modelcontextprotocol/python-sdk/blob/v2.3.0/src/mcp/client/sse.py)，保留其同源端点限制，不跨域转发认证头；当前 SDK 的传统 SSE 单个事件上限为 1 MiB。传输方式显式选择，不自动回退或重放工具。插件自管理传输仍由所属插件实现；SSH 插件现有 HTTP 模式继续使用 Streamable HTTP。

主 Agent 使用 `mcp_manage` 执行 `list/get/add/update/remove/connect/disconnect/reconnect/refresh/set_tools`。`details` 与手动表单字段相同；请求立即连接时填写 `enabled=true`。`set_tools` 使用 `details.tools` 设置逐行原始工具名或 `*`，仅收紧自管理来源的插件授权范围。管理自声明项目时，根据返回的 `management_tool` 使用所属插件工具；框架管理工具只允许其查询和运维操作。

`mcp_servers` 返回当前 Agent 可见的来源和状态。访问已配置设备时优先复用可用、适用的 MCP 管道，不重复创建同用途连接或 SSH 会话。

## 整组加载与有效期

`tool_search(query='用途', type='mcp')` 搜索 MCP 服务器组，返回实际 id、name、ready 与当前授权工具数量。`tool_load(type='mcp',id='实际ID')` 等待首次发现，将该服务器当前授权且已启用的工具整组加入本轮后续模型请求；不执行工具，不接受单函数 names。

MCP 函数名采用 mcp__服务器名称__工具名。加载仅用于向后续模型请求提供定义；已经知道当前注册名称与参数时可直接调用，无需等待加载，不要求本轮请求出现该定义。lifetime 默认wake（本轮结束）；可选30m、1h、2h、today，today为下一次北京时间零点。定时呈现按具体 Agent 隔离，跨轮和重启保留，不因调用续期；到期停止注入定义，调用仍按当前注册、可用状态与权限处理。撤销、停用、权限收紧继续阻止调用。

mcp_tools 保留主智能体专属兼容入口：action=list 按 query、offset、limit 分页查看单服务器目录；action=load 也是按服务器整组加载，并接受与 tool_load 相同的 lifetime 枚举。tool_search、tool_load 同样为专属入口，主副本按专属开关执行。管理入口本身位于 plugin 类型的 mcp 组，通过 tool_search/tool_load 加载。普通业务技能直接 skill_tool，与任何工具组加载无关；普通子代理的可见通用工具自动提供。

工具组不会扩大授权。全局工具开关、服务器 Agent 白名单、成员 MCP 选择与服务器工具范围共同生效。插件来源仍要求所属插件启用且就绪。副本继承来源身份与创建时选择，后续收紧即时生效。远端 MCP 业务工具为通用；框架 mcp_manage 为专属，限主 Agent 或 main_fork_tools_enabled 允许的主副本直接模型调用，插件和脚本不能转调。

## 专业团队 MCP 可见性

成员编辑页分别配置「可见插件」与「可见 MCP」。`team_create_member`、`team_update_member` 使用 `visible_plugins` 选择插件 ID，使用独立的 `visible_mcp` 选择 MCP 服务器 ID。`visible_mcp=null` 表示全部符合服务器白名单的来源，`[]` 表示不提供远端 MCP 工具；更新时省略保持原值。`team_get_member` 返回 `available_plugins` 与 `available_mcp`，后者包含真实 id、name、ready、enabled、allowed 等字段；allowed 表示该成员是否满足服务器自身白名单。成员选择不能越过服务器白名单或工具开关。

自管理 Agent 的公共接口为 `handle.with_mcp(server_ids=None)`，与 `with_plugins` 分开。新授权在后续任务快照生效；撤销会阻止当前任务的后续调用。历史上误存进团队 visible_plugins 的现有 MCP ID 会迁移到 visible_mcp，不修改成员人格正文，也不重放失败请求。

专业团队成员及其副本自动获得全部可见且可用的 MCP 工具，无需手动 tool_load 或 mcp_tools(action="load")；可见插件的模型工具同样自动提供。来源首次发现并行等待至各自连接超时，失败来源恢复后在后续模型请求提供工具。服务器白名单、来源启停、工具选择和调用前的实时授权检查继续生效。

## 插件声明接口

`Plugin.manage_mcp_sources(entries)` 原子替换本插件的完整列表，传空列表撤回全部声明。声明包括：

- `id`、`name`、`revision`：稳定本地标识、名称与配置版本；相同声明重复提交不重连。
- `enabled`：默认 false；`allowed_agents`、`tools` 默认 `*`，支持逐行选择。
- `open_transport`：无参同步工厂，返回 SDK 接受的异步传输上下文。只有进入上下文时建立连接，退出负责关闭插件资源。
- 可选 `management_tool`、`transport_label`，以及 `connect_timeout=30`、`call_timeout=120`、`refresh_interval=60`。

声明阶段不能进行网络操作。插件在 setup 或配置变化时重声明，在 start 完成后才会建立传输。改变传输配置必须更新 revision；只重建闭包但配置版本未变不触发重连。插件停用时框架先撤销工具、取消调用并等待连接关闭，再执行插件 stop。旧插件实例不能重新发布声明。

`from sakubot.mcp_client import stdio_transport` 提供字节通道适配：`stdio_transport(read, write)` 接受 `await read() -> bytes`（空字节表示 EOF）及 `await write(bytes)`。异步上下文返回 MCP SDK 所需的消息流，通道及远端进程由调用插件持有。stdout 只承载 MCP，stderr 须独立消费。

SSH 参考实现位于 `extensions/ssh_devices/mcp_sources.py` 和 `mcp_transport.py`。核心不识别 SSH 设备字段，也不提供 SSH 专属配置表单。

传输工厂可声明可选关键字参数 `diagnostics=None`。框架传入诊断对象后，插件可使用 `set_phase(name)`、`set_hint(text)`、`add_secrets(values)`、`feed_stderr(bytes)` 和 `set_exit_code(code)` 报告进度及原因；`set_hint('')` 清除传输提示。提示与 stderr 一样经过配置秘密值脱敏，不应放入原始响应体或额外凭据。旧式无参数工厂继续兼容。

## 结果与执行

文本、结构化 JSON、`isError` 均按框架工具结果处理。完整结果保存在共享工作空间 `mcp_results/<随机ID>/result.json`，同时发布为附件。图片、音频和嵌入二进制资源保存成文件；图像模型可在下一次请求查看图片。资源链接保留，不自动读取。展示预算只影响模型中的文本，不限制文件大小或丢弃完整文件。

调用超时、取消或连接断开不自动重放远端工具。连接恢复仅重建传输、重新发现能力；执行结果不明时先核实状态，也不能改换 SSH 通道重复写操作。

使用官方 Python SDK 2.3 系列，支持协议协商和旧握手。当前不提供独立 Resources/Prompts 浏览入口、OAuth 自动登录、Sampling 或交互式 Elicitation，也不自动注入服务器 instructions。

管理 API：`GET /api/mcp`、`POST /api/mcp/actions`，使用现有管理认证。页面变更携带读取到的 revision，过期提交拒绝写入。

