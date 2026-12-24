# 系统音色接口

智能体页面的“音色”标签展示手动音色和插件动态声明的音色。手动音色仅保存模型条目 ID 和供应商音色 ID；框架生成稳定的条目 ID。插件条目标注“自管理”，不允许从框架编辑或删除。

主音色是列表上的单选标记，独立保存选中的条目 ID，不创建固定音色、不改变列表顺序。更换后，所有省略音色的合成使用新选择。选中的条目不可直接删除；插件卸载会撤下声明，原选择保留为不可用，不静默换声。

## 插件声明

```python
self.manage_voices([
    {'id':'example-warm', 'name':'温暖', 'model_id':'managed-example-tts', 'voice_id':'warm'},
])
```

声明绑定插件自己管理的模型；音色 ID 全局唯一。再次调用替换本插件完整列表，传空列表撤回声明，卸载时自动清理。框架不接受克隆录音、朗读风格、音频格式或供应商专属参数。它们由插件自行存储、管理及解释。

`await self.synthesize_speech(invocation, text, voice_id="")` 的 voice_id 为框架条目 ID，省略使用主音色。插件 TTS handler 接收 `voice_id` 关键字参数，其中的值是本插件声明的供应商音色 ID。手动绑定同样只传递模型和供应商音色 ID，标准协议沿用模型上的其他语音设置。

## Agent 工具与管理接口

- `speech_voices()` 返回 `{items, main_voice_id}`。每项包含 id、name、model_id、voice_id、managed_by、is_main、available、reason。
- `speech_synthesize(text, voice_id=...)` 显式选择框架条目；省略使用本轮选择或主音色。
- `speech_config(kind="tts", action="set", voice_id=...)` 选择本轮音色；reset 清除本轮选择。ASR 继续使用 model_id。
- GET/POST `/api/speech/voices` 查询列表或新增手动条目；PUT/DELETE `/api/speech/voices/{id}` 修改或删除手动条目。写入体仅 `{model_id, voice_id}`。
- PUT `/api/speech/main-voice` 接收 `{voice_id}` 选择框架条目。所有管理端写操作经过认证及配置锁。

MiMo 的音色列表、克隆样本和合成参数保存在 MiMo 插件配置中，通过插件自己的管理页面和工具维护；框架只接收声明。升级时上一版通用配置迁回所属插件，旧记录作为迁移来源保留。旧 ID 可作为普通条目 ID 保留，不再具有固定主音色语义。

SUB/WAVE 的 subwave_radio/subwave_pool 使用框架条目 ID。省略使用当前主音色，上传已有音频时不传音色。明确修改音色触发重新合成；既有准备记录继续复用已生成的音频，修改音色需要新 operation_id。
