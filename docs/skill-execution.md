# 工具组与技能函数

工作空间文件、Shell 工具和网络搜索 `web_search` 属于常驻 core 能力，无需加载。其余能力采用以下路径。框架提供两条独立的能力路径。需要模型逐步交互的操作作为工具，以插件或 MCP 服务器为单位加载。封装业务和脚本函数通过唯一的 `skill_tool(skill, func, args)` 直接调用，不单独注册为模型工具，也不依赖 tool_load。

## Agent 使用

```text
技能：skill_search(query) → skill_read(id) → skill_tool(skill, func, args)
工具定义发现：tool_search(query, type?) → tool_load(type, id, lifetime?) → 后续请求获得组内定义
已知注册工具：直接按名称和参数调用，独立检查当前执行权限
```

skill_search 支持 keyword、semantic、hybrid，默认混合检索；模型不可用时降级关键词并返回 warning。只返回当前有权读取的技能摘要。skill_read 的 functions 列出具名函数、参数 Schema、用途和 available，作为按需文档提供，不注入模型工具列表。

```json
{"skill":"qweather.usage","func":"qweather_weather","args":{"service":"now"}}
```

示意中的函数参数必须以当前 skill_read 文档为准，不能凭记忆补字段。调用技能不需要加载天气插件工具组。

主会话在命中技能函数后显示其简短文案。原生函数可通过 `ToolDisplay` 声明，技能清单可为单个入口设置 `label`。清单标签优先于原生默认名称，函数的命中格式化器可再补充具体目标。省略文案的技能入口显示函数 ID。命中信息和文案在执行前分别写入 `tool_calls.resolution` 和 `tool_calls.display`，通过 `tool.resolved` 推送。执行失败时保留已保存的文案，由状态呈现失败。

`tool_load` 显示命中的插件或 MCP 连接名称。实际 MCP 调用的文案使用 `MCP: 调用 <连接名> 连接的 <原始方法名> 方法`。工具详情可查看框架注册的工具 ID。

## 工具按组发现与加载

`tool_search(query='', type?, limit=5)` 返回插件组和 MCP 服务器组，包含 type、id、name、description、tool_count、ready 和关联技能 ID。type 为 plugin 或 mcp；不返回逐个函数搜索结果。纯技能插件也可被发现，tool_count=0 表示业务通过技能提供。

`tool_load(type='plugin', id='ssh_devices')` 整组提供该插件当前授权且可用于模型的工具；`tool_load(type='mcp', id='实际服务器ID')` 等待首次连接发现后整组加载该服务器当前授权的工具。没有逐函数 names 参数，也不再设置“每次最多20个函数”的限制。internal 函数仍不进入模型工具组。纯技能插件加载返回空 loaded 与关联技能，不会把技能函数变成模型工具。

加载只控制定义是否提供给后续模型请求，用于缩小上下文，不授予执行权限。已知已注册工具的名称和参数时可直接调用，即使本轮未加载、定义未出现在本轮请求中或呈现期限已过；不需要先加载，也不自动将直接调用的定义加入上下文。默认 lifetime=wake，定义仅在当前完整唤醒轮提供；可选30m、1h、2h、today，定时呈现跨轮和服务重启保留。成员的 MCP 选择与服务器白名单继续取交集，当前启用状态、权限和参数仍须满足。

工具搜索 tool_search、加载 tool_load 及兼容 mcp_tools 仅供主智能体或设置允许的主副本直接模型调用。插件智能体以及关闭专属权限的主副本强制使用 eager 模式：每次模型请求自动提供其可见且可用的全部通用插件和 MCP 工具，无需调用加载入口，也不创建或依赖加载租约。首轮等待已授权且启用的 MCP 完成首次发现尝试，各连接并行等待并受各自连接超时约束；失败来源不阻断其余工具，后续发现或更新的工具在下一次请求自动提供。定义快照记录实际提供内容，调用前独立检查当前权限。internal 方法不注入定义，独立技能函数保持原调用方式。

### 加载有效期

`tool_load(type, id, lifetime='wake')` 和 `mcp_tools(action='load', server_id=..., lifetime='wake')` 共用规则：

| lifetime | 过期时机 |
| --- | --- |
| wake | 当前完整 Agent 唤醒轮结束，默认值 |
| 30m | 加载成功后30分钟 |
| 1h | 加载成功后1小时 |
| 2h | 加载成功后2小时 |
| today | 下一次北京时间（Asia/Shanghai）零点 |

