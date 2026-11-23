---
name: MiMo 音频
description: 使用 MiMo 转写、调整朗读风格、配置预设音色或克隆音色时查阅。
---
# MiMo 音频

用 `speech_models()` 查询当前的模型条目。每种能力只有一个可用模型时可以直接执行；有多个时，用 `speech_config` 把对应能力设为 `managed_by` 为 `mimo_audio` 的条目。

- `mimo_audio_config(kind="tts")` 查询当前生效的设置。`set` 传 `voice`（例如 `冰糖`）或 `voice_id` 时，将音色保存为当前 Agent 的默认音色。只想在本轮换声时，同次传 `temporary=true`。`instruction` 和 `format` 只影响本轮。
- `reset` 恢复插件默认音色及本轮参数。传 `temporary=true` 时只清除本轮覆盖，恢复该 Agent 保存的音色。
- 识别时可用 `mimo_audio_config(kind="asr", action="set", language="zh")`。支持 `auto`、`zh`、`en`，执行仍用 `speech_transcribe(audio=...)`。
- 供应商和模型 ID 在插件设置里管理。每轮的参数覆盖只作用于选中 MiMo 模型后的调用。
- 面板、模型库试听和 Agent 调用使用同一套音色解析：是否使用已保存音色只看所属 Agent，不看调用来源。

## 音色克隆

`mimo_audio_voice` 将本地工作空间或附件中的 WAV / MP3 保存为私有参考音色。使用你有权复用的录音。创建仅保存样本；每次使用克隆音色合成，插件才把样本和朗读正文一起提交给已配置的 MiMo 供应商。供应商要求 Base64 参考音频不超过 10 MB。

```python
voice = await tools["mimo_audio_voice"](action="create", name="旁白", audio="recordings/narrator.wav")
await tools["mimo_audio_config"](kind="tts", action="set", voice_id=voice["id"], instruction="自然地朗读")
result = await tools["speech_synthesize"](text="欢迎收听今天的简报。")
```

选中参考音色后，插件自动调用克隆模型；框架模型库仍使用同一个 TTS 条目。样本和默认音色选择都会保留，后续直接调用 `speech_synthesize` 即可。`mimo_audio_config(kind="tts", action="set", voice_id="")` 切回插件预设，也可以传 `voice` 选另一个预设。用 `mimo_audio_voice(action="delete", voice_id=...)` 删除音色；若删除的是当前默认克隆音色，会恢复插件预设。
