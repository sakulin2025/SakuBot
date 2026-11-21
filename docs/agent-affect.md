# Agent affect (global inner state)

The framework owns a main-agent affect service: named dimensions with provenance and bounded history, rendered passively into every main-agent wake. It is shared framework state, not plugin-private context: values survive plugin unload and restart. `runtime.affect` is the service; `Plugin.affect` is the per-plugin facade.

## Dimension kinds

A dimension must be declared before use, mirroring calendar states. Three kinds:

| Kind | Declaration | Storage | Update path |
|---|---|---|---|
| stored | `declare(id, title, minimum=0, maximum=100)` | `agent_affect` + history (latest 500) | `update(id, value, note)` |
| computed | `declare(id, title, compute=fn)` | none; in-memory last-good fallback | evaluated at render time only |
| text | `declare_text(id, title)` | `agent_affect_text` (≤500 chars) | `set_text(id, content)` |

Declaration fields: `id` (`[a-z][a-z0-9_]{0,63}`), `title` (1–60 chars), `description` (≤500 chars), numeric range for stored/computed (finite, min < max, default 0–100). One owner per dimension; re-declaration by the same owner updates metadata. Unloading a plugin withdraws declarations but keeps stored values, text and history.

`compute` must be a synchronous, fast, side-effect-free callable returning a finite number; the result is clamped to the declared range. Exceptions or invalid results fall back to the last successful value (null before the first success). Computed dimensions cannot be updated or cleared manually and emit no events on evaluation. Keep heavy work out of `compute`: it runs on every wake render and every console read.

## Plugin API

```python
self.affect.declare('mood', '心情')                          # stored
self.affect.declare('energy', '精力', compute=energy_now)    # computed
self.affect.declare_text('thought', '此刻想法')               # text
self.affect.update('mood', 72, note='和主人聊得愉快')         # by = plugin id
self.affect.set_text('thought', '想读完那篇关于潮汐的文章')
self.affect.read()      # all dimensions merged with declarations
self.affect.history('mood', limit=50)
self.affect.context_provider(lambda: '【附加状态】\n当前状态说明')  # optional, see below
```

`context_provider` registers a synchronous callable owned by the plugin. On every main-agent request the service calls it and appends its non-empty return value to the same transient message as the affect values; exceptions are ignored. Use `with_invocation=True` to receive the current invocation and scope the note to a relevant wake. The provider is withdrawn when the plugin unloads. It should return short plain text and must not perform I/O or model calls.

`update`/`set_text` are no-ops when the content is unchanged. Each effective change emits `affect.changed.<dimension>`: numeric changes carry `{value, previous, note}`, text changes carry `{text, previous_text}`, plus `{dimension, title, by, at}`. Clearing emits the same event with the new value/text null.

## Main-agent tool

System capability `affect` registers `affect_report` (audience: main only). State is maintained passively by plugins and computed dimensions; the tool is an exception channel, not a management routine: `list` reads all dimensions, `report` adds notes to stored numeric dimensions only (computed/text are rejected), `history` returns stored changes. The capability also declares the `affect.changed.*` trigger source for scripts.

## Wake environment

The framework sends one transient user message titled `【此刻的内在状态】` immediately before the active turn. Numeric dimensions show values and ranges, and text slots and notes are labeled separately. The same message ends with a fixed confidentiality line: the scores are the agent's own subjective state, must not be disclosed to anyone (including the owner), and may be expressed as feelings without quoting numbers.

Plugin-provided sections, such as `【作息状态】` while the virtual-life schedule says the agent is asleep, are appended inside this same message rather than injected separately. The opening block stays fixed within the wake. When a value or provider text changes before a later model request, the framework appends an updated block after the completed tool batch. These blocks stay out of persistent chat history. Legacy environment templates that reference `affect.summary` still load, and the old field now renders empty. Customized templates are preserved.

## Console API and UI

- `GET /api/agent-affect` — all dimensions (kind, value, text, provenance); `?history=N&dimension=<id>` returns stored history instead.
- `PATCH /api/agent-affect` — `{dimension, value, note}` for stored, `{dimension, text}` for text slots; recorded as `by='console'`. Computed dimensions are read-only.
- `DELETE /api/agent-affect/{dimension}` — clears stored value+history or text; the declaration (if any) remains.

The console shows the state under 智能体 → 内在状态: compact table with kind labels, manual edit (numeric or text), per-dimension history and clear. All endpoints require authorization and serialize through the config lock.

## Boundaries

- Affect is main-agent-scoped; plugin-owned agents do not read or write it through this service.
- The service never sends messages, wakes agents, changes models or touches persona/runtime state. Plugins decide what a change means; scripts bound to `affect.changed.*` decide whether to wake.
- Values, notes and text slots may contain private content; the wake line is visible to the main agent in every conversation source, so they must respect the same confidentiality rules as other context.