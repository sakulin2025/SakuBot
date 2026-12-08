---
name: script-automation
description: 创建、修改和绑定事件脚本，查询插件当前文档与工具说明。
# generated skill entries
functions: {"event_listen": {"backend": "event_listen", "timeout": 120}, "script_binding": {"backend": "script_binding", "timeout": 120}, "script_development": {"backend": "script_development", "timeout": 120}, "script_execution": {"backend": "script_execution", "timeout": 120}, "script_manage": {"backend": "script_manage", "timeout": 120}, "script_run": {"backend": "script_run", "timeout": 120}, "script_tools": {"backend": "script_tools", "timeout": 120}}
# end generated skill entries
---

<!-- skill-execution:start -->
## 调用方式

先阅读本技能的流程与限制，再直接使用 `skill_tool(skill="scripts.script-automation", func="函数名", args={...})`。
`skill_read` 的 `functions` 给出当前函数、参数和可用状态；本文中的原方法名对应同名技能函数。
技能函数独立于模型工具，不需要 `tool_load`，也不逐个暴露为模型工具。
结果在 `result` 中；大结果返回 `result_path`。写操作结果未知时先查状态，不自动重放。
返回与分支说明见 `references/operations.json`。确需逐步使用工具时，通过 `tool_search` 找到插件或 MCP 服务器组，再 `tool_load(type=..., id=...)` 整组加载。
<!-- skill-execution:end -->

# 每次开发必须重新查阅

每次新建或修改脚本，都必须重新读取本技能，并调用 script_development 查阅本次涉及插件的当前文档、工具说明、参数、返回说明及事件示例。传入相关 tool_plugins 和 sources；next_offset 非空时继续读取并携带 documentation_hash，直到读完。

禁止凭记忆、经验、上次开发结果猜方法名、参数、字段、返回形式或事件结构。缺少文档时先读取插件源码或询问用户，不能编造字段、用一堆猜测性兼容分支替代查阅。script_tools 可补充查询最新方法目录。

# 接口

入口为 main(ctx,event,tools)，可以同步或异步。三个参数都是真正的普通 dict，不导入 SDK、不依赖类型快照或强制注解。

- ctx：run_id、script_id、workspace、data_dir、params；params 为普通 dict。
- event：id、source、at（Unix秒）、data（插件提供的普通 dict）。业务字段须查看当前插件文档。
- tools：完整方法名到可调用函数。插件方法使用 await tools["方法名"](参数名=值)，无需插件 ID，不使用点式命名空间。

```python
async def main(ctx, event, tools):
    tools["script_log"]("事件到达", source=event["source"])
    return {"id": event["id"], "data": event["data"]}
```

# 运行方法

- await tools["script_wake"](content, data=None, wake_details="", send_result_to_source=True)：唤醒主智能体。content 是消息正文。data 可用 wake_event_info 按需查询。只有需要直接展示的附加资料才写入 wake_details，使用自然语言。
- await tools["script_notify"](content, send_result_to_source=True, include_context=False)：固定通知。
- tools["script_log"](message, **data)：同步写执行日志，也可 print。
- tools["script_state_get"](key, default=None)：同步读取该脚本持久状态。
- tools["script_state_set"](key, value)：同步保存 JSON 状态。
- tools["script_state_delete"](key)：同步删除状态。

插件工具执行失败会抛异常；仅明确可恢复时捕获。不能仅根据结果有 error 或 success=false 推断整个调用没有执行，要按照当前工具文档解释业务结果。写入结果不确定时先查询，不盲目重试。

# 保存与绑定

修改前读取现有脚本，保存携带 expected_version。保存仅检查 Python 语法和三参数入口，不执行代码，不做类型检查，没有 hard 或强制保存流程。script_manage(action="check") 可检查语法，但不验证业务正确。

每次用 script_binding(action="sources") 重新读取事件说明；options 获取动态选项。事件为软声明，未声明来源和通配来源也可绑定。具名来源和泛来源均可绑定多个动作；新建省略绑定ID，编辑使用原绑定ID。动作可为脚本或 wake 提示词。

运行固定代码版本。超时或中断不能撤销外部操作；未获授权时不试运行有外部效果的脚本。脚本是可信本地代码，独立进程不是安全沙箱。

## 临时监听

主智能体等待短期事件时，可调用event_listen，无需创建永久脚本或绑定。每次先用script_binding(action="sources", source=...)重新查阅事件ID、字段与订阅参数，再创建监听。source支持具体ID和*；prompt为命中后的任务；once默认true，false持续监听；expires_in默认3600秒；block_scripts默认false，true仅阻止该匹配事件新启动自动化脚本，不取消旧任务，不屏蔽永久wake绑定或其他临时监听。创建工具只登记，不执行测试。

示例：event_listen(action="create", source="mattermost.webhook.<实际入口ID>", prompt="收到用户选择后，读取body并继续处理；按需要向原频道回应。", once=True, expires_in=600, block_scripts=True)。source_params使用来源定义的订阅/过滤字段，默认{}；不是嵌套JSON查询语言。send_result_to_source默认继承创建时本轮的设置，可显式指定；命中后向主智能体排队wake，网页始终可见，可用 wake_event_info 查询触发事件的数据。主会话源保持原样。

list/get查询状态，update更新并创建新的监听代次；已消费的一次监听需enabled=true重新启用。delete取消后续监听，不撤回已排队唤醒。状态为active/triggered/expired/disabled，重启保留监听与绝对过期时间，过期静默失效。插件停用期间不补发遗漏事件。任何监听都不能撤销已执行的脚本副作用。

## 重试最近失败的模型请求

`await tools["model_retry_last"]()` 无参数，建议仅在自动化脚本中调用。只有最后一次主智能体运行因模型请求失败且当前空闲时有效，返回event_id/status/previous_run_id，复用原消息，从失败的模型步骤恢复，已完成工具结果继续保留；不重新执行历史工具，不创建另一条相同消息。智能体主动调用必定失败，因为该工具调用意味着当前模型已成功返回。充值或恢复网络后可由事件脚本显式尝试；失败时不要循环调用，先查失败轨迹。不能用于重跑失败的工具或取消的任务。
