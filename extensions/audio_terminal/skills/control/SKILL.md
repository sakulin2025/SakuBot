---
name: control
description: 查询和控制 ESP32 音频终端，读取唤醒、按键、播放与连接事件。
# generated skill entries
functions: {"audio_terminal_control": {"backend": "audio_terminal_control", "timeout": 120}, "audio_terminal_devices": {"backend": "audio_terminal_devices", "timeout": 120}, "audio_terminal_events": {"backend": "audio_terminal_events", "timeout": 120}, "audio_terminal_play": {"backend": "audio_terminal_play", "timeout": 120}, "audio_terminal_status": {"backend": "audio_terminal_status", "timeout": 120}, "audio_terminal_stop": {"backend": "audio_terminal_stop", "timeout": 120}}
# end generated skill entries
---

<!-- skill-execution:start -->
## 调用方式

先阅读本技能的流程与限制，再直接使用 `skill_tool(skill="audio_terminal.control", func="函数名", args={...})`。
`skill_read` 的 `functions` 给出当前函数、参数和可用状态；本文中的原方法名对应同名技能函数。
技能函数独立于模型工具，不需要 `tool_load`，也不逐个暴露为模型工具。
结果在 `result` 中；大结果返回 `result_path`。写操作结果未知时先查状态，不自动重放。
返回与分支说明见 `references/operations.json`。确需逐步使用工具时，通过 `tool_search` 找到插件或 MCP 服务器组，再 `tool_load(type=..., id=...)` 整组加载。
<!-- skill-execution:end -->

用 audio_terminal_devices 获取真实 device_id，再调用 status、control、play、stop。
control 的 action 为 volume、wake、upload、knock、save，参数语义见工具说明。
play 接收共享工作空间内的 16kHz 单声道 PCM16 WAV，相同设备的新播放会替换旧播放。
播放请求被接受后，实际完成以 audio_terminal_events 中的 playback.completed 为准。
HTTP 超时意味着结果未知，先查询设备状态，不直接重复控制或播放。
事件为观测数据，不包含语音识别内容；断线期间不会补传。自动化由脚本触发源绑定决定。
