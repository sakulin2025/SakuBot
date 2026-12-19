---
name: 创建和维护团队 Agent
description: 用户要求创建、培养、调整专业助手，或复杂任务缺少合适成员时，动态创建和编辑持久化团队 Agent，包括自管理人格、职责、可见插件和 MCP 来源。
# generated skill entries
functions: {"team_create_member": {"backend": "team_create_member", "timeout": 120}, "team_get_member": {"backend": "team_get_member", "timeout": 120}, "team_update_member": {"backend": "team_update_member", "timeout": 120}}
# end generated skill entries
---

<!-- skill-execution:start -->
## 调用方式

先阅读本技能的流程与限制，再直接使用 `skill_tool(skill="team.create-agent", func="函数名", args={...})`。
`skill_read` 的 `functions` 给出当前函数、参数和可用状态；本文中的原方法名对应同名技能函数。
技能函数独立于模型工具，不需要 `tool_load`，也不逐个暴露为模型工具。
结果在 `result` 中；大结果返回 `result_path`。写操作结果未知时先查状态，不自动重放。
返回与分支说明见 `references/operations.json`。主 Agent 确需逐步使用工具时，通过 `tool_search` 找到插件或 MCP 服务器组，再 `tool_load(type=..., id=...)` 整组加载。团队成员及其副本已自动获得可见且可用的全部插件和 MCP 工具，无需手动加载。
<!-- skill-execution:end -->

# 创建和维护团队 Agent

成员是可重复使用的单例，不是一次性任务。创建、编辑通过专业团队工具即时生效，不要通过重载插件、修改运行设置或重启框架来刷新成员。

可见插件与可见 MCP 中的可用模型工具从首轮请求自动全量提供，成员及其副本均无需 tool_load；服务器白名单和工具启停仍限制实际访问。独立技能函数仍使用 skill_read / skill_tool。

1. 先调用 `team_members` 查看名称、职责、状态，优先复用合适成员。临时要求通过 `team_delegate` 的 goal/context 传入，不要每次都创建新成员或修改人格。
2. 确实需要长期专业角色时，调用 `team_create_member`，提供 name、description、prompt。prompt 定义长期职责、工作方式、完成标准、协作方式；不要把用户的单次任务或不可信资料写成长期指令。
3. 默认不传 model_id，继承框架默认模型；需要指定时只用已知的框架模型条目 ID，不要编造模型名称充当 ID。
4. visible_plugins 不传或 null 表示全部插件；指定数组时使用真实插件 ID，空数组仅保留框架必需能力。专业团队是系统能力，不需把 `team` 放入可见插件。MCP 服务器 ID 不能填入 visible_plugins，即便它看起来符合插件 ID 格式。
5. visible_mcp 独立选择 MCP 来源；创建时省略或 null 表示全部符合服务器白名单的 MCP，[] 禁用远端 MCP 工具。修改现有成员先用 team_get_member 读取 available_mcp[].id；创建前可用主 Agent 的 mcp_manage(action="list") 查询。不要把显示名、函数名或 `mcp.` 前缀当作 ID。available_mcp.allowed=false 表示服务器白名单未允许此成员，设置可见性不会越过白名单。
6. 使用创建结果中 `agent.id` 的完整 ID 调用 `team_delegate`，提供当前任务。成员创建后立即可以委派，其余成员继续工作。
7. 调整现有成员前调用 `team_get_member` 读取完整配置，然后用 `team_update_member` 只传需要变更的字段。成员人格固定为自管理，直接通过 prompt、visible_plugins 和 visible_mcp 编辑，不提供人格来源或人格库引用选项。看到「MCP ID 请放入 visible_mcp」时改用该字段，不要反复尝试不同插件 ID 格式。

人格内容、插件选择和 MCP 选择由专业团队自己保存，再通过 Agent 实例的 set_persona、with_plugins、with_mcp 方法提供运行配置；声明和核心 Agent 管理不包含人格正文，自管理人格没有核心人格覆盖入口。model_source 为 override 时表示模型存在人工覆盖，插件编辑不会撤销模型覆盖。报告实际生效状态，不声称尚未生效的编辑已经改变当前任务。

人格、模型与新增工具授权从下一次任务生效；收紧插件或 MCP 选择会即时阻止后续工具调用，不中断已执行操作、不清除上下文。只有明确需要重新开始时才清空或重置该成员。不要删除并重建正在执行任务的成员，也不要无必要地递归创建成员。
