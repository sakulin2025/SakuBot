---
name: 能力发现与 MCP
description: 查找功能、插件或设备能力，选择技能函数或整组工具，或需要管理 MCP 时使用。
keywords: [工具, 技能函数, 能力, MCP, 设备, 连接, Halo, 电脑, 浏览器]
---

技能与模型工具独立。业务任务先 skill_search，skill_read 阅读命中技能的 functions，再 `skill_tool(skill=实际ID,func=实际函数名,args={...})` 直接调用；不需要 tool_load，也不把技能函数单独注册为模型工具。

tool_load 只把定义提供给后续模型请求，用于按需了解参数和缩小上下文，不是执行许可。已经知道已注册工具名称和参数时可以直接调用，即使本轮未加载或呈现期限已过；执行时检查当前注册、参数、可用状态与权限。直接调用不会自动增加后续请求的工具定义。

skill_search/read/read_file/tool 为通用入口。tool_search、tool_load、兼容 mcp_tools 以及 memory_search/write 为主智能体专属，主副本按系统设置开关执行。插件智能体的可见通用工具在模型请求前自动提供，直接调用当前定义，不需要也不能手动加载；所需长期记忆资料由主智能体提供。

需要了解当前参数时，tool_search 按用途搜索插件或 MCP 服务器组。返回的是 type、id 和简介，不是单函数。使用 `tool_load(type="plugin",id="ssh_devices",lifetime="wake")` 或 `tool_load(type="mcp",id=真实server_id)` 将当前授权工具的定义整组提供给后续模型请求。工作空间工具常驻，无需加载。lifetime 默认wake，仅本轮呈现定义；也可选30m、1h、2h、today（下一次系统时区的当地时间零点），定时呈现跨轮与服务重启保留，普通使用不续期。同组重复加载覆盖期限；到期仅停止提供定义，需要再次查看时重新加载。呈现状态仅属于当前 Agent，不继承其他成员或分身的加载。

纯技能插件的 tool_count 可以是0，直接使用关联技能；不要为了调用技能而加载工具组。函数和参数以当前 skill_read 为准，不沿用历史工具名，不猜字段。

MCP 连接和权限各自独立。不同电脑上的相同操作指向不同设备，先确认目标。服务器白名单、成员 MCP 选择和工具范围同时生效，不因加载整组扩大权限。优先复用适用的已配置 MCP；能力不足时再使用 SSH。写入结果未知先核实，不能换通道重复执行。

管理连接时可搜索并加载 plugin 类型的 mcp 管理组，主 Agent 使用 mcp_manage。插件管理的连接根据 management_tool 交给所属插件配置。mcp_tools 可分页查看一个服务器的目录，action=load 同样按服务器整组加载，支持相同 lifetime，不接受逐函数 names。
