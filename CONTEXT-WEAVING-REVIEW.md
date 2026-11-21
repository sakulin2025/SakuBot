# 上下文编织与主会话源变更提醒 · 代码评审

- 审查日期：2026-11-22
- 审查基线：`c3665e9`
- 审查范围：主 Agent 的上下文拼装、持久化与事件中心展示

## 结论

「主会话源变更提醒」不是一条独立事件，而是一条**唤醒消息**；它由触发源切换的唤醒事件生成，存放在该事件的 `meta.source_change_notice` 中，并在拼 prompt 时插入到事件正文之前。永久上下文也不在 `events` 表里，而在 `main_context_turns` 表中；事件中心没有读取后者，所以从事件记录里「看不到永久上下文」是当前存储分层的结果，不是数据丢失。

问题在于：同一份上下文信息被拆到 `events.meta`、`main_context_turns`、`runs.trace` 三个地方，并用两套逻辑重建（正常完成 vs. 事后补录），可观察性和一致性都不理想。

## 一、上下文分层

| 层 | 写入位置 | 生命周期 | 事件中心可见性 |
|---|---|---|---|
| 事件审计 | `events` 表（`store.py`） | 永久；队列/审计记录 | 卡片、详情 |
| 永久对话 | `main_context_turns`（`main_context.py:90`） | 永久；按 `position` 排序 | 无直接入口，只能从 API 请求体间接看到 |
| 本轮唤醒消息 | 事件 `meta` + 运行时拼装（`runtime.py:333`） | 随事件存在 | 部分在请求体中；提醒只在折叠的「元数据」 |
| 每请求临时注入 | 运行时 `_temporary` 行 + `runs.trace.temporary_contexts`（`prompt_policy.py:44,83`） | 仅当前请求 | 详情页「临时注入」 |

每轮请求的实际拼装顺序是：

```
system header
+ 历史摘要
+ main_context_turns（永久历史）
+ 插件的持久 pending 注入（_main_injected）
+ 本轮唤醒消息（源变更提醒 + injected_context/history_context
  + temporary_context 任务要求 + 事件正文）
+ 每步由 wake_context() 插入的临时上下文 / one-shot
```

其中 `wake_context()` 会把临时行真正插入 `messages`，同时由 `trace_context()` 记录到 `trace.temporary_contexts`；这些行不会写入 `main_context_turns`。

## 二、主会话源变更提醒的链路

1. 唤醒事件带 `meta.conversation_source` 到达。
2. `runtime.worker` → `wake_routing.activate()`（`wake_routing.py:140`）→ `change_source()`（`wake_routing.py:82`）比较当前源。
3. 源发生变化时按配置模板渲染，得到 `{text, mode, previous, current}`。
4. 提醒被写入**触发事件自己的** `meta.source_change_notice`（`wake_routing.py:153`）。它不生成独立事件，也不进入 `events.text`。
5. 拼 prompt 时 `wake_messages()`（`runtime.py:333`）通过 `notice_entry()`（`wake_routing.py:118`）生成一条 `【主会话源变更提醒】…` 的 user 消息，放在事件正文之前。
6. `mode` 决定它是否持久：
   - `context`：`_temporary=False` → `turn_messages()`（`main_context.py:76`）把它写入 `main_context_turns`，后续每轮作为历史重发；
   - `temporary`：`_temporary=True` → 仅存在于当前请求，不落库。
7. `runs.trace.temporary_contexts` **不记录它**：该字段只覆盖 `wake_context()` 的临时注入和 one-shot；提醒属于唤醒消息，只出现在 `api_requests[].body.messages`。

实测（事件 3319，QQ「睡不着」）：第一次请求共 192 条消息，尾部顺序为：

```
… 检索资料 → 【此刻的内在状态】 → 【主会话源变更提醒】 → 睡不着【消息资料】…
```

该事件对应的 `main_context_turns` 第 464 号 turn 以提醒消息开头；提醒同时存在于事件 `meta` 中。

## 三、问题清单

### P1：turn 的起点依赖提醒是否存在

`wake_messages()` 把 `_active_event` 标在 `result[0]` 上（`runtime.py:353`）。没有提醒时 `result[0]` 是事件正文；有提醒时则是提醒消息。`turn_messages()` 依赖这个标记截取本轮消息。于是「本轮从哪里开始」隐式依赖一个可选消息，逻辑脆弱，阅读和修改都容易出错。

建议：显式区分「turn 起点」与「消息类型」，不要让可选消息承担定位职责。

### P1：补录路径会丢失注入上下文

正常完成的 turn 由 `turn_messages()` 从 `_active_event` 起截取，内容完整。但 `recorded_messages()`（`main_context.py:14`）在事后补录时只重建：

```
before + notices + main_event_message(event) + after
```