返回 lifetime、loaded_at、expires_at（Unix秒；wake 为 null）、expires_at_iso（带北京时间偏移；wake 为 null）、timezone。today 按日历日期计算，不是24小时后，也不是已经过去的当天零点。

记录按实际 Agent ID 和插件／MCP组保存，不使用 source_of 合并分身；其他成员与分身不继承加载状态。定时记录存于 kv 的 tool-group-leases:<agent_id>，默认wake只在 Invocation 内保存。重置 Agent、清空主上下文或删除 Agent 清理该 Agent 的记录；正常服务重启保留未到期的定时记录。

同组重复加载以本次参数覆盖，可延长或缩短；指定wake会撤销该组的定时保留。普通调用不续期。吸收消息、一次LLM请求结束、自动重试和上下文压缩不提前结束当前唤醒轮。

每次模型请求按呈现期限筛选注入的定义，到期仅停止后续注入。分发不依赖加载记录、呈现期限或 function_snapshots 中是否有同名函数；它按当前注册定义检查智能体／模型工具开关、插件／MCP 访问范围、专属权限、可用状态和参数，并在异步调用前回调后复查。定义更新时使用当前参数校验，回调期间替换处理器则拒绝本次分发，避免把已校验参数交给另一处理器。请求快照保持实际发送内容，不为一次直接调用补写或伪造定义。

self.tool/self.function 注册可调用工具。exposure 仅影响定义呈现：core 常驻、deferred 按组提供、internal 不直接注入模型定义。internal 兼容入口若已注册且调用者获授权，同样可按已知名称执行；audience 与业务条件仍限制谁能调用。仅注册原生技能后端而没有工具入口的函数仍通过 skill_tool 调用。MCP 远端工具默认 deferred，mcp_tools 保留目录与定义加载的兼容入口。

## 原生技能后端

原生技能函数存放在独立注册表，不经 Registry.call，不读取工具加载快照。推荐注册普通 Python 方法：

```python
from sakubot.plugin import Plugin

class Extension(Plugin):
    name = 'hello'

    def setup(self):
        self.skill_function(self.greet, skill='greeting', name='greet', tool_exposure=None)

    async def greet(self, name: str):
        """向指定名字生成问候。"""
        return {'greeting': '你好，' + name}
```

`skills/greeting/SKILL.md`：

```yaml
---
name: 问好
description: 需要向指定名字生成问候时使用。
keywords: [问候, 打招呼]
functions:
  greet:
    backend: greet
    timeout: 30
---
生成问候不代表已经发送消息。
```

Agent 直接调用 `skill_tool(skill='hello.greeting', func='greet', args={'name':'小明'})`。

`skill_function(handler, skill, name=None, description=None, tool_exposure=None, audience='all')` 从签名和 docstring 生成参数文档，支持同步或异步 Python 方法，可选 invocation 参数由框架提供。`skill_handler(name, description, parameters, handler, skill, tool_exposure=None, audience='all')` 接受显式参数 Schema 和 async handler(invocation, arguments)。两者都直接注册技能后端；skill 为所属技能目录 ID，完整 ID 由插件 ID 自动限定。

tool_exposure 默认 None，完全不创建同名工具。显式 internal 可额外保留同名程序方法，供旧自动化和管理页兼容，不向模型暴露，也不是技能调用的依赖。确需同时作为逐步交互工具时明确设 deferred；少量基础通信、记忆入口以及工作空间工具保留 core。仓库已将现有业务注册迁移到上述技能接口，直接绑定业务处理器，不再生成逐工具转发脚本。

## 技能自带 Python 函数

独立技能或需要单独脚本模块的技能可声明文件函数：

```yaml
functions:
  summarize:
    path: scripts/report.py
    callable: summarize
    label: 汇总数值
    description: 汇总传入的数值。
    parameters:
      type: object
      properties:
        values: {type: array, items: {type: number}}
      required: [values]
      additionalProperties: false
    timeout: 30
```

`scripts/report.py`：

```python
def summarize(values):
    return {'count': len(values), 'total': sum(values)}
```

skill_tool 选择这个具名函数并直接传入 args 字典中的参数；无需 main(ctx,event,tools)，没有 tools 字典，也不加载模型函数。脚本文件放在技能 scripts/ 中，支持同步/异步函数，最多256 KiB；拒绝路径穿越和符号链接。callable 默认等于 functions 中的函数名。文件函数应显式提供 object 根 parameters；省略时仅接受空对象。可选 `label` 为不超过 160 字符的聊天显示名称，`description` 供调用方了解用途。

