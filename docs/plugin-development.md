# SakuBot 插件开发文档

适用版本：1.14.0。本文按当前代码编写；尚未实现的能力列在最后，不作为可用接口。

## 技能函数与工具组

业务功能优先通过独立技能函数提供：`skill_search → skill_read → skill_tool(skill,func,args)`。技能函数直接调用后端，不要求 tool_load，也不分别暴露给模型。需要了解当前工具参数时，由 tool_search 搜索插件或 MCP 服务器，再用 tool_load(type,id,lifetime='wake') 按组提供后续请求的定义。lifetime 支持 wake、30m、1h、2h、today（下一次系统当地时间零点），仅控制定义注入的期限；已知已注册工具的名称和参数时可直接调用，不因未加载、未出现在当前请求或呈现到期而拒绝。调用始终受当前注册、参数、权限与可用状态约束。

新插件推荐 `self.skill_function(handler, skill='技能目录', name='函数名', tool_exposure=None)`，在 SKILL.md 的 functions 中声明 backend。显式 Schema 使用 `self.skill_handler(...)`。显式 tool_exposure='internal' 可保留旧自动化程序兼容方法；需要同时提供模型工具时设 deferred，按插件整组加载。少量基础入口可用 core。

展示方式 exposure 与调用范围 audience 相互独立。audience 默认 all（通用），main 为主智能体专属；模型工具和原生技能使用同一授权策略，均受插件可见性约束。专属功能仅接受主智能体或获允许主副本的直接模型调用，第三方插件、自动化脚本与技能文件脚本不能通过转调继承主权限。`Plugin.call_tool` 以 origin=plugin 调用通用工具，不冒充控制台。自动化创建、修改、绑定继续为通用能力。

完整原生注册示例、技能自带 Python 函数、参数和权限契约见 [工具组与技能函数](skill-execution.md)。下面的最小工具示例仍用于确需逐步交互的模型工具；不要用逐工具转发脚本代替技能函数。

memory_search、memory_write、tool_search、tool_load 和 mcp_tools 兼容入口属于主智能体专属。插件智能体不能搜索、写入长期记忆，也不自动召回；其可见通用工具自动提供。skill_search/read/read_file/tool 保持通用。

## 1. 安装位置与当前实现

主智能体可调用 `system_plugins(action="create", path="/share/plugins/demo")` 从已有源码目录创建第三方插件。目录须位于持久挂载的 `/share` 或 `/data/workspace` 下，根目录包含 `plugin.json` 和 `__init__.py`。系统读取清单的短 ID，拒绝同名覆盖，编译页面、安装依赖并默认启用插件。传 `enabled=false` 可初始禁用。两种方式均自动开启开发状态并绑定该目录。任务在本轮结束后执行，通过 `system_operations` 确认结果。后续修改源码后使用 `dev_apply`。

清单和插件类的 `name` 使用短 ID，例如 `weather`。市场通过 `source_id` 和 `package_id`（如 `weather@alice`）确定发行包。新安装和首次预装使用短 ID，同一实例只能安装一个相同短 ID 的插件。旧安装可能仍使用 `weather@alice` 作为运行时 ID。转换来源、编译、更新和重启均保留运行时 ID、配置、数据、授权和绑定。

声明资源时只写局部 ID。框架根据当前安装补全前缀。下面的事件声明与 API 使用同一个事件源。

```python
self.trigger_source("webhook.*", "收到回调")
self.manage_apis([{
    "id": "inbox", "name": "收件箱", "mode": "event",
    "path": "inbox", "methods": ["POST"], "source": "webhook.inbox",
    "aliases": [self.hook_path("inbox")],
}])
```

| 用途 | 写法 |
| --- | --- |
| 声明和触发事件 | `self.trigger_source("updated", "更新")`、`await self.emit_trigger("updated", data)` |
| 返回完整事件源或会话源供绑定 | `self.event_source("webhook.inbox")` |
| 获取端点、工作区或 MCP 的完整 ID | `self.resource_id("inbox")` |
| 生成回调路径 | `self.hook_path("inbox")` |
| 读写状态和文件 | `self.state.get("settings")`、`self.state.set("settings", data)`、`self.data_dir` |
| 前端调用插件接口 | `usePluginHost().api(...)`，需要运行时 ID 时取 `host.context()!.plugin` |

在插件的 SKILL.md、技能参考文件、tool_documentation.json、工具描述和事件的 `id_description` 中使用 `{{plugin_id}}` 引用运行时 ID。例如 `skill_tool(skill="{{plugin_id}}.usage", ...)`。框架在读取或注册时替换该标记。Python 参数和业务数据不执行模板替换。脚本绑定优先使用接口返回的完整 `source`，工具函数名仍全局唯一。

部署目录 `~/ContainerService/napcat/data/sakubot` 挂载为容器 `/data`，与 `~/KeepCoding/sakubot` 源码分离。下文 `data/` 均指此运行数据目录。外部插件从 `/data/plugins` 读取，支持两种形式：

```text
data/
├── config.json
├── sakubot.sqlite3
└── plugins/
    ├── hello.py                 # 单文件插件
    ├── hello.json               # 单文件插件的可选清单
    └── notebook/                # 包形式插件
        ├── __init__.py          # 必须导出 Extension
        ├── plugin.json          # 可选清单
        └── web/
            └── dist/           # 已构建的页面
                ├── index.html
                └── assets/
```

`plugins` 目录可以手动创建。文件放入后刷新插件管理页，在列表中启用；放入目录不会自行启用。插件启用状态保存到 `config.json`，重启后恢复选中的插件。

绑定目录必须是插件根目录：

```text
plugin-repo/
├── plugin.json              # 清单，name/version 等
├── __init__.py              # 必须导出 Extension
├── requirements.txt         # 可选，仅 PyPI 包名与版本/环境条件
├── skills/                  # 可选
└── web/
    ├── index.html           # 页面源码入口（安装时由内置 SDK 构建）
    ├── src/
    └── dist/index.html      # 或仅提供预构建页面
```