事件 `meta` 中的 `injected_context` / `history_context` 不会进入补录结果。当前大多数事件走正常路径，但这意味着两条路径并不等价，未来一旦触发补录就会出现上下文缺口。

### P2：同一事实两份状态、两套拼装逻辑

- 源变更提醒同时存在于 `events.meta` 和 `main_context_turns`；
- 实时拼装（`wake_messages` + `turn_messages`）与补录拼装（`recorded_messages`）是两套代码，规则已经出现差异（见上一条）；
- `_temporary` 同时承担「是否进入请求」和「是否持久化」两个语义，靠各处的过滤条件维持，容易漏。

建议：统一成一种上下文项结构，例如：

```python
{
  "role": "user",
  "content": "...",
  "source": "conversation.source_change",
  "scope": "request" | "turn",
  "persist": True | False,
}
```

由一处负责渲染、一处负责记录；`persist=True` 才写入 `main_context_turns`，`scope=request` 才进入 `temporary_contexts`。提醒、`injected_context`、`history_context`、环境更新都走同一结构。

### P2：事件详情的口径不清

- 「临时注入」只统计 `wake_context()` 的注入，不等于「本轮所有注入」；
- 永久历史、插件的持久注入、源变更提醒都没有明确位置；
- 唤醒卡片的 `display_text` 取第一次请求中最后一条 user 消息（`runtime.py:649`），因此正文之前的提醒不会出现在卡片上；
- 详情页消息按倒序只显示最近 10 条，192 条的完整输入实际上无法阅读。

### P3：同一 step 多条注入记录时会被少算

`temporary_contexts` 是数组，同一 `step` 可能有多条记录（例如多次调用 `wake_context()`）。前端 `injectionsForStep()` 和 `first_request_summary()` 都只取该 step 的第一条，计数和展示可能少于实际注入量。

### P3：展示与存储的耦合

`attach_display()`（`web.py:205`）在列表接口里即时调用 `event_message()` 重新渲染唤醒正文；而卡片正文又来自 `runs.summary.display_text`（首次请求处理后的内容）。同一张卡片的不同部分来自不同时间的两次渲染，若渲染规则以后调整，两者可能不一致。

## 四、建议的推进顺序

1. **先做可见性（不改运行时）**：在事件详情增加「本轮模型输入」视图，按真实顺序展示第一次请求的全部消息，并标注来源（永久历史 / 本轮唤醒 / 源变更提醒 / 临时注入 / 工具结果）；数据直接取 `api_requests[0].body.messages`、`temporary_contexts`、`main_context_turns`。同时把同一 step 的多条注入合并计数。
2. **再统一结构**：引入上述上下文项结构，替换 `wake_messages` / `recorded_messages` / `turn_messages` 三套拼装规则，让持久化与请求注入由字段决定，而不是由位置和过滤条件决定。
3. **最后调整卡片语义**：明确卡片正文代表「本轮模型可见输入」还是「事件正文」；若代表前者，应从 turn 起点（提醒或正文）截取，而不是取最后一条 user 消息。

## 五、验证记录

- 事件 3319：第一次请求 192 条消息；`temporary_contexts` step 1 有 1 条记录、含 2 条消息；工具 153 个；卡片计数 `临时注入 2 · 工具 153`。
- 事件 3319 的 `main_context_turns` position 464 以 `【主会话源变更提醒】` 开头，随后是唤醒正文。
- 事件 3317 为引入摘要前的旧记录，计数为空，符合「不回溯旧记录」的约定。

## 六、修复对应

| 问题 | 当前实现 |
|---|---|
| P1 turn 起点依赖可选提醒 | 本轮消息各自标记来源和是否持久化。正常落库按标记选取本轮消息，压缩以唤醒正文定位当前任务。 |
| P1 补录漏掉注入上下文 | 正常请求和旧记录补录共用事件消息构建器。两条路径使用相同规则保留源变更提醒和持久注入。 |
| P2 重复拼装及临时生命周期 | 事件元数据保存事件证据，已提交的 turn 保存模型历史。消息在请求组装时有明确的来源、作用范围和保留标记。仅下一次请求使用的内容不加入对话历史。 |
| P2 事件详情口径不清 | 新增「本轮模型输入」，按已存储的实际请求顺序显示全部消息。新请求按消息记录来源，旧请求缺少来源时明确标注。 |
| P3 同一步注入少算 | 计数合并同一步的全部新增临时注入。完整请求视图仍显示该次请求携带的全部消息。 |
| P3 卡片混用渲染结果 | 卡片使用事件正文；模型实际看到的正文、补充资料及提醒由请求详情展示。被吸收的事件也能打开所属运行。 |

来源标记由新请求记录，已有请求与事件审计数据保留。旧版本失败请求的上下文会在恢复时兼容读取。
