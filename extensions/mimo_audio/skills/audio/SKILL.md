---
name: mimo-audio
description: 使用 MiMo 转写、管理插件音色配置和克隆样本时查阅。
# generated skill entries
functions: {"mimo_audio_config": {"backend": "mimo_audio_config", "timeout": 120}, "mimo_audio_voice": {"backend": "mimo_audio_voice", "timeout": 120}}
# end generated skill entries
---

<!-- skill-execution:start -->
## 调用方式

先阅读本技能的流程与限制，再直接使用 `skill_tool(skill="mimo_audio.audio", func="函数名", args={...})`。
`skill_read` 的 `functions` 给出当前函数、参数和可用状态；本文中的原方法名对应同名技能函数。
技能函数独立于模型工具，不需要 `tool_load`，也不逐个暴露为模型工具。
结果在 `result` 中；大结果返回 `result_path`。写操作结果未知时先查状态，不自动重放。
返回与分支说明见 `references/operations.json`。确需逐步使用工具时，通过 `tool_search` 找到插件或 MCP 服务器组，再 `tool_load(type=..., id=...)` 整组加载。
<!-- skill-execution:end -->

先用 `speech_voices()` 查询框架音色列表和 main_voice_id。`speech_synthesize(text, voice_id=...)` 选择框架条目；省略使用本轮选择或当前主音色。MiMo 声明的条目在框架中标注自管理，仅由 MiMo 插件维护。

`mimo_audio_config(kind="tts", action="list")` 查询插件自己的音色配置。create 创建（需 name），get/set/delete 需 profile_id。可配置 voice（预设音色）、voice_id（克隆样本）、instruction、format、tts_model、clone_model。创建或修改后动态更新框架声明。主音色选择在框架完成；此工具不切换主音色。

`mimo_audio_voice(action="create", name=..., audio=...)` 保存工作空间或附件中的 WAV/MP3 克隆样本。创建后用 mimo_audio_config 的 create/set 引用返回的样本 ID。list 列出样本，delete 删除未被配置引用的样本。使用有权复用的录音；合成时样本由插件提交给供应商。

`mimo_audio_config(kind="asr", action="set", language="auto")` 设置本轮识别语言，reset 清除覆盖；ASR 仍通过 speech_models/speech_config 选择模型，通过 speech_transcribe 转写。