- `plugin.json` 的 `name` 必须匹配 ID 规则且不与系统能力、内置、保留别名或已移除插件冲突；`version` 若提供须为 SemVer；可用 `requires.sakubot` 声明兼容版本范围（框架使用 `MAJOR.MINOR.PATCH`：MAJOR 为大版本或不兼容变更，MINOR 为功能更新或插件 API 更新，PATCH 为 bug 修复、前端更新及不影响 API 的更新；插件可按需声明如 `">=1.0.0"`）。
- `requirements.txt` 仅允许 PyPI 包名与版本/环境条件，禁止 URL、VCS、本地路径和 `-e`；可用 extras（如 `httpx2[socks]`）。编译应用和市场更新、ZIP 导入自动解析并安装 wheel。禁用保留依赖，删除插件后清理不再需要的托管包。详见[依赖管理](system-and-extensions.md#python-依赖管理)。
- 安装/更新忽略 `.git`、`node_modules`、`.venv`、`__pycache__`、`.env` 等，拒绝符号链接、越界子目录、超限体积/文件数，不运行 `setup.py`、仓库安装脚本或 `npm install`。
- 更新只替换程序目录，保留 `plugin_data` 与 KV 业务数据。

插件短 ID 必须匹配 `[a-z][a-z0-9_]{0,40}`，例如 `notebook`。新建本地插件的文件名或目录名应与短 ID 一致。不要同时放置同名文件和包，也不要与内置插件重名；内置实现优先加载。

内置插件位于镜像 `/app/sakubot/plugins`，源码位于 `sakubot/plugins`。它们通过相同的 `Plugin`、工具、Agent、页面和事件接口注册，并未复制到 `/data/plugins`。替换镜像不会删除外部插件文件。

## 2. 最小可用插件

在 `data/plugins/hello.py` 写入：

```python
from sakubot.plugin import Plugin, object_schema, text


class Extension(Plugin):
    name = "hello"

    def setup(self):
        self.tool(
            "hello_greet",
            "向指定名字问好。",
            object_schema({"name": text("对方的名字")}, ("name",)),
            self.greet,
        )

    async def greet(self, invocation, arguments):
        return {"greeting": "你好，" + arguments["name"]}
```

可选的 `data/plugins/hello.json`：

```json
{"name": "hello", "label": "问好", "icon": "plugins"}
```

启用后，在“可用函数”中选择相应 Agent，可以看到函数及来源插件。人格必须允许看见这个插件，模型也必须启用工具使用能力，Agent 才能发现并按插件整组加载该工具；exposure="core" 默认常驻。技能函数直接 skill_tool 调用，与工具组加载无关。

清单中的 `name` 用于校验短 ID，`label` 和 `icon` 用于展示。包形式插件支持自定义图片图标：在插件根目录放置 `icon.svg`、`icon.png`、`icon.webp`、`icon.jpeg` 或 `icon.jpg`，或在 `plugin.json` 中通过 `icon_file` 指定非 `web/` 下的相对路径（≤ 64 KiB，校验文件头魔数，`.svg` 强制通过静态白名单审查并以沙箱响应头下发）；建议同时保留 `icon` 内置图标名作为回退与旧版兼容。当前没有依赖、版本或配置表单清单协议。Skill 的独立目录和注册接口见下文。

图标在插件卡片、市场详情和菜单中使用同一圆角比例。PNG、JPEG、WebP 居中裁切铺满，SVG 保持比例并在四周各留 16% 空间。默认使用浅主题色背景。

- 原色图标可以在 `plugin.json` 中设置 `"icon_background": "#19345C"`，支持 `#RGB` 和 `#RRGGBB`。
- 透明底的单色 SVG 可设置 `"icon_monochrome": true`，按图形的不透明度使用当前主题主色，保留描边和镂空。请移除 SVG 中的实色底板。此模式不能同时设置 `icon_background`。


## 3. 生命周期

| 方法 | 调用时机 | 用途 |
| --- | --- | --- |
| `setup(self)` | 启用时，同步执行 | 注册工具、Agent、页面和 API |
| `async start(self)` | 事件源启动后，或运行期间启用插件时 | 启动轮询、订阅和外部连接 |
| `async stop(self)` | 停用、重载、关闭时 | 关闭插件自己的连接与资源 |
| `background(coroutine)` | 插件自行调用 | 创建由插件生命周期管理的后台任务 |

```python
import asyncio

# 以下方法放入 Extension 类。
async def start(self):
    self.background(self.poll())

async def poll(self):
    while True:
        # 在这里读取外部设备状态。
        await asyncio.sleep(300)

async def stop(self):
    await super().stop()
    # 再关闭插件自己的 HTTP/SSH 等客户端。
```

框架会在卸载时撤销插件的页面、路由、API、工具与 Agent 声明，解绑消息订阅，并取消登记的执行任务。覆盖 `stop()` 时应调用父类方法，让 `background()` 创建的任务被取消并等待结束。不要吞掉 `asyncio.CancelledError`。

`setup()` 不适合网络请求或长任务；异步初始化放在 `start()`。启动尚未完成时，工具应自行返回明确的未就绪错误。

## 4. 工具函数与调用信息

```python
self.tool(name, description, parameters, handler, exposure="deferred")
```

- `name`：全局唯一，匹配 `[A-Za-z0-9_-]{1,64}`。建议以插件 ID 为前缀。
- `description`：给模型看的功能和参数语义，可以包含自然语言使用场景。
- `parameters`：JSON Schema；框架在调用前校验参数。
- `handler`：`async def handler(invocation, arguments)`，返回可 JSON 序列化的数据。

`object_schema(properties, required=())` 创建不接受额外字段的对象 Schema；`text(description="")` 创建字符串 Schema。可预期的输入错误用 `ValueError("具体原因")` 返回给模型。工具调用的参数、结果和状态会被框架追踪，避免把密钥放入返回值或日志。

| `Invocation` 字段 | 含义 |
| --- | --- |
| `run_id` | 本次运行 ID |
| `agent_id` | `main`、`插件ID:本地AgentID` 或临时副本 `fork:<随机>` |
| `target` | 事件目标，例如 `private:12345`、`group:12345` |
| `actor` | 事件发起人的 ID，可能为空 |
| `task_id` | 任务 ID，没有时为空 |
| `call_id` | 模型生成的本次工具调用 ID |
| `persona_id` / `model_id` | 运行使用的人格、模型 ID |
| `origin` | 模型调用为 `agent`，插件页面调用为 `dashboard` |
| `metadata` | 运行元数据；协作运行可用 `metadata["data"]` 存放本次结果 |
| `instance` / `control` | 框架提供的运行实例和暂停控制信息；由框架管理 |

函数没有管理员、群聊或协作 Agent 权限层。模型侧可见性按人格的 `visible_plugins` 筛选：`null` 为全部，`[]` 为无插件，其余为插件 ID 列表。页面通过 `call_tool()` 调用时不受人格可见性筛选，但仍有参数校验和追踪。

### 插件管理的模型

插件可在 `setup` 中调用 `self.manage_models(entries, asr=handler, tts=handler)`，并在设置更新后调用同一方法替换自己的条目。`entries` 是 `sakubot.config.ModelConfig` 列表。使用稳定、全局唯一的条目 ID，例如 `managed-example-asr`，并引用框架中已有的 `provider_id`。插件停用时框架撤下这些条目；模型库只供查看和试用。不要把 API Key 写进模型条目。

```python
from sakubot.config import ModelConfig

self.manage_models([
    ModelConfig(id="managed-example-asr", provider_id=provider_id, model_id="speech-recognition",
                capabilities={"text": False, "tools": False, "asr": True}, speech={"api": "plugin"}),
], asr=self.transcribe)
```

自定义语音协议由插件的异步处理函数实现。合成接收 `(invocation, provider, model, text)`，返回 `{"audio": bytes, "format": "wav" 或 "mp3", "model": 上游模型 ID}`。转写接收 `(invocation, provider, model, audio, filename)`，返回 `{"text": 识别正文, "model": 上游模型 ID}`。`provider` 已包含框架管理的连接设置。自定义协议使用 `speech.api="plugin"`，框架授权后调用处理函数。

需要用系统默认 TTS 合成文字的插件可调用 `await self.synthesize_speech(invocation, text)`，返回 `audio` 字节、`format` 和 `model`。框架使用模型库保存的默认 TTS，执行当前调用的授权与模型检查。未指定默认且只有一个可用 TTS 时自动使用它。此接口适合插件直接使用合成结果，例如上传给电台或交给设备播放。

框架工具 `speech_config` 只选模型。插件用自己的工具管理音色、语言和协议扩展。需要在本轮多个工具之间传递配置时，可使用 `invocation.metadata.setdefault("_tool_context", {}).setdefault(self.id, {})`。只在其中保存 JSON 数据；主对话的模型重试和同一脚本后续调用会继续使用这份配置。插件设置中可通过 `{"type":"select","options_source":"model_providers"}` 提供框架供应商选项。插件根据自己的协议校验所选供应商。

## 5. 事件：记录、唤醒、通知

```python
await self.emit("context", "设备刚刚上线")
await self.emit("wake", "设备离线，请判断是否需要告知主人", uid="offline:device1:42")
await self.emit("notify", "备份完成", include_context=True)
```

| 类型 | 行为 |
| --- | --- |
| `context` | 记录上下文，不触发模型 |
| `wake` | 加入主 Agent 队列，由主 Agent 处理 |
| `notify` | 排队发送固定文字；不调用模型，可选加入上下文 |

`emit(kind, content, **kwargs)` 支持：

| 参数 | 默认值 / 含义 |
| --- | --- |
| `target` | 空、`owner` 或 `main` 时使用主上下文；也可指定 `private:QQ号`、`group:群号` |
| `actor` / `label` | 发起人 ID / 展示名称 |
| `meta` | JSON 可序列化元数据 |
| `uid` | 事件唯一 ID；同一个来源事件用稳定 ID 去重，不同事件必须不同 |
| `priority` | 默认 20；较大的值先处理 |
| `expires` | 默认 0；事件过期的 Unix 时间戳，非持续秒数 |
| `include_context` | 默认 `False`；用于 `notify` 成功投递后的上下文记录 |

事件目标不会创建另一个主 Agent 上下文。主 Agent 仍然只有一份主上下文，网页与 QQ 共用；发往其他会话的事件需要在正文和元数据中带上必要来源信息。主 Agent 关闭时 `wake` 不会执行，插件和协作 Agent 可继续运行。

## 6. 声明与复用 Agent

```python
# setup 中声明并获取实例。
self.agent("analyst", "分析员", "分析设备状态")
agent = self.get_agent("analyst")
agent.on("completed", self.on_completed)

# 异步处理函数中调用。
result = await agent.wake(
    "分析这份记录",
    context="记录正文",
    instructions="输出结论和依据",
    invocation=invocation,
    timeout=300,
)
```

每个声明是一个单例，完整 ID 为 `插件ID:analyst`。同一插件反复 `get_agent()` 获得同一句柄；不同插件持有各自受生命周期管理的句柄，但指向同一声明实例。同一实例的任务串行，不同实例按全局并发设置并行。

普通人格、模型按“Agent 管理中的指定值 → 插件声明默认值 → 全局默认值”解析。插件可在声明时提供 `persona_id`、`model_id`。自管理人格单独通过实例方法设置，核心没有人格覆盖入口；模型覆盖仍适用。

### 动态声明

```python
self.set_agents([
    {"id": "analyst", "name": "分析员", "description": "分析设备状态"},
    {"id": "writer", "name": "整理员", "description": "整理报告"},
])
self.remove_agent("writer")
```

`set_agents()` 替换当前插件的完整声明列表。保留的 ID 继续使用原单例；被移除的声明终止运行并使旧句柄失效。新增、编辑、删除可以在运行期间调用，管理页面会同步声明列表。

### 实例接口

| 接口 | 行为 |
| --- | --- |
| `agent.id` | 完整声明 ID |
| `agent.instance_id` | 当前实例标识；重置不会改变，卸载后重新加载会改变 |
| `agent.tool(name, description, parameters, handler)` | 为这个实例添加临时工具；同一插件再次注册同名工具会更新 |
| `agent.with_tool_loading(mode='deferred')` | 对具有主专属资格的实例，deferred 按组手动加载、eager 自动提供工具；插件智能体及关闭专属权限的主副本一律自动提供可见通用工具，不创建加载租约 |
| `agent.inject(content, role="user", temporary=False)` | 暂存下一次调用的上下文；temporary=True 仅该次 wake 有效，不保存为历史或摘要；role 只支持 user / assistant |
| `agent.on(event, callback)` | 注册同步或异步回调，返回解绑函数 |
| `agent.wake(goal, ...)` | 立即返回可等待的 asyncio Task |
| `agent.clear_context()` | 空闲时清除历史和待注入内容 |
| `await agent.reset()` | 中断当前及排队运行并清空上下文 |
| `await agent.wait_for(future, invocation=inv)` | 在当前协作运行中等待外部结果 |

`wake()` 还支持 `persist=True`、`run_id`、`target`、`metadata`、`temporary_context=""`、`wake_details=""` 和 `message_tail=None`。框架将 `instructions` 作为靠近任务的本轮用户要求。固定的第一条系统消息由框架根据人格和职责组装。同一 Agent 或其正在等待的上级 Agent 可以排入后续唤醒，当前执行结束后才能等待结果。临时上下文只参与该次 wake 内的模型请求，留在本次追踪记录中，下一次 wake 的历史及压缩摘要不包含它。结果包含 `run_id`、`agent_id`、`instance_id`、`result`、`usage`、`data`。`metadata` 的副本成为 `invocation.metadata["data"]`，工具可更新它，结果通过 `data` 返回。

主 Agent 的 `wake` 分开指定合并范围和插入时机。默认 `merge="isolated", insertion="queue"` 独立排队。`same_source` 允许同源合并，`any` 允许双方都同意时切换来源，`correlated` 还要求相同的事件来源、发起者和非空 `group`。每个任务保留独立事件标识，关联组可使用发起任务的运行 ID。例如 `await self.emit("wake", "任务结束", uid="task:"+task_id, merge="correlated", group=origin_run_id, insertion="boundary", meta={"task_id": task_id})`。

`queue` 只在启动时参与合并，`boundary` 还允许在运行中的安全点加入，省略合并策略时默认同源。整批工具结果齐全后才能插入消息。已排队的兼容事件按到达顺序处理，无需等待固定时间。每条事件保留原始记录和上下文。固定回复目标、临时唤醒和失败重试独立运行，投递开关不一致的事件分开处理。

每个吸收批次合并做一次 `recall_for_wake` 检索，首次包含启动消息和已排队消息，后续只检索新增消息。查询按事件顺序仅拼接原始正文，不加入消息包装、时间、会话资料、附加资料或注入上下文；独立唤醒的查询仅使用原始 `goal`。检索资料在本轮临时生效。准备期间到达的消息再次收集处理，之后构建模型请求。启动/完成生命周期、人格、模型、工具和报告设置仍属于整轮，不逐消息重建；主对话响应路由沿用原规则。

消息原始事件和 ID 保留；网页的 `wake_stage` 区分排队/待吸收、已合并但未提交、已提交模型、完成和中断。`wake_submitted` 在模型请求准备发送时持久化：提交后失败或取消不自动重放，尚未提交的消息保留待处理。准备失败不会反复重试同一批；新唤醒或显式重启后再处理。临时注入不写入正常历史和压缩摘要，仍可在该次 API 请求追踪中查看。单次模型提醒 `invocation.inject_temporary()` 仍只用于下一次请求。

唤醒详情默认展示原始消息、实际消息和临时注入。实际消息直接来自首次包含该唤醒的请求，保留框架包装后的消息资料、时间、会话信息与附加资料；不会根据当前模板重新生成。精简接口为 `GET /api/runs/{identifier}/wake-detail`，普通事件可传 `event_id`，独立 Agent 运行省略。响应包含状态、错误、请求轮次及带原始位置和来源的消息列表，不返回整份追踪或工具调用记录；点击“高级详情”后才加载现有完整运行接口。尚无请求记录或缺少来源信息时，界面明确显示对应状态。

协作 Agent 的 `next_boundary` 仍合并到当前实例运行；调用方等待该运行结果并获得 `absorbed=True`、`insertion_id`。其 Task 和 Future 不跨重启恢复。主对话默认插入模式在运行设置配置，插件 wake 默认仍为 `queue`。

`persist=True` 会读取并保存成功运行的历史；`persist=False` 不读写历史，适合判断、总结。历史保存在 SQLite，跨容器重建保留；运行中的 Python Task、Future 和回调不能跨重启恢复。工具和回调需要每次加载时注册。

同一插件在 `wake()` 前暂存的注入内容会在调用时取走，归属该次排队任务。并发派发时优先用 `wake(context=...)`，避免多个调用方先后 `inject()` 混用资料。

清空与重置只支持非主 Agent。两者都保留工具、回调和配置，重置也保留原句柄；不能在 Agent 自己的工具或回调里等待重置自身。插件另提供 `clear_agent_context(id)` 和 `await reset_agent(id)` 快捷接口。

撤销声明、停用或卸载插件后，相关旧句柄再操作会抛出 `AgentInvalidatedError`。取消和重置不会撤销已经发生的外部操作。

`get_agent("main").wake(...)` 只是提交主队列事件，返回提交结果，不等待主 Agent 完成；不要把它当作同步主 Agent RPC。

### 临时副本 virtual_wake

`await self.virtual_wake(goal, *, agent="main", temporary_context="", timeout=600, visible=False)` 创建目标 Agent 的一次性临时副本并等待其完成，返回与 `wake()` 相同的结果结构，运行结束（含失败、取消）后副本自动销毁。

- 副本 ID 为 `fork:<随机>`，名称、人格、模型、可见插件与权限和原身一致；主 Agent 副本按主上下文同一套重建逻辑做快照（摘要 + 历史 + 插件状态资料），前缀与原身一致，可命中提示缓存。非主 Agent 副本复制声明实例的历史快照。
- 副本不写回原身历史，不更新主摘要，不吸收主队列消息，不向会话自动投递结果，也不参与主对话流式输出；需要对外发送时显式使用消息工具。`context_archive` 查询自动映射到原身归档。
- 副本运行占用全局并发槽。副本只通过代码创建、唤醒和销毁，控制台不提供相关操作或 HTTP 路由，智能体管理列表仅显示持久智能体；运行记录仍可查看。visible 参数保留兼容，但不再控制管理页展示。
- 系统设置 main_fork_tools_enabled（默认 true）控制主副本使用专属工具的资格，普通智能体副本不获得此资格。保存关闭后立即拒绝后续专属调用，不中断已开始的调用；重新开启仅对新的唤醒轮生效。参数校验、来源信任等业务前提继续生效，副本会话历史不会写回主会话。
- 不能创建副本的副本；插件卸载时其名下副本一并清理。适合后台自主活动、并行子任务等不希望污染主会话历史的场景。

### 生命周期回调

主会话也使用同一内部监听接口：`main = self.get_agent('main')`，通过 `main.on('started', callback)` 和 `main.on('finished', callback)` 订阅。同步和异步回调均可使用，返回的解绑函数可重复调用，插件卸载自动移除监听。`started` 在实际主运行初始化后、异步处理开始前触发；此时 invocation 的模型快照可能尚未准备。`finished` 在最终回复投递、历史保存、已有成功/失败回调和终态收尾之后触发，主会话运行占用已释放。每个实际运行只触发一次，模型请求结束、工具轮次结束和同轮吸收新消息不表示主会话结束。

两类事件都包含 `agent_id`、`run_id`、`started_at`、`invocation`；`finished` 另有 `finished_at`（Unix 秒）、`status`（`done` / `failed` / `interrupted`）、`error`。非主 Agent 也提供 `finished`，临时副本在通知后销毁；原有 `completed`、`failed`、`cancelled` 保持各自语义。回调应快速返回，不要在其中等待目标 Agent 再次完成运行。

需要在插件重载后读取当前状态时，使用 `self.runtime.main_activity.snapshot()`：`active_run_id`、`started_at`、`last_run_id`、`finished_at`、`status`、`revision`。它只记录真实主会话，排除副本、其他 Agent 和上下文压缩维护；成功、失败和中断均从整轮收尾时重新计时。该状态与闲时压缩期限跨重启保存，运行时状态接口同时提供 `main_activity` 和 `idle_compression` 投影。

新增 `agent.on("messages_absorbed", callback)`；payload 包含 `run_id`、`events`（本批原始事件副本）和 `invocation`。该回调仅表示合入当前运行，不会额外触发 started/completed。插件也可实现 `async def on_messages_absorbed(self, invocation, events)`，仅对当前人格可见的已启用插件调用；每个回调获得独立副本，修改不会改变队列。`invocation.metadata["wake_events"]` 保留本轮启动和吸收的全部事件，便于整轮完成后统一处理。回调失败写入日志，不应自行唤醒主 Agent 形成循环。尚未提交消息恢复后可能再次触发回调，涉及外部副作用时应按事件 ID 做幂等处理。

网页 `POST /api/chat/stop` 接收 `{"run_id":"当前运行 ID"}`，仅停止匹配的当前主运行，保留启用状态及待处理队列；过期 ID 不影响后来运行。网络请求或工具等待会收到取消，已经在远端执行的操作可能继续，结果按未知处理。此操作不是发送一条聊天指令。


```python
async def on_completed(self, event):
    await self.emit("wake", "分析完成：" + event["result"])
```

事件包括 `started`、`model_request`、`tool_call`、`tool_round`、`completed`、`failed`、`cancelled`、`finished`、`compressed`、`waiting`、`resumed`、`reset`。参数始终含 `agent_id`，其他字段随事件不同：

- 工具：`phase=before/after/error`，以及 `name`、`arguments/result/error`、`invocation`、`run_id`。
- 完成：`result`、`usage`、`invocation`、`run_id`；协作实例另有 `data`、`instance_id`。
- 失败或取消：`error`、`invocation`、`run_id`。
- 模型请求：`step`、`invocation`、`run_id`。
- 整轮工具结束：`tool_round` 在一次模型返回的全部工具调用（包括失败调用）处理后触发，带 `step`、`calls`、`invocation`、`run_id`；不会在每个工具之间打断本轮。

仅下一次模型请求有效的提醒使用 `event["invocation"].inject_temporary("提醒")`。每次请求前取走，不加入历史、摘要或下一次请求。可在 `tool_round` 或 `model_request` 中调用。

```python
# 仅这次 wake 有效，后续复用实例不会带上提醒。
await agent.wake("分析", temporary_context="这次只检查变化，不操作设备")

# 每轮工具结束时决定要给下一次模型请求的提醒。
agent.on("tool_round", lambda event: event["invocation"].inject_temporary("判断是否需要更新进度"))
```

### 唤醒正文与尾随分类

`goal` 或 `emit("wake", content)` 是消息正文。每条持久唤醒在正文后显示事件 ID 与系统当地时间，包含星期和时段。直接运行的 Agent 显示时间且使用真实可查的资料，无需制造事件 ID。

`message_tail` 可选，使用[消息尾随分类](message-tail.md)的分类和字段列表。框架自动提供 `<info>` 时间；会话、发送者等资料放入 `<source>`，按同一 Agent 紧邻上一条业务消息的完整快照逐字段比较。未变化字段或整类省略；缺失直接省略、再次出现发送。事件 ID 保留在内部记录和查询中，不写入尾随正文。`wake_details` 保留为 `source.details` 单一自然语言字段，不解析文本结构。外部原始资源、观测载荷、内部定位 ID 等保存在 `metadata` 中，主智能体可通过 `wake_event_info` 查询本轮事件和已吸收消息。上下文和工具使用要求仍可通过 `temporary_context` 显式传递。

```python
await self.emit("wake", "请判断是否需要提醒主用户换电池。",
    wake_details="实验室温度计提示电池电量不足。",
    meta={"sensor_id": sensor_id})
```

### 取消排队 wake

```python
queued = await self.emit("wake", "任务完成", uid="result:" + task_id,
    temporary_context="仅本轮参考这条提醒")
# 可传 emit 返回的整数 id，或唯一字符串 uid。
state = self.cancel_wake(queued["id"])
# state: {id, uid, cancelled, status}
```

`cancel_wake` 只取消状态为 pending 的 wake；运行中、已完成或重复取消时返回 `cancelled=False` 及当前状态，不中断 Agent。不存在时 status=missing。取消后的事件不参与后续上下文。管理接口 `POST /api/events/{id}/cancel` 使用同一实现；`POST /api/events` 的唤醒事件支持 `message_tail`、`wake_details` 与 `temporary_context`。

- 暂停或恢复：`invocation`、`run_id`。
- 重置：`instance_id`。

回调异常会记录到 `agent.callback.failed`；回调不应长期阻塞。回调中的失败不会成为原任务的自动重试指令。

## 7. 待确认与暂停恢复

插件需要暂停自己的 Agent 时，可以用 `await agent.wait_for(future, invocation=inv)`。答复处理函数提交结果后调用 `future.set_result(...)`，原工具调用继续执行。

等待期间暂停执行超时，释放全局并发名额；同一单例的串行锁仍被占用，后续任务继续排队。计时在重新获取执行名额后恢复。插件自身持有的资源锁不会被框架自动释放。

通用插件需要自己维护请求 ID、Future 与答复接口，并在取消时清理。不能在主 Agent 某个工具里等待“主 Agent 下轮答复”，那会阻塞自己的事件队列。重启后原协作执行不能从 Python 栈恢复，应结束旧等待并展示中断状态。

## 8. QQ 消息

QQ 插件负责接收、处理和归档 QQ 消息，`qq_recent` 函数按会话读取归档；所有 Agent 均通过插件函数查询。图片解读模型和语音识别设置位于 QQ 插件，语音识别尚未实现。普通消息不会自动加入主上下文。外部消息回应使用 QQ 插件内部订阅，不再使用框架消息接口。

## 9. 插件状态和配置持久化

优先使用 `self.state.get/set` 自动管理插件命名空间。也可使用框架 Store 的 JSON KV，手动访问时键必须带插件前缀：

```python
def records(self):
    return self.runtime.store.kv_get(self.id + ":records", [])

def save_records(self, records):
    self.runtime.store.kv_set(self.id + ":records", records)
```

较大文件存入 `self.data_dir`。容器内镜像目录不可作为持久化位置。

不需要修改框架 Settings 才能增加插件配置：可用 KV 保存并通过插件 API 与页面编辑。插件额外使用的 Python 包请声明在包根目录的 `requirements.txt` 中。

插件删除 API 删除插件程序文件和启用记录，不会自动清理插件在共享数据库里的 KV 或其他自建数据目录。

可选的同步 `context(self, invocation)` 能返回主 Agent 提示词中的插件上下文。它按人格可见插件筛选，整体有长度截断，应保持短小；不要返回协程或大列表。协作 Agent 的 `wake()` 不会自动调用此钩子，需要显式 `context=` 或 `inject()`。

平台插件自行归档普通外部消息，不要额外 emit context。平台通知和过程状态保留在插件状态或日志，通过查询工具按需读取。`context()`、`prompt_context()` 不应自动请求远端、注入设备目录、天气观测或后台历史；工具用法放在函数描述、插件开发文档或技能里。`emit('context', ...)` 本身就是显式写入主上下文，不能用作普通日志；`wake` 只用于用户配置的触发条件或当前任务确需处理的结果、求助。通知默认 `include_context=False`。已标记 `exclude_main` 或 `exclude_context` 的历史记录不进入主模型提示词或压缩摘要，仍可通过查询工具主动检索。

## 10. 管理 API 与可视化页面

以下示例位于 `data/plugins/notebook/__init__.py` 的类中：

```python
from pathlib import Path
from sakubot.plugin import Plugin


class Extension(Plugin):
    name = "notebook"

    def setup(self):
        self.page("manage", "记录本", Path(__file__).parent / "web" / "dist")
        self.api("records", self.list_records)
        self.api("records", self.write_records, methods=("POST",))

    async def list_records(self, request):
        return self.runtime.store.kv_get(self.id + ":records", [])

    async def write_records(self, request):
        records = await request.json()
        if not isinstance(records, list):
            raise ValueError("记录必须为列表")
        self.runtime.store.kv_set(self.id + ":records", records)
        return {"saved": True}
```

页面可通过 `self.page(..., group_id="conversation")` 或 `self.management(..., group_id="conversation")` 声明分组。内置分组 ID 为 `system`（系统功能，仅内置插件）、`conversation`（会话连接）、`smart_home`（智能家居）、`network`（网络与设备）、`media`（媒体娱乐）、`productivity`（效率工具）、`extensions`（插件，默认）。系统功能和会话连接排在其他插件分组之前；同组内使用 `order`。未声明分组的现有插件默认进入 `extensions`。管理接口 `/api/plugin-registry` 的 `page_groups` 提供分组目录。

`api(path, handler, methods=("GET",))` 支持路径参数，比如 `records/{identifier}`，在 `request.path_params` 读取。返回 JSON 可序列化值。完整地址为 `/api/extensions/notebook/records`，由框架统一检查管理令牌。需要复用已注册工具及追踪时，处理函数可用 `await self.call_tool("notebook_write", payload)`。

`page(id, title, directory, icon="plugins", order=50, aliases=())` 动态声明菜单和页面。页面 ID 匹配 `[a-z][a-z0-9_-]{0,40}`；`aliases` 是可选的绝对路由列表。每个插件最多声明一个页面；内置页面位于“系统”，第三方页面位于最下面的“插件”分区。停用时框架撤销声明，不需要在核心路由里硬编码。

### Vue 页面

`web/index.html`：

```html
<!doctype html>
<html lang="zh-CN">
  <head><meta charset="UTF-8"><title>记录本</title></head>
  <body><div id="app"></div><script type="module" src="/src/main.ts"></script></body>
</html>
```

`web/src/main.ts`：

```ts
import { mountPlugin } from '@sakubot/ui'
import App from './App.vue'
mountPlugin(App)
```

`web/src/App.vue`：

```vue
<script setup lang="ts">
import { ref, onMounted, usePluginHost, UiEmpty } from '@sakubot/ui'
const host = usePluginHost()
const rows = ref<string[]>([])
onMounted(async () => { rows.value = await host.api<string[]>('records') })
</script>

<template>
  <h1>记录本</h1>
  <ul><li v-for="(row, index) in rows" :key="index">{{ row }}</li></ul>
  <UiEmpty v-if="!rows.length" label="暂无记录" />
</template>
```

[Saku UI 组件文档](ui-components.md)记录公共组件的属性、插槽、事件及示例。所有 S 前缀组件在核心与插件页面中均已全局注册。

`@sakubot/ui` 当前是仓库内源码别名，不是可从 npm 安装的独立发布包。它提供 Vue 常用函数、`UiIcon`、`UiBadge`、`UiModal`、`UiEmpty`、`formatDate`、`parseJson` 和宿主桥接：

| 接口 | 行为 |
| --- | --- |
| `mountPlugin(App)` | 等待宿主握手再挂载到 `#app` |
| `host.api(path, body?, method?)` | 插件 API；无 body 默认 GET，有 body 默认 POST |
| `host.coreApi(path, body?, method?)` | 框架 `/api/` 接口 |
| `host.refresh()` | 请求宿主刷新配置与动态路由 |
| `host.navigate(path)` | 导航到宿主路由 |
| `host.toast(text, error=false)` | 状态通知 |
| `host.context()` | 握手后可读取插件、页面、主会话等宿主信息 |

令牌由宿主桥接注入，不应写进前端产物。页面资源当前可直接访问，管理 API 才检查令牌，因此静态文件不能包含私密配置。插件代码属于受信任本地代码，没有进程或权限沙箱。

### 外部页面构建

自动检测优先检查 `web/index.html`，再检查 `web/dist/index.html`。两者均不存在时按无页面处理，允许保留空的 `web/src`。显式指定构建方式时须提供相应入口。市场发布支持 `web.build` 为 `sdk`、`prebuilt` 或 `none`。标准页面由市场编译，自定义技术栈由作者提交 `web/dist`，无页面插件直接打包。WASM 等资源的提交要求见[市场指南](../marketplace-template/CONTRIBUTING.md)。市场安装与镜像预装使用相同的编译后 ZIP。以下本地编译行为适用于 源码开发和手动构建。

`frontend/build-plugins.mjs` 默认扫描源码 `sakubot/plugins/*/web`；可指定目录，例如 `node frontend/build-plugins.mjs extensions`，不会自动扫描 volume。手动放置或 ZIP 导入的外部插件需自行构建并带上 `web/dist`；开发目录可只提供 `web/index.html` 等页面源码，在暂存目录由运行镜像内置的 `/app/plugin-sdk/build-page.mjs` 构建，也可仅提供 `web/dist/index.html` 作为预构建页面（两者都有时从源码重建，标记 `source` 或 `prebuilt`）。服务端构建不执行 `npm install`，也不支持自定义 npm 依赖，只在安装或手动更新操作中于服务端暂存目录构建，不在后台自动重建。手动构建参考以下 Vite 配置，放到 `frontend/vite.external-plugin.config.ts`，仅作为开发示例：

```ts
import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { fileURLToPath } from 'node:url'
import { resolve } from 'node:path'

const here = fileURLToPath(new URL('.', import.meta.url))
export default defineConfig({
  root: resolve(process.env.SAKUBOT_RUNTIME_DATA || '/Users/sakulin/ContainerService/napcat/data/sakubot', 'plugins/notebook/web'),
  base: './',
  plugins: [vue()],
  resolve: {
    alias: {
      vue: resolve(here, 'node_modules/vue/dist/vue.runtime.esm-bundler.js'),
      '@sakubot/ui': resolve(here, 'src/plugin-sdk/index.ts'),
    },
  },
  build: { outDir: 'dist', emptyOutDir: true },
})
```

从 `frontend` 执行 `npx --no-install vite build --config vite.external-plugin.config.ts` 生成外部页面；构建完成后，插件后端直接提供这些文件。此命令是文档示例，本次未执行。

页面遵循当前项目约定：使用 Vue 和公共组件，弹窗通过显式按钮关闭，不允许点击遮罩或按 Esc 丢失编辑；界面使用标题、字段、状态和操作按钮，不增加描述、解释性文案。

## 11. 插件管理与诊断

| 管理接口 | 用途 |
| --- | --- |
| `GET /api/plugin-registry` | 发现内置及外部插件、已声明页面 |
| `PATCH /api/plugins/{id}`，body `{"enabled": true}` | 启用，false 停用；立即生效并持久化 |
| `POST /api/plugins/{id}/reload` | 重载已启用插件 |
| `POST /api/plugins/{id}/development/{action}` | 排队执行开发或发行操作 |
| `DELETE /api/plugins/{id}` | 停用并删除外部插件文件；内置插件不可删除 |
| `GET /api/functions?agent_id=main` | 查看 Agent 的可用函数及来源 |
| `GET /api/agents` | 查看动态 Agent 声明和有效配置 |
| `GET /api/logs?source=notebook` | 插件相关追踪日志 |
| `GET /api/tool-calls?plugin_id=notebook` | 插件工具调用记录 |

上述 `/api/` 请求需要 `Authorization: Bearer 管理令牌`。当前插件管理页提供开关和重载按钮，删除需使用 API。修改插件文件后需要重载或重启，不会自动监听文件变化。

`self.runtime.store.log("info", self.id, "notebook.saved", run_id=invocation.run_id, data={...})` 可写追踪记录。工具异常、回调失败和订阅失败也有框架日志。

外部插件重载会重新执行入口，但当前没有递归刷新已导入 Python 子模块的机制。修改包中已缓存的辅助模块时，应重启容器以确保完整加载；不要把入口重载描述为任意模块热替换。

## 12. 当前边界

已实现的是外部 Python 插件发现与加载、公共插件 API、动态工具与 Agent、预构建及 本地源码页面构建、即时启停、入口重载、外部插件删除、开发状态与市场转换，以及基于源码 PR 和版本化 ZIP 的多源插件市场（详见 [插件市场](plugin-marketplace.md)）。

以下能力尚未实现：

- 自动后台更新/启动自动更新。
- 自定义 npm 依赖安装、独立发布的 Python / npm SDK。
- 插件配置 Schema 和自动生成配置页面。
- 本地模型文件管理与统一模型目录。
- 运行任务与待确认 Future 跨进程恢复。
- 插件隔离沙箱；插件 Python 代码与框架在同一进程。

目前内置插件全部在镜像中，volume 中的 plugins 目录由框架建立，用于外部插件。开发者可按本文件创建外部插件，无需为纯 Python 插件重建镜像；需要系统库、仅发布源码的包或变更框架时仍需调整镜像。


## 工作空间与 Skill（0.10）

公共文件服务为 `self.workspace`，与文件管理页和 workspace_* 工具共用实现。文件方法：`list(path='', offset=0, limit=100, query='')`、`read(path, offset=0, limit=200)`、`document(path)`、`write(path, content, version='')`、`write_bytes(path, content, version='')`、`edit(path, old, new, version)`、`mkdir(path)`、`move(path, destination, version)`、`remove(path, version, recursive=False)`。这些方法同步执行，调用方无需另外加锁。

```python
record = self.workspace.read("notes/example.md")
self.workspace.edit("notes/example.md", "原文", "新文", record["version"])
self.skill("example", Path(__file__).parent / "skills" / "example")
self.remove_skill("example")
```

包插件 `skills/*/SKILL.md` 在加载时自动发现；显式注册优先。单文件插件可通过 self.skill 显式注册目录。插件卸载后自动撤销，重新加载会重新发现；运行中可显式增删声明。技能描述沿用人格对所属插件的可见性，独立 local 技能在 Skills 插件可见时可用。

Skills 插件的工具让模型按需读取正文与参考文件。工作空间约定、技能索引和 Skill 正文均按需读取。管理页只提供查看，没有编辑或删除接口。

SDK 新增 `host.upload(path, file)`（PUT 原始文件）与 `host.download(path, filename)`，自动带宿主管理凭据。详见 [工作空间和 Skill](workspace-skills.md)。


### 动态工作空间

本地文件区通过 `self.workspace` 访问。`await self.workspace.shell(command, cwd='', timeout=60)` 提供容器内有界前台执行，`shell_runner.submit` 提供等待和转后台。Agent 的 `workspace_shell` 在所选目标执行，底层文件服务仍使用本地共享目录。

插件在 `setup()` 和来源配置变更后调用 `self.manage_workspaces(entries)`，按插件替换整份声明。当前支持 `kind="ssh"`：

```python
self.manage_workspaces([
    {
        "id": device_id,
        "name": name,
        "description": description,
        "kind": "ssh",
        "directory": "~",
        "shell": "auto",
        "revision": device_revision,
        "open_connection": lambda: self.client.lease_device(device_id, device_revision),
    }
])
```

`id` 为插件内稳定标识，框架对外使用 `<插件 ID>:<id>`。`directory` 为起始目录，默认 `~`。`shell` 支持 `auto`、`posix` 和 `powershell`。`open_connection` 是无参数工厂，返回异步上下文管理器，进入时交付已认证的 AsyncSSH 连接，退出时释放连接。凭据及连接对象由插件保管。目录查询只返回公开元数据。

当连接目标或身份设置变更时更新 `revision`，框架会使旧选择失效并停止该来源的旧任务。只改名称和描述时可沿用原版本。`manage_workspaces([])` 撤销插件声明，插件停用或卸载时也会自动撤销。切换、命令、后台任务和停止由框架处理，插件可继续提供文件传输工具，并使用同一个公开 ID 定位设备。

### 工具在聊天中的显示

`tool()`、`function()`、`skill_handler()`、`skill_function()` 和 `agent.tool()` 都可选传入 `display=ToolDisplay(...)`。显示字段用于控制台，模型参数、实际工具 ID 和调用结果按原协议传递。

```python
from sakubot.plugin import ToolDisplay

self.function(self.scan_directory, display=ToolDisplay("获取工作目录列表"))
self.function(
    self.select_directory,
    display=ToolDisplay(
        label="切换目录",
        matched=lambda args, target: f"将目录切换到「{target['name']}」" if target else None,
    ),
)
```

`label` 是开始调用时的文案。`matched` 可为固定文字或同步函数 `(args, target) -> str | None`。框架在匹配到已授权工具并校验参数后传入参数与空的 `target`。负责查找下一级资源的工具，可在成功查找并确认权限后调用 `self.tool_matched(invocation, "select_directory", {"name": directory.name})`，让同一声明格式化已命中的目标。格式化应只读取输入，可返回空值沿用当前文案。仅传入适合在聊天中显示的字段。

命中文案在执行前保存，完成和失败状态在聊天中独立显示。可用 `icon` 指定控制台图标。省略显示声明时，聊天使用工具 ID，详情也可查看该 ID。

技能清单也可令具名入口声明可选 `label`，例如在 `SKILL.md` 的 `functions.summarize` 中配置 `label: 汇总数值`。字段适用于原生后端或技能自带脚本，最多 160 字符。

## 插件可用性（0.11）

插件可覆盖同步方法 `availability()`，返回 `{"available": bool, "reason": str}`。默认可用。注册表在生成函数列表和执行函数时实时检查；不可用时不提供函数、上下文贡献或技能索引，但保留已加载插件的页面和管理 API。管理列表区分 disabled（未启用）、enabled（已启用且可用）、unavailable（已启用但不可用）。状态变化后更新 `self.runtime.registry.revision` 让客户端刷新声明。

```python
def availability(self):
    return {"available": self.client_connected, "reason": "" if self.client_connected else "设备未连接"}
```

QQ 已采用此接口，断线时从全部 Agent 的工具列表撤下。QQ 不再是必需插件，插件无需绑定 QQ 就可启动。框架 `self.runtime.main_target()` 返回 main；默认事件目标使用该主上下文。

网页主对话 `/chat` 使用框架 Store.events，不创建独立 Agent。`self.emit` 的事件和工具过程可实时出现在网页，插件无需直接操作 WebSocket。QQ 投递与主对话保存解耦；网页在 QQ 离线或停用时仍可使用。

## 主对话源

主对话仍只有一份上下文，网页始终同步。插件可以声明多个主对话源；普通消息订阅不会自动成为主对话输入。对话源卸载时由框架撤销声明并取消其投递任务。当前选择仍被保留，卸载本身不会自动改选其他源。

```python
from sakubot.plugin import Plugin

class Extension(Plugin):
    name = 'example'

    def setup(self):
        self.conversation_source('owner', '设备终端', handlers={
            'text': self.send_text,
            'image': self.send_image,
            # 可选：video、file、audio、stream、tool、lifecycle
        }, availability=lambda: {'available': True, 'reason': ''})

    async def incoming(self, message_id, content):
        await self.receive_main('owner', content, uid=str(message_id),
                                actor='owner', label='主人')

    async def send_text(self, packet):
        await self.client.send(packet['text'])

    async def send_image(self, packet):
        await self.client.send_image(packet['url'])

    async def tool_result(self, invocation, args):
        # 已有工具处理器中输出附件；声明何种工具、是否调用由插件决定。
        response_id = await self.respond_main([
            {'type': 'text', 'text': '生成结果'},
            {'type': 'image', 'url': 'https://example.com/image.png', 'name': '结果'},
        ], invocation=invocation)
        return {'response_id': response_id, 'sent': True}
```

声明 ID 为 `<plugin_id>.<identifier>`。`receive_main()` 会以 `wake` 进入主对话，UID 在该源内去重。只应将用户希望交给主 Agent 的输入送入此接口；普通群消息由平台插件自行处理。来源下线不会阻止网页发言或主 Agent 运行。可在运行时调用 `remove_conversation_source(identifier)` 撤销本插件的单个源，重新声明即可恢复。

`receive_main(..., temporary=True)` 声明仅本次的临时唤醒：事件强制排入队列且不参与其他运行的唤醒吸收；激活后切到该源，本轮全程禁用自动降级。运行完成、失败或中断后静默恢复原响应源与 `last_wake_source` 基线，已排队的回复保留临时会话的回复位置，不产生恢复提醒，也不刷新原源的 `last_used_at`；原源已卸载时恢复为空源。若期间 Agent 通过 `message_select_source` 手动更换了响应源，则保留手动选择和本轮回复位置，但仍恢复原 `last_wake_source` 基线。

框架内置固定空壳源 `messaging.web`（显示名“网页”），由必载系统能力 `sakubot/system/messaging/__init__.py` 在 `setup()` 中声明。它始终可用、固定可信、固定同步工具事件、固定作为自动降级目标且排在所有普通降级候选之后；信任、工具同步和降级开关接口均拒绝修改它，普通插件声明接口也不能声明空壳/内置源、伪造或覆盖它，或移除它。该源不排队、不调用外部处理器、不写投递记录、不更新相似消息基线、不标记失效或触发自动降级：`publish()` 对最终内容块返回 `sent` 且实际为空操作，`deliver()` 以它为目标时直接返回。网页 `POST /api/chat` 通过 `messaging.web` 发起 `temporary=True` 临时唤醒，使网页自动输出、`message_send` 和工具过程都留在本地网页历史而不会落到此前的外部响应源；该内置网页临时唤醒不注入主会话源变更提醒。网页消息在消息接口顶层暴露稳定的 `client_id`（新消息来自事件 `meta.client_id`，旧 `web-chat:` 历史由服务端兼容提取），网页视图仅按它与本地乐观气泡对账、发送去重也不再依赖事件 UID 的来源前缀格式。

`conversation.catalog()` / `message_sources` 的每个源返回 `last_used_at`（Unix 秒，无记录时为 `null`），表示该源最近一次被选为响应源、激活主唤醒或实际投递最终内容块的时间，持久化在 `conversation.source_last_used`。旧数据从最近一次已激活主唤醒及成功投递推断；Mattermost 与 QQ 源 ID 迁移时同步映射该时间，管理端来源表显示该值。

`conversation.catalog()` / `message_sources` 的每个源还返回 `available`、`reason` 和 `fallback`：`available=false` 表示源当前不可用；`fallback=true` 表示该源可作为本轮首次投递失败后的自动降级目标。只有可信来源可作为降级目标。取消信任会暂停降级资格，重新信任后恢复原偏好。切换到有效降级目标时跳过会话源变更提醒。降级目标设置优先级为管理端显式设置（`conversation_source_fallback`，持久化且不出现在公开配置）> 插件声明默认值 `conversation_source(..., fallback=...)` > `false`。QQ 仅 `private` 主会话源默认启用降级，Mattermost 仅 `mode="manual"` 主会话源默认启用，其余默认关闭。管理端来源表显示可用性、最近使用和降级目标开关。

运行设置 → 主对话：

- 智能：源收到新输入时立即持久化切换当前响应源。不等任务结束；排队任务、正在执行的后续输出、定时任务、网页发言都使用当前源。重复输入不会再次切换。首次尚未选择来源时，仅网页接收。
- 广播：所有源均可输入，只有勾选源接收主响应。来源输入不会改动勾选列表。
- 网页：两种模式下均同步，不参与响应源切换，也不受勾选影响。
- 工具调用过程：按来源单独配置（`conversation_source_tool_events`），已声明来源默认关闭；仅控制源的 `tool` 接口，不支持 `tool` 的源不显示开关，网页过程面板始终保留。

切换不撤回已发送内容；已经开始的网络请求也不能转向。尚未发出的最终消息在智能模式下会转向当前源，旧源积压的流式片段和过程事件丢弃。后续投递中源不可用或缺少接口时不补发、不自动切换来源；本轮首次实际投递的自动降级规则见下文。

所有处理器接收一个字典，公共字段是 `type`、`response_id`、`run_id`、`delivery_id`。处理器可以同步或异步，异步投递超时 30 秒，每个源串行，各源并行。请使用 `async def` 进行网络 IO，避免阻塞框架。

| 接口 | 内容 |
| --- | --- |
| text | `text`、`part_index`、`final=True` |
| image/video/file/audio | `url`、可选 `name`、`part_index`、`final=True` |
| stream | `event=model.started/model.delta/model.completed/model.failed`、`request_id`；delta 含 `text` |
| tool | `event=tool.started/tool.completed/tool.failed`、`call_id`、`name`，以及对应 `arguments/output/error` |
| lifecycle | `event=run.started/run.completed/run.failed`、`event_id` |

同一个模型请求的流式事件和最终内容使用相同 `response_id`；`model.completed` 仅代表当前模型请求结束，后面仍可能有工具调用。实现流式展示的源应在最终 `text` 到来时替换对应的临时内容，避免重复展示。一次任务可能有多个模型请求，来源也可能在过程中改变，因此处理器应允许在没有收到 `model.started` 时直接收到 delta 或最终内容。对话源不应自行重新触发 Agent。

附件输出不依赖源支持情况，先保存到统一历史，再逐项投递；没有实现的接口记录为 `unsupported`，不会使 Agent 失败。远端异常或超时记录 `uncertain`，不自动重试。网页直接呈现 HTTP(S) 图片、视频、语音和文件；URL 需分别可被浏览器和目标服务访问，不会隐式上传本地路径。QQ 源实现文字、图片、视频、文件、语音，未实现流式和工具过程。

`respond_main()` 默认生成响应 ID，也可提供 `response_id` 做幂等输出；同一 ID 不重复发送。传入 `invocation` 时仅接受主 Agent；协作 Agent 应返回结果，由主 Agent 决定输出。框架普通最终文本仍正常投递，工具输出附件后应告知 Agent 避免重复输出相同内容。

会话源可通过可用性回调返回 `available=false` 和 `reason`。确定未发送时，处理器可以抛出 `sakubot.conversation.DeliveryRejected("原因")`。原因会写入投递记录并提供给主 Agent，请只提供不含密钥的简短说明。可能已发送或部分发送时应抛出普通异常，框架仅记录异常类型并标记 `uncertain`，避免重复投递。

主动调用 `message_send` 时查看 `status`、`reason` 和 `attempts`，按 `response_id` 用 `message_deliveries` 查询各目标及内容块的投递结果。固定目标仍走持久队列，等待约三秒后若未完成则返回当前状态。默认回答不额外向 Agent 汇报失败。

主会话输出统一通过 Conversation.deliver：Agent 最终回复和 message_send 先由 respond 保存正文；供应商重试／失败和常规阈值压缩提醒由 notify 保存通知，默认 exclude_context=true。两者共用发送开关、显式回复目标、源内回复位置、消息能力和投递记录，网页总是保留。开启 `conversation.ignore_parenthesized_messages` 后，任一 text 内容块修剪后若被一对匹配的 `()` 或 `（）` 完整包裹且内部不含括号，则整次 deliver 直接忽略，包括 `（睡着了）` 等提示文字，也不产生投递记录；网页记录仍在。

开启 `conversation.ignore_similar_messages` 后，框架按对话源和回复位置或固定目标分别记录最近一次文字投递，最多保留 128 个目标。Mattermost 按频道和话题区分。仅当所有块均已确认送达时才用该记录过滤重复文字，固定目标会核对异步投递回执。非文字投递只重置对应目标的记录。旧版全局记录因无法确定收件人而忽略。两条文字均不超过 512 字符时使用 SequenceMatcher，比对前先按长度排除无法达到阈值的消息。更长的文字仅做精确去重。时间窗口由 `similar_message_window_seconds` 设置（默认 60 秒），相似度阈值由 `similar_message_threshold` 设置（默认 80%，范围 1–100）。被过滤的消息仍保留在网页历史中。

框架通知使用 notify(text, source=..., invocation=inv, response_id=...)，不要直接 publish('text') 绕过路由；未绑定 Invocation 的全局通知跟随当前主会话源。流式与工具事件仍通过 process，并按源支持的接口发送。手动与闲时压缩仅向网页发布状态，不向源发送提醒或维护过程事件。

本轮自动降级只发生在该轮第一次实际向主会话源投递最终内容块时；`send_to_source=false`、固定 `delivery_target`（如脚本 `reply_target`）以及被括号或相似消息规则整次过滤的投递不参与判定，也不消耗首次。临时唤醒整个运行期间禁用自动降级。若 Agent 在该轮首次实际投递前通过 `message_select_source` 手动更换了响应源，本轮不进行自动降级，也不清空手动选择的源和回复位置（投递失败仍按源失效规则记录）。多内容块投递只要至少一个块成功即视为首次投递成功，本轮之后失败不切换；只有全部块都明确未送达（`failed`、`unsupported` 或 `unavailable`）时才向下一候选源重投整组内容。处理器能确认目标未接收消息时可抛出 `sakubot.conversation.DeliveryRejected`，框架将其记为 `failed`。超时或其他处理器异常记为 `uncertain`，立即停止跨源重投。已改投的 `superseded` 也不再触发降级。降级候选为本轮尚未尝试且进程内未失效的 `fallback` 源，按 `last_used_at` 从新到旧排序，无记录排最后，同值保持声明顺序。`available=false` 的候选直接跳过且不标记失效。首个失败源及失败的降级候选记入进程内失效集合（不持久化）；失效不阻止正常唤醒、`message_select_source` 或管理端手动选择，该源下一次成功投递时清除失效。全部候选均不可用、跳过或失败后，当前响应源置为空 `""` 并清空本轮回复位置，不向 Agent 抛错；自动降级切源不产生主会话源变更提醒，也不更新 `last_wake_source`。

管理接口：`GET /api/conversation-sources` 返回动态声明、能力、`available`/`reason`、`last_used_at`、降级目标 `fallback`、持久化当前源及每源的 `trusted`、`tool_events`；`PUT /api/conversation-sources/trust` 接收 `{"source_id":"example.owner","trusted":true}`；`PUT /api/conversation-sources/tool-events` 接收 `{"source_id":"example.owner","tool_events":true}` 且仅对声明了 `tool` 的源生效；`PUT /api/conversation-sources/fallback` 接收 `{"source_id":"example.owner","fallback":true}`；`PUT /api/conversation-sources/current` 接收 `{"id":"example.owner"}` 可手动选择；`PATCH /api/config` 的 `conversation` 分区保存 `conversation={mode,targets,ignore_parenthesized_messages,ignore_similar_messages,similar_message_threshold,similar_message_window_seconds}`，即时生效且不重启 Agent。

## 自管理人格与运行时 Agent 声明

自管理是 Agent 声明的标记，配置内容由插件自行持久化，不放进框架声明、人格库或 Agent 管理接口。

```python
self.agent('reviewer', '审阅助手', '审阅项目变更', persona_mode='managed')
agent = self.get_agent('reviewer')
agent.set_persona('你负责审阅项目变更，核对事实、说明依据并提出可执行意见。')
agent.with_plugins(['workspace', 'skills'])
# 也可以逐个添加：agent.with_plugin('team')
```

| 实例方法 | 作用 |
| --- | --- |
| `set_persona(prompt)` | 设置插件提供的运行提示词 |
| `with_plugins(ids)` | 替换插件可见性列表，`None` 为全部，`[]` 为无插件 |
| `with_tools(enabled)` | 设置实例是否能使用工具；`False` 禁用所有系统、插件和临时工具，默认启用 |
| `with_plugin_context(enabled)` | 是否收集插件能力说明、唤醒上下文和长期记忆召回；默认启用，不改变工具配置 |

### 临时上下文排序

通过 `invocation.inject_context(content, source=plugin_id, category='guidance', lifetime='wake', role='user', priority=0)` 注入临时上下文。类别依次为 `data`、`environment`、`guidance`、`requirement`、`reminder`，同类别按 `priority` 从小到大稳定排序。历史之后组装本轮开场注入，随后新增的注入按工具批次追加。`lifetime='wake'` 持续到本轮结束，`lifetime='request'` 只用于下一次模型请求。外部消息和检索资料应使用 `data` 与 `user` 并标记为数据。工具授权仍由运行时校验。

`inject_temporary` 保持兼容，默认作为仅下一次请求的 `reminder`，可提供 `source` 和 `priority`。工具结果后产生的提醒会放在完整工具调用批次之后。唤醒日志的临时注入记录包含来源、类别、生命周期、排序值和内容；具体请求以 API 请求体为准。
| `with_plugin(id)` | 添加一个可见插件；首次从默认全部模式切换为指定列表 |

方法均返回原句柄，可链式调用，仅用于声明为 managed 的 Agent。尚未设置提示词时 Agent 未就绪，框架不会为它回落到默认人格。句柄失效后再调用会抛出异常。

`persona_mode` 的 default 和 library 仍用于框架管理人格：默认使用框架默认人格，引用人格库时指定 persona_id。未填写 mode 时，有 persona_id 使用人格库，否则默认人格。managed 不接收内嵌 persona 内容，插件先声明再通过实例方法提供运行参数。

`set_agents()` 同样只传声明元数据。插件加载时从自己的持久化存储中恢复配置，再逐一设置实例；卸载后实例配置被撤销，下次加载需重新设置。清空上下文、重置实例不会清除这些插件提供的运行配置。控制台在人格列显示“自管理”。框架模型设置仍可覆盖插件默认模型。

每次任务实际启动时，框架从实例取得插件提供的人格提示词和可见插件快照。人格正文不作为 Agent 声明或管理数据返回。实际请求追踪仍反映发送给模型的提示词。角色和模型修改在下一次任务启动时生效，包括排队任务。工具列表首次发送时按函数名固定，短暂离线不移除定义。工具调用按当前插件状态和可见范围检查，停用插件、撤销可见性或替换函数声明时立即阻止相应调用。新增工具从下一次唤醒可见。

对同一 ID 再次 `agent()` 是更新声明，保留实例、临时工具、回调、上下文、运行中和排队任务；新增 ID 不重载插件。`set_agents()` 是全量替换，遗漏的旧 ID 会被移除并中断。

## 定时目标与目录列表版本

定时任务统一进入主会话。通过 send_result_to_source 设置唤醒结果或固定通知是否发送到当前主对话源；网页始终显示。支持一次性时间、固定间隔和指定 IANA 时区的每日时间。旧版明确发往私聊或群聊的任务保留原目标并暂停，需编辑后重新启用。

`self.workspace.list(path)` 的顶层 version 对应当前目录，可用于该目录的 move/remove；items 中的 version 对应各子项。目录条目变化后重新 list 获取版本，避免复用 mkdir 时的旧版本。移动删除保留版本冲突检查；文件局部修改可使用基于内容唯一匹配的 edit/patch，整文件覆盖可提供 base_content。

## 平台插件与通用扩展接口

平台连接、协议消息解析和配置文件由平台插件持有。`self.data_dir` 指向 `data/plugin_data/<plugin_id>`，可通过 `self.runtime.config.atomic(path, content)` 原子保存插件配置；核心 `/api/config` 不包含平台地址、账号或 token。

`wake_context(invocation)` 是同步或异步生命周期钩子，运行于该插件可见且可用的轮次。返回值不会被自动注入。确需模型知道与本轮事件直接相关的状态时，先判断事件来源、范围和必要条件，再通过 `invocation.inject_context(..., role="user", category="data")` 明确附加。通用用法、目录约定、全量设备目录和背景说明使用工具或技能按需读取。

`onboarding()` 返回可选的主导览建议列表，条目字段为 key、title、icon、path、completed。path 应引用自己通过 `page()` 声明的页面；建议随插件卸载移除。主导览只显示模型和主会话；插件建议不作为初始化步骤。

```python
async def send_notification(self, packet):
    # 交给本插件的实际平台客户端，返回可 JSON 编码的结果。
    return await self.client.send(packet['target'], packet['text'])

# setup 中注册；availability 未填时使用插件的 availability()。
self.delivery_adapter('message', self.send_notification,
    accepts=lambda target: target.startswith('device:'))
```

`emit('notify', ..., target='device:123')` 通过投递适配器发送。适配器随插件卸载撤销，执行中的发送取消后标记为 uncertain，不自动重试。明确目标的通知可在适配器尚未加载或离线时保持 pending，待对应适配器可用后发送；这不同于 main 响应源离线时不补发的策略。`target=main` 仍使用广播或智能响应源设置，网页始终同步。

插件提供原始平台消息的解析器，框架只接收规范化记录：

QQ 插件自行处理、归档消息及订阅，并提供 `qq_recent` 查询工具。

普通平台消息不自动进入主上下文。源应通过 `receive_main` 明确提交主对话输入；平台旁路记录可设置 `meta.exclude_main=true`、`meta.exclude_context=true`，核心不再按平台名筛选。`meta.source_label` 可指定主对话中的来源名称。现有 QQ 历史已通过一次性迁移补充元数据。

数据层只初始化核心表。memory、timers、team、qq 分别初始化自己的业务表，沿用旧表名以保留数据；插件停用后不删除持久化数据。`people_lookup` 归 QQ 插件，长期记忆不依赖 QQ 人物表。工作空间文件服务和技能解析仍是框架通用服务，其工具、页面和模型使用指引由插件提供。


## QQ 管理页与外部消息回应合并（0.15.1）

QQ 只声明一个 manage 页面，内部使用 NapCat、人物、外部消息回应三个标签。原连接和人物路径为该页面的别名，不再产生独立导航条目。

外部消息回应位于 QQ 插件的 `external_reply.py` 模块，使用 `external/*` 插件 API；模板、会话绑定和启用状态保存在 `qq:external_reply`。两个声明 Agent 为 `qq:judge`、`qq:summarizer`。回应总开关即时更新消息订阅，不重载 QQ 连接或其他 Agent。停用整个 QQ 插件则按统一生命周期撤销消息订阅、页面和声明 Agent。

部署迁移脚本 `../sakubot-plugins/sbp-qq/merge_external.py` 负责移除旧插件选择，迁移模板、会话绑定、Agent 人格与模型覆盖、持久上下文和可见插件引用；保留原功能启用状态。配置和数据库备份在 `data/migrations/before-qq-merge-*`。

## 显式事件响应目标（0.15.5）

插件 emit('wake', ..., target=目的地, meta={'reply_target': 目的地}) 可让本轮最终响应通过公共投递适配器固定发送到该目标。仍使用唯一主上下文，网页同步正文和过程，不向当前主对话源广播本轮过程，不更改当前源。省略 reply_target 沿用主对话设置。定时插件据 main/private/group 生成该参数；核心不依赖 QQ。

投递适配器的 packet 现在可包含 type=text/image/video/file/audio 及相应 text/url/name/mime。现有 enqueue(target,text,uid) 保持不变，enqueue_part(target,part,uid) 可排队单个消息部分。QQ 适配器支持这些消息类型。

## 0.16.0：外部插件开发便捷接口

```python
from sakubot.plugin import Plugin

class Extension(Plugin):
    name = 'example'
    def setup(self):
        self.config = self.configure({'url':'', 'token':''}, secrets=('token',))
        self.function(self.search, name='example_search')
    async def search(self, keyword: str, limit: int = 10):
        """搜索本插件条目。"""
        return self.state.get('records', [])[:limit]
```

`configure()` 的返回值是可变字典，客户端可持有同一个引用；`save()` 原子落盘到插件 data_dir/config.json；`public(fields?)` 清空密钥并附 *_configured；`patch(data,schema)` 校验提交字段，空密钥保留原值。尚不存在的配置文件使用默认值，不在包中生成含个人数据的配置。

`state.get(key,default)` / `state.set(key,value)` 自动使用插件命名空间，不删除业务数据。`function()` 从 Python 标注和默认值生成 Schema、提取 Args 文档，保留 invocation 作为框架注入参数；同步函数移入线程，异步函数直接等待，返回对象不再次编码为 JSON 字符串。复杂参数可继续使用 tool()。

`management(title,sections,state_callback,action_callback)` 注册插件拥有的 manage API 和 web/dist 页面。`PluginWorkbench` 是可选的公共 Vue 组件，通过该协议渲染表格、配置表单、图片、业务文本和明确关闭的编辑/删除弹窗；不包含解释段落。字段及操作由插件声明，核心不会按插件ID判断页面。示例见 extensions 下各包。

`PluginWorkbench` 支持通过具名插槽 `cell-<字段 key>` 自定义表格单元格。插槽参数 `row` 为当前行。例如，`<template #cell-ownership="{ row }">{{ row.managed_by || '手动' }}</template>` 自定义 `ownership` 列。未提供插槽的列沿用默认渲染。

`artifact(path,name?)` 返回 {url,name,mime,expires}，将文件复制为7天有效的不可变附件；返回 URL 可用于 respond_main 的 image/file 等部分。能力 URL 不应公开写入静态页面，获得 URL 的人可以在有效期内下载。QQ容器访问默认 http://sakubot:6190，可通过 SAKUBOT_INTERNAL_URL 调整。后台定期清除过期附件副本，原工作空间文件不清理。

`event_status(uid)` 返回持久事件的 ID、状态、目的地和错误；emit 返回排队不等于 AI 完成。外部页面构建使用 `node frontend/build-plugins.mjs extensions`。依赖目录 data/plugin_dependencies 由运行 Python 读取，当前仍是受信任共享进程，不是 venv 或插件沙箱。

本轮实践、修正和剩余限制：[外部插件开发体验](extension-development-experience.md)。

`prompt_context(invocation)` 为旧插件保留接口兼容，运行时不再调用。调用 `wake_context` 做生命周期处理时，遵循按需注入规则。

### 页面图像观察

`plugin.preview_images(invocation, paths, note='页面预览')` 可把最多两张工作空间图片作为下一次模型请求的临时观察，不发送聊天消息。返回 queued/count/scope；当前模型没有图像能力或非 Agent 调用时 queued=false 并给出 reason。图像按当前调用模型判断，不静默切换供应商；不会自动唤醒 Agent。

路径必须在工作空间内，支持 Pillow 可读取的图片。压缩图只用于模型输入，原图保持不变；追踪保存路径，图片内容不写入后续历史或摘要。成功排队只证明提供视觉输入，不能替代模型实际检查。pdf/document/spreadsheet 的 render 工具使用该公共接口。

### 投递处理总超时

`conversation_source(..., timeout=30)` 与 `delivery_adapter(..., timeout=30)` 可声明处理一个完整响应的总超时；`None` 表示由插件内部约束单次 I/O，适合有间隔的分段发送。默认30秒保持不变，停用插件仍会取消处理。不应把排队成功当作真实送达；框架在 handler 完成后记录送达，插件负责记录每段外部调用。

## 系统能力与插件包（0.20.0）

基础实现位于 sakubot/system，由系统自动加载；社区扩展仍使用相同 Plugin API 并保存在 data/plugins。插件只能声明一个页面，多功能使用插件自己的页面标签。侧栏分组由程序来源决定：系统组件/内置插件归系统，外部插件归插件。

第三方 ZIP 清单、可选配置数据、导入导出接口和删除行为见 [系统能力与扩展](system-and-extensions.md)。导入自动准备 Python 依赖，默认不启用。插件须打包可直接使用的 web/dist，不携带 node_modules。基础函数不参与人格可见插件选择；可选插件维持原有可见性机制。

### 组件样式归属

组件库的样式与动效定义在各自 Vue 单文件组件的 `<style>` 中，不依赖额外的 `ui.css`。主题变量位于 `tokens.css`；应用基础样式和页面布局位于 `style.css`。插件通过 `@sakubot/ui` 使用组件，构建时自动打包组件样式，无需单独引入组件库 CSS。加载指示器使用 `SSpinner`。

### 插件设置表单

第三方插件可在 `plugin.json` 声明 `settings.fields`。设置按钮由声明生成，在插件停用时同样可编辑；缺少必填配置时状态为 `pending_configuration`（待配置）。设置与管理页面独立，不占用页面名额。

```json
{"settings":{"fields":[
  {"key":"base_url","label":"服务地址","description":"填写服务的根地址","icon":"globe","type":"string","required":true,"format":"http-url","placeholder":"例如 http://192.168.1.10:8080"},
  {"key":"token","label":"Token","type":"secret","required":true,"placeholder":"粘贴访问令牌"}
],"connection":{"path":"/api/status","token_field":"token"}}}
```

`connection` 声明只读 GET 验证：`url_field` 默认 base_url，`token_header` 默认 Authorization，`token_prefix` 默认 Bearer 加空格；可用 `required_paths` 指定响应 JSON 必须包含的字段路径。接口需返回 HTTP 200 与 JSON 对象。验证失败不写入文件。

运行时可用 `self.settings_form(fields, validate=callback, on_saved=callback)` 声明或扩展设置。先通过 `self.configure(defaults, secrets=(...))` 创建配置。自定义 `validate` 接收合并后的候选配置，可以异步执行，失败时抛出 `ValueError`。`on_saved` 按当前设置刷新插件缓存或连接，应支持重复执行。它抛出异常时，框架会尝试恢复旧设置并再次调用它，让旧设置重新生效。停用时只执行清单中可声明的验证，代码回调在启用后生效。清单字段与运行时字段按 key 合并。已有 `management()` 的 config 表单自动接入该入口，管理页面不重复显示配置标签。

前后端校验字段类型、必填项、整数范围、select 选项与动态引用、长度和 pattern；HTTP 地址拒绝内嵌凭据、查询参数与片段。secret 不回传原值，留空保留已有值。保存成功更新内存配置与插件状态，不重载插件。表单字段支持输入占位符 `placeholder`，另有两个可选字符串字段。 `description` 是标题下方的纯文本说明，`icon` 是控制台 UiIcon 名称（例如 `globe`、`key`、`clock`、`settings`，未知名称显示圆形）。同组图标列自动对齐，全部省略时不占空间。两者适用于清单和运行时声明，不写入配置值。
# 主 Agent 单轮结果投递

插件唤醒主 Agent 时可传入 `send_result_to_source=False`，该轮的过程和最终响应仍在网页主对话中可见，但不会自动投递到响应目标。每轮提供 `message_enable_delivery` 和 `message_disable_delivery` 临时函数，分别开启和取消本轮后续过程及最终结果的投递，不撤回已发送内容。默认值为 `True`，每轮独立；QQ 外部消息回应和网页主对话发起的唤醒默认关闭投递。


## 长期记忆与语义召回

先在模型管理中配置支持 OpenAI 兼容 `/embeddings` 接口的 Embedding 模型，再在记忆设置中选择。保存启用的 Embedding 模型时会检查接口并记录维度。未配置时语义记忆不可用，已有记忆保留；配置或更换模型后插件后台为已有记录建立对应索引。模型可使用 `memory_write` 保存事实、`memory_search` 语义检索；“自动召回记忆”默认开启，可独立关闭，开启时显示召回条数设置。自动召回在唤醒时将相关结果作为当前轮临时上下文注入，其他轮不会继承；关闭不影响主动检索。主人网页或 QQ 主对话完成后，后台使用文本模型提取明确、稳定的事实，不采集密码等凭据。可关闭自动记忆。上传的 UTF-8 TXT、Markdown、可提取文字的 PDF 和 DOCX 会分块索引；扫描版 PDF 不含 OCR。

文档上传使用 `PUT /api/extensions/memory/document?name=<编码后的文件名>`，请求体为原始文件字节（`application/octet-stream`）。UTF-8 文本支持 BOM。文件暂存到磁盘，提取后的文本分批向量化，所有片段成功后一次提交，返回 `{name, chunks}`。导入使用实际存储空间和向量供应商资源。

## 脚本自动化与触发源

公共 API `trigger_source`、`emit_trigger`、`publish_trigger` 供插件声明来源与发布业务事件。订阅随插件生命周期撤销，绑定与执行由框架持久保存。详见 [脚本与触发源开发文档](scripts.md)。

## 插件开发状态

1. 用 `system_plugins(action=list)` 查已安装的完整 ID 和发行绑定。仅第三方插件可开发。调用 `dev_enable` 开启开发状态，再调用 `dev_bind`，传入 `id` 和 `path`。目录必须是持久挂载的 `/share/...` 或 `/data/workspace/...` 下的绝对路径，直接包含 `plugin.json` 和 `__init__.py`。禁止路径穿越和符号链接。请勿直接编辑运行目录。
2. 绑定不替换程序。用 `dev_status` 检查变化，显式调用 `dev_apply` 才从当前文件构建 SDK 页面、校验依赖并替换运行快照。用 `dev_unbind` 解除目录绑定。`dev_enable`、`dev_bind`、`dev_unbind` 和本地插件的 `dev_exit` 立即生效并返回更新后的源码状态，不创建系统任务；`dev_apply`、市场插件的 `dev_exit`、转换和市场更新排队，当前轮结束后通过 `system_operations` 查看结果。
3. 退出前告知用户后果并取得确认。`dev_exit` 必须显式传 `confirm=true` 和布尔值 `clear_data`。本地插件保留快照，传 false。市场插件移除实例后重新下载绑定发行包，只有用户明确要求清除配置和数据时才传 true。普通市场更新用 `marketplace_update`。
4. 转换前调用 `marketplace_candidates`，多个目标时请用户选择来源与发布者。`convert_marketplace` 传 `id`、`source_id`、`package_id`。普通插件必传 `enter_development`，false 绑定并安装发行版，true 安装发行版后进入未绑定开发状态。已开发插件省略此参数，保留运行快照和源码绑定。市场发布仍走独立的 PR 流程。

## 框架管理与开发发布

可选内置插件“系统管理”提供主智能体管理工具；框架持久队列、增量配置、监督重启、开发状态、Vue 构建 SDK 和更新失败恢复见 [系统管理](system-control.md)。

工具声明新增 `self.tool(name, description, parameters, handler, audience="main")`，仅主智能体模型调用可见并可执行。默认 `audience="all"` 保持现有行为。显式启用的主智能体工具可以越过普通人格插件列表，但权限仅覆盖标记的函数。该插件的其他工具和上下文仍按人格筛选。主智能体工具仍受插件可用性和 `with_tools(False)` 控制；协作智能体、脚本和页面 `call_tool()` 不能使用。

触发源推荐按 `family.*` 声明，按 `family.<对象ID>` 发布。通过 `legacy_ids=("old_family",)` 将旧绑定迁到新声明，保留动作和参数。泛事件和具名 ID 均可绑定多个独立动作。详见 [事件与脚本](scripts.md)。


### 主智能体环境模板

运行设置的 `wake_prompt_template` 默认留空。显式填写后才渲染主智能体的本轮环境消息。渲染结果变化时追加更新并保留本轮追踪。会话路由与投递由框架执行，可用 `wake_event_info` 或 `message_sources` 按需查询。

插件仍通过 `wake_context`、`inject_context` 和唤醒时的 `temporary_context` 提供专属要求或资料，不应将插件要求改为依赖全局模板。全局模板使用 `environment` 分类，专属 `requirement` 与 `reminder` 仍按原顺序注入。模板错误会记录 `wake_prompt.failed`，该次跳过模板注入。

插件可在主会话消息的 `meta` 中提供通用身份字段：

```python
meta={
    'sender': {'id': '稳定用户ID', 'name': '显示名称', 'username': '用户名', 'nickname': '昵称'},
    'channel': {'id': '频道或会话ID', 'name': '频道名称'},
}
```

未提供时，发送者回退到事件 `actor` / `label`，会话回退到 `channel_id` / `session_id`。显示名称属于外部数据，不能用来确认主人身份。不要在这些字段中放访问令牌或完整原始消息。

模板支持已声明变量的属性或常量键访问、条件和 `default/lower/upper/trim/join/length` 过滤器；不支持循环、函数调用、导入或算术表达式。可选的 `sender`、`channel`、`conversation.current` 使用 `{% if ... %}` 保护。模板变量及默认内容由 `/api/wake-prompt` 提供，`POST /api/wake-prompt/preview` 只渲染本地数据，不调用模型或发送消息。

QQ 的 `main_sessions` 为 `{type: "group" | "private", number: "数字号码"}` 列表。每项动态声明为 `qq@sakulin2025.group_号码` 或 `qq@sakulin2025.private_号码`；配置变化只增删相应对话源，不重载插件。`owner_id` 只用于身份识别及兼容 `owner` 工具目标，主会话匹配不再以主人 QQ 为准。选中的会话不会再次经过外部回应唤醒。


### 主会话路由与安全点插入

主对话自动响应仅跟随当前源，不再支持广播。消息进入接收队列时不切换响应源；框架开始处理该唤醒或在安全点认领消息时，才激活其 `conversation_source`。网页、定时任务等没有声明对话源的唤醒保留当前响应源。来源被卸载时不自动切到其他源。

主会话设置 `queue` 允许启动时合并同源普通消息。`same_source_boundary` 还允许在运行中的安全点吸收当前来源的消息。`next_boundary` 可接受其他来源，每批只取相邻同源消息。不同 QQ 群、私聊、Mattermost 频道分别视为不同来源。网页和其他临时唤醒始终独立排队，临时运行也不吸收其他事件。

`conversation.source_change_enabled` 控制源变更提醒，默认关闭；`source_change_mode` 为 `context`（默认）或 `temporary`；`source_change_template` 为 Jinja 模板。除本轮环境变量外，提供 `previous_source.id/name/available` 与 `current_source.id/name/available`。提醒以上一次实际主唤醒所在的会话源为基准，而不是当前持久化响应源：上次唤醒在 A，后台或副作用临时把响应源改到 B（未唤醒）后再由 A 唤醒，不提醒，但响应路由仍切回 A；随后由 B 唤醒则提醒，`previous_source` 为 A。即使实际路由此前已被改到 B，只要 B 与上次唤醒源不同，仍会生成提醒。显式 `message_select_source` 沿用同一提醒判断，但不更新「上一次唤醒源」；仅在实际主唤醒激活且来源有效时更新该状态，网页唤醒、后台事件和工具切源不更新。缺少该状态的旧数据从最近已激活的主唤醒推断，无法推断时回退当前响应源；Mattermost 与 QQ 旧源 ID 迁移时同步映射该状态。只在上次唤醒源与本次源不同时渲染，不另建 wake、不自动发送通知；上下文模式持久保留，临时模式仅本轮有效。提醒不会改变本轮 `send_result_to_source`。

`conversation.same_source_priority` 默认关闭，同源模式只取连续的兼容消息。启用后，在 `same_source_boundary` 模式下可以跳过异源项，按到达顺序吸收同源兼容消息。关联任务按组独立选择。跳过的事件保留原队列顺序。尚未提交给模型的候选消息可由后续运行接收。


### 主对话投递与主动切换

主智能体每轮提供 `message_enable_delivery` / `message_disable_delivery`，分别开启、关闭本轮向当前主会话源自动投递；不改变目的地，网页始终可见。旧名称已更名，运行配置和 QQ 额外要求中的工具名会归一化，历史审计不改写。

系统消息能力新增 `message_select_source(source_id)`：先使用 `message_sources` 取得准确 ID，切换立即生效并持久保存，不改变 `send_result_to_source`。仍使用统一源变更提醒；提醒在整批工具结果完整返回后插入，上下文/临时模式遵循运行设置。

主智能体在**整批工具完成之后**检查插入；模型未请求工具时，在准备结束本轮前检查。不会在同一个 assistant 的多次 tool_calls 结果中间插入消息。主动切换会立即更新同源匹配依据；同源条件请求先保留在当前运行队列，安全点按当时的源判定，主动切换后原本等待的新源消息也可变为可吸收。相邻与同源优先开关仍生效，显式 `queue` 请求不会被提升。


### 对话源信任

每个已声明源默认 `trusted=false`，信任独立于在线状态，存于框架配置 `conversation_source_trust`。升级时从旧 KV 导入。管理端来源表的开关即时生效。`message_sources` 返回 `trusted`；`message_set_source_trust(source_id, trusted)` 只允许主智能体在可信实际输入的唤醒中调用，执行时再次检查。网页管理端为已认证的可信控制入口。输出路由切换不授予信任修改权；吸收不可信输入会使该轮永久失去信任管理权；源撤销信任也立即撤销工具调用资格。插件创建的新源不得自动授予信任。

工具调用过程同样按来源单独配置，存于框架配置 `conversation_source_tool_events`。每个已声明源默认 `tool_events=false`，新插件声明的会话源不会自动同步工具调用；管理端来源表仅对声明了 `tool` 接口的源显示开关，其他源不显示。`message_sources` 返回每源的 `tool_events`；关闭时该源不接收 `tool.started/tool.completed/tool.failed` 及压缩过程事件，也不产生失败记录。网页过程面板不受此设置影响。旧的全局 `conversation.tool_events` 字段在升级加载时忽略。

`receive_main` 在接收时快照来源信任，运行时还检查当前信任。升级前无快照的外部消息按不可信处理。每个不可信来源消息在模型请求中附加 `source_risk_warning` 临时系统消息，不进入持久历史；模板是 `conversation.untrusted_source_template`。变量 `source.id/name/trusted` 对应实际输入而非当前响应源；空渲染或错误回退默认风险警告。

信任状态只用于来源风险提示和信任管理工具的执行约束，不是第三方插件进程或任意 Shell 的隔离机制。


### 主智能体进度汇报策略

运行设置的 `progress_reminder` 只影响主智能体，每次 wake 固定配置并独立计数，吸收消息不重置。默认开启提醒模式，工具调用量阈值为 10 次，累计工具执行时间阈值为 60 秒。模型推理耗时不计入工具执行耗时。

批次开始前，只检查已有计数和耗时。未达到阈值时允许完整执行本批，即使本批超过阈值；批次结束后达到任一阈值，向下一次模型请求的工具结果之后加入临时进度提示。提醒模式始终允许执行；强制模式在批次开始时已达阈值且首项不是 `message_send` 时，整批返回未执行错误。首项发送失败时，其余调用也不执行。成功返回 `submitted: true` 的 `message_send` 重置次数和耗时；这表示提交成功，不保证所有远端已收到。失败的实际调用也计数，被策略拦截的调用不计数。沿用最大步骤与单轮超时限制，不无限重试。

策略独立实现在 `progress_policy.py`，仅接入工具批次边界，不影响工具结果配对、安全位置吸收和其他智能体。提醒不永久进入主上下文，累计状态随运行轨迹保存。


### 简单工具与软事件

工具就是插件暴露的方法；方法名全局唯一，调用无需插件 ID。推荐 self.function(self.method)，模型参数从函数签名与 docstring 获取。类型注解可选，不要求结构体、映射表或生成 SDK。复杂工具可用 self.tool(name,description,parameters,handler)，handler 接收 invocation、参数字典。临时工具使用 agent.tool(name,description,parameters,handler)。名称冲突明确报错，不静默覆盖。

返回值原样交给调用方，无返回类型校验。失败请抛异常。返回中的业务 error/success 字段不自动解释成调用异常。插件可选提供 tool_documentation.json，按方法名记录 returns 结构说明；文件仅用于文档查询，不参与注册或执行校验。README.md 和 skills/**/*.md 一起提供给脚本作者。

trigger_source 的 parameters、event_schema、id_description 都是可选文档，不强制字段说明、示例和类型，不对触发载荷做 Schema 校验。未声明来源仍可绑定。脚本使用 main(ctx,event,tools)，参数都是普通 dict；调用 await tools["方法名"](...)。每次开发必须重新查当前插件文档，不能凭记忆猜接口。详见 [事件与脚本](scripts.md)。


### 附件发布大小

`self.artifact(path, name=None)` 发布工作空间文件并返回附件地址。旧版调用中的 `max_bytes` 参数仅为兼容保留，框架不会用它检查附件大小，新插件不得使用该参数。

### 文件大小规则（强制）

所有内置、预装、第三方和 Agent 创建的插件都必须遵守：

- 上传、下载、接收入站媒体、发送附件、存储和转换文件，插件不得自行设定最大文件大小。前端表单和后端接口都适用。
- 文件未传完时写入临时文件，完成后再提交。流式读写并在失败时清理临时文件。不得依据文件字节数、Content-Length、编码后的长度或估算值提前拒绝。
- 第三方平台、代理或存储系统拒绝请求时，报告实际错误。格式校验、响应分页与模型输出预算各自用于其对应功能。框架处理插件安装包的独立规则继续适用。



### 本轮子回复位置

主会话源插件接收消息时可在receive_main的meta中提供reply_context普通字典，表达频道内话题等位置，不新增主会话源。框架在wake开始或安全位置吸收时更新本轮位置，最后一条实际认领消息优先；显式选择主会话源清空位置，即使源ID未变化。没有reply_context的新消息视为该源默认位置。

插件可实现同步reply_context_prompt(context)返回本轮临时环境说明，不能把动态位置放到稳定能力提示中。自动投递包含reply_context，插件解释其中字段。框架还提供内部_reply_context_resolver回调供插件在实际发送开始时取得最新位置；不可序列化或当作Agent工具参数。排队包共享本轮位置，未发送时可更新，已开始的完整分段按发送开始位置完成，不撤回已发送内容。此机制不改变source信任状态或send_result_to_source。

reply_context用于本轮临时位置与关联资料，不作为普通事件正文重复写入模型长期历史；事件日志仍保留原始元数据。Mattermost会在接收话题回复时读取根消息快照，reply_context_prompt将其作为有来源标记的历史引用注入，不改变授权。

## 事件需求与临时监听

框架event_listen可临时追踪来源，统一参与订阅生命周期；事件仍通过emit_trigger/publish_trigger投递。插件若需判断是否有消费者，应读取runtime.scripts.trigger_consumers()，包含永久绑定和有效临时监听；不要仅用bindings()决定是否开启轮询或提前丢弃事件。临时监听不占用具名事件的永久绑定名额。框架在统一入口先登记监听wake，再按block_scripts决定是否启动该事件的脚本绑定；永久wake绑定不受阻止。订阅来源使用既有参数和match接口，无需为监听实现第二套触发。插件停用、监听到期或取消后，公共订阅协调器回收不再使用的订阅。

插件webhook的公开路由支持GET/POST/PUT/PATCH/DELETE，各入口通过methods选择，默认POST；需自行认证。Mattermost通用Webhook提供随机入口URL认证，不把外部payload中的用户ID视为主人授权。

## 工具调用轮数

运行设置 `max_steps` 默认 16，范围 1–64。同一条模型回复中的多个工具调用合计一轮。开启 `unlimited_steps` 后保留原数值并取消轮数限制。达到上限时，框架完成整批调用后追加一次不声明工具的模型请求，通过临时提示要求模型根据已有结果直接回复。此提示仅用于收尾请求，重试时保留，后续对话仍可正常使用工具。

## 模型请求重试

运行设置 `request_retry.max_retries` 控制最大重试次数（默认 3，0 关闭自动重试）。主 Agent 使用本轮人格的模型请求重试提示 `retry_notice`（仅首次重试）和模型请求失败提示 `failure_notice`（重试耗尽或不可重试），留空可关闭对应提示。网络超时/断线、408/425/429及5xx可重试，余额/额度、认证和无效请求不可自动重试；上游明确额度错误优先于HTTP429分类。取消不重试。重试仅针对同一模型请求，采用有上限的指数退避及Retry-After，不重新执行已完成工具。模型请求详情逐次保留attempt，临时网络错误记录model.retry，耗尽后保留model.failed。

主智能体的提示在网页保留，但exclude_context=true不进入模型历史；通过统一通知入口投递，遵守inv.send_result_to_source与显式reply_target，话题沿用当前回复位置，不再跳过显式目标。model_retry_last是建议给脚本使用的显式恢复工具；模型主动调用拒绝。网页重试复用原event_id，按失败请求检查点恢复，不追加用户消息；只支持最近一次主智能体模型请求失败，其他失败不自动重跑。


## 日历与日程

「定时任务 → 安排」管理内建[安排事件源](arrangements.md)，以统一随机轮询和状态条件筛选，每轮按权重抽选一个，并通过 `arrangements.triggered.*` 连接现有事件绑定。Agent 用 `arrangement_manage` 和 `arrangement_config` 管理；安排本身不配置执行动作。

插件通过 `self.calendars` 访问共享日历服务，通过 `self.calendar_provider(...)` 声明订阅提供者。参见 [日历与日程](calendar.md) 的对象、资料引用、周期、提供者和事件协议。

## 系统状态

框架提供统一动态 API 服务与 `manage_apis(entries)` 插件声明，支持只读目录、事件响应和 `Authorization: Bearer 管理令牌` 鉴权。详见 [动态 API 与 Webhook](dynamic-api.md)。

使用 `self.states.declare/read/update/list` 声明属性与读取跨插件状态。参见 [独立系统状态](system-states.md)。日历不再承担状态存储、状态提供者或状态工具。

### 主会话来源唤醒

可选钩子 `on_main_source_wakes(invocation, events)` 接收本轮实际准备交给主智能体的主会话来源消息，也包括安全位置吸收的消息。每项有 `id`（事件整数 ID）、`source_id`（来源 ID，网页为 `web-chat`）、`trusted`（框架判定的来源信任值）、`is_owner`（已登录网页或可信 QQ 来源中匹配配置的主人账号）、`at`（Unix 秒）、`text`（用户文字）。定时任务、自动化、外部回应唤醒和旧请求重试不属于此钩子。需要写入持久状态的插件应按事件 ID 去重，耗时的处理放到后台。


## 系统音色声明

参见 [系统音色接口](tts-voices.md)。`manage_voices(entries)` 动态声明自管理音色；`synthesize_speech(..., voice_id="")` 省略音色时使用列表中被选为主音色的条目。框架只维护模型和音色 ID，不管理插件专属配置。


## QQ 语音快捷发送

`qq_send_voice(text, voice_id="", target="")` 将正文合成为 QQ 语音后发送。音色使用 `speech_voices` 返回的框架条目 ID；省略使用当前主音色。目标与 `qq_send` 相同，支持 `owner`、`main`、`private:QQ号`、`group:群号`，省略使用本轮来源。工具只发送语音，正文记为已发送内容以保留上下文并抑制重复最终文本。返回 `{target, voice_id, result}`，result 为原 QQ 发送结果。


## 动态工具分组与 MCP 客户端

MCP 是框架内置客户端，通过插件页的 MCP 标签页管理，不依赖插件开关。工具沿用框架校验和审计，详见 [MCP 客户端](mcp-client.md)。

## 插件自管理 MCP 来源

自管理 Agent 可用 `agent.with_mcp(server_ids=None)` 独立设置 MCP 来源，None 表示全部允许的来源、空列表禁用远端 MCP 工具；不混用 with_plugins 的插件 ID。服务器白名单、全局工具开关和插件提供者就绪状态继续生效；副本继承选择，运行期间撤销即时检查。MCP 函数采用可读的 `mcp__来源名称__工具名`，以当前 mcp_tools 返回的 function 为准。

`self.manage_mcp_sources(entries)` 动态替换本插件的完整 MCP 声明列表，框架只读展示其配置、拒绝编辑和删除；配置和凭据仍由插件保存。`open_transport()` 工厂返回异步上下文，进入时建立传输、退出时回收资源。插件准备完成后才连接，卸载时先撤销工具和关闭传输，再执行插件 stop。

声明字段、通用 `stdio_transport(read, write)` 字节通道适配器、权限与显式加载接口见 [MCP 客户端](mcp-client.md)。SSH 预装插件通过同一公共接口接入，并提供 `ssh_mcp` 工具供 Agent 管理。Agent 访问设备优先使用已配置、适用的 MCP，能力不足时再创建 SSH 会话。
### MCP 传输诊断

`open_transport()` 旧工厂继续可用。需要报告诊断时可声明 `open_transport(*, diagnostics=None)`，框架在声明时检查是否接受该关键字，每次连接只调用一次工厂。`diagnostics` 属于当次连接，可调用 `set_phase(name)`（`ssh_connect/platform_detect/process_start/http_tunnel/mcp_initialize`）、`feed_stderr(bytes, final=False)`、`set_exit_code(code)`；关闭时先收齐 stderr，再调用 `feed_stderr(b'', final=True)`。配置凭据先用 `add_secrets(values)` 注册脱敏。不要跨连接复用诊断对象，不将诊断混入 MCP stdout。框架返回阶段、截止时间和最近 200 行 `stderr_tail`；直到完整工具发现和注册完成后才发布就绪状态。

技能脚本与工具按需展示的完整契约见 [技能执行与检索](skill-execution.md)。现有 `main(ctx,event,tools)` 自动化入口继续用于持久注册与事件绑定；技能脚本提供普通具名 Python 函数，通过 skill_tool 调用，保留调用者身份，不使用自动化 tools 字典。

## 规划触发源与快捷执行器

安排和定时源通过既有事件总线发布具名事件，管理工具支持一次保存源与绑定。源窗口复用事件绑定和执行器组件，保留通配绑定的独立作用范围。script_binding的编辑和删除携带查询所得绑定expected_version。API、Agent工具和原生页面共享验证与事务边界；不要从快捷配置绕过调用者授权。详见[定时事件源](timers.md)。

### 不可用能力的检索

在 `plugin.json` 的 `settings.fields` 中使用 `required: true` 和清晰的 `label`。可选的 `help` 用于向 Agent 说明该字段的获取入口、权限和填写步骤，只写公开说明，禁止包含实际密钥。未启用时框架可读取静态技能元数据，无需执行插件代码。

`skill_search`、`skill_list`、`skill_read` 和 `tool_search` 可返回 `available: false`、`state`、`reason` 和 `remediation`。缺少配置时还会返回 `missing_fields`。已移除的能力依赖本机保存的目录摘要，不能加载或执行。人格可见性仍然生效。

### 系统任务

插件可在框架事件循环内用 `self.system_task(title)` 创建运行中的任务。任务立即持久化，返回的句柄提供 `id`、`progress(percent, message='')`、`success(message='')` 和 `error(message)`。进度为 0–100 的整数，达到 100 仍需结束任务。任务记录跟踪已有执行流程，后台协程仍由插件生命周期管理。

```python
with self.system_task('重建索引') as task:
    task.progress(10, '读取条目')
    entries = await self.read_entries()
    task.progress(50, '写入索引')
    await self.write_index(entries)
    task.success(f'已处理 {len(entries)} 条')
```

正常退出自动成功，异常自动失败并继续向外抛出，协程取消标记为已取消。也可手动结束，首次终态生效。插件卸载或进程重启后，未完成的插件任务标记为中断，不自动重放。标题、进度、结果和异常摘要会在活动中心显示，请勿包含密钥或敏感内容。

可调用 `task.warning('部分条目已跳过')` 以警告状态结束任务。需要支持侧栏重试时，通过 `self.system_task('重建索引', retry=self.rebuild)` 注册异步方法 `async def rebuild(self, task)`。用户点击重试后框架创建新任务，在插件后台调用该方法并自动处理终态。回调仅在当前插件实例存活期间有效，已读、插件卸载或服务重启后释放。只为可以安全重新执行的任务提供回调。
