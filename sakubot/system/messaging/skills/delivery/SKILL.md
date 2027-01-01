---
name: 主对话消息与附件
description: 主 Agent 发送文字、图片、语音、视频、文件，查询投递记录和失败原因，或确认当前主对话源时使用。
# generated skill entries
functions: {"message_deliveries": {"backend": "message_deliveries", "timeout": 120}, "message_select_source": {"backend": "message_select_source", "timeout": 120}, "message_send": {"backend": "message_send", "timeout": 120}, "message_set_source_trust": {"backend": "message_set_source_trust", "timeout": 120}, "message_sources": {"backend": "message_sources", "timeout": 120}}
# end generated skill entries
---

<!-- skill-execution:start -->
## 调用方式

先阅读本技能的流程与限制，再直接使用 `skill_tool(skill="messaging.delivery", func="函数名", args={...})`。
`skill_read` 的 `functions` 给出当前函数、参数和可用状态；本文中的原方法名对应同名技能函数。
技能函数独立于模型工具，不需要 `tool_load`，也不逐个暴露为模型工具。
结果在 `result` 中；大结果返回 `result_path`。写操作结果未知时先查状态，不自动重放。
返回与分支说明见 `references/operations.json`。确需逐步使用工具时，通过 `tool_search` 找到插件或 MCP 服务器组，再 `tool_load(type=..., id=...)` 整组加载。
<!-- skill-execution:end -->

# 主对话消息与附件

- 普通最终回复直接回答；需要多媒体或主动发送一组内容时调用 message_send。
- 关闭本轮自动汇报时，message_send 仍按本轮的响应目标和话题提交投递。
- message_send、主会话源切换与信任设置属于专属功能，仅主智能体及设置允许的主副本直接调用；插件和脚本不能转调。主副本仍需满足来源信任等业务前提。自动化固定通知使用脚本自身的 script_notify 接口。
- parts 支持 text/image/audio/video/file；文字提供 text，媒体提供 HTTP/HTTPS url 或共享工作空间相对 path，二选一。
- 本地文件会生成框架附件，网页始终同步；其余对话源根据当前广播/智能模式接收。不直接依赖 QQ，不改动当前对话源。
- message_sources 查看来源、可用状态、能力和当前目标。来源不支持某种消息类型时，不能声称它已收到。
- 内置会话端点 messaging.endpoint 固定可信、同步工具调用且不参与降级候选。未连接表示没有持续客户端，单次询问仍可在本轮临时通道接收回复。不要为了回复单次询问而切换来源。
- 按 message_send 的 status 和 attempts 判断实际投递，submitted 仅表示已受理。sent 表示会话源报告发送成功。降级时核对最终 source_id，web_only 只在网页可见。失败时查看 reason，不能声称已送达。
- 用 message_deliveries 查询主动消息或默认回复的投递记录。可传 response_id、source_id、status、limit、offset。partial、uncertain、pending、sending 时先查记录，不要重发。网页和过滤跳过的内容没有外部投递记录。
- 协作 Agent 返回产物路径或 URL，由主 Agent 决定发送。