需要运行资料时可声明可选 ctx 参数。框架注入 ctx.skill、func、agent_id、run_id、workspace、data_dir、state、save_state(values)、log(message)。state 按技能与函数隔离，最多64 KiB。ctx 不是用户参数。

脚本组合其他插件后端时，functions 条目用 requires 明确声明 `插件ID.技能目录:后端函数名`。脚本中 `await ctx.call('插件ID.技能目录', '后端函数名', {'参数': '值'})` 直接调用授权的原生后端，不走工具注册表，也不要求 tool_load。每次桥接都会复查授权与函数身份。脚本不能使用模型工具名或旧脚本的 script_wake/script_notify 特权。

## 权限、结果与生命周期

技能可用性取决于所属插件是否启用、就绪，以及当前 Agent 的插件授权；与该插件工具组是否加载无关。audience='main' 与模型工具共用权限策略，仅主 Agent 或 main_fork_tools_enabled 允许的主副本直接模型调用可用。开关默认 true，关闭即时撤销后续调用，重新开启从新的唤醒轮生效；插件智能体及其副本不能使用。专属范围不额外授予插件可见性。第三方处理器、自动化脚本和技能文件脚本的桥接调用不继承主权限。全局工具禁用开关仍同时禁止能力调用；撤销技能、插件卸载或替换后端会阻止后续调用。自动化编排保持通用。

函数目录 GET /api/functions?agent_id=main 返回所选智能体当前授权的模型／程序工具声明，条目包含 exposure 和 audience，顶层 tool_loading 表示 deferred 或 eager；不是某次模型请求的已发送快照。实际请求定义以执行记录的 function_snapshots 为准。

memory_search 与 memory_write 同时属于常驻模型工具和主专属技能后端。插件智能体不能通过 skill_tool 或文件技能桥接搜索、写入记忆，框架也不向其自动注入长期记忆；主副本按专属开关执行。网页记忆管理使用经过认证、参数校验的独立管理服务。

每个技能函数串行，顶层技能调用最多并行8个，执行超时1～600秒，并受外层 Agent 剩余预算约束。脚本在受监督进程执行，取消或超时清理进程组；原生异步后端按其正常取消规则处理。可信 Python 和进程隔离不是操作系统安全沙箱，取消不能撤销已发生的外部动作。失败、超时和重启不自动重放。

结果通常是 `{run_id,skill,func,result}`。超过12000字符时，完整结果保存在工作空间 skill_results/<id>/result.json，返回 result_path、result_chars、truncated、preview；preview 不是完整JSON。业务 error/success 字段保持原语义，后端返回不等于外部异步任务完成。

继续使用 skill_runs 保存技能、函数、调用者、父运行、版本、状态、结果与错误。表中 entry 列是函数名，沿用原字段以保留历史。技能状态在 skill:state:*，原自动化状态仍在 automation:state:*；原状态表、事件与自动化脚本不迁移、不清空。旧定时自动化继续 main(ctx,event,tools) 协议和原调用身份，属于独立系统。

## 发现恢复与维护

包插件 skills/*/SKILL.md 自动发现；显式 self.skill 优先。首次读取失败保留候选，后续目录查询、检索或读取自动重试。失败原因显示在技能管理页，恢复后清除；错误日志按变化去重。辅助目录不当作技能，显式撤销和插件卸载不会被扫描恢复。

开发时维护三份契约：参数来自当前后端声明或文件函数 parameters；返回和动作说明位于 tool_documentation.json；操作流程位于 SKILL.md，引用资料在 references/。`scripts/migrate-plugin-skills.py` 可静态迁移旧插件注册为独立技能后端并更新带标记的文档块，保留业务正文和旧自动化兼容方法。迁移时只删除框架生成的转发脚本，不删除作者脚本。

管理 API 沿用原认证：GET /api/tool-groups 按 Agent 查看插件/MCP 工具组；GET /api/skills、GET /api/skills/{id}、GET /api/skills/{id}/file；GET/PATCH /api/skills/settings 选择语义模型，留空沿用记忆模型；GET /api/skills/runs 和 GET /api/skills/runs/{run_id} 查询执行记录。管理接口不提供绕过 Agent 权限执行技能的旁路。
