# System states

System properties are separate from calendars. Storage is in the framework SQLite tables `system_states`, `system_state_history`, `system_state_outbox`. A value is meaningful only when status is `valid`; `unknown` includes expiry and missing data, `unavailable` means the provider is unloaded. Last known values are retained for inspection, not asserted as current facts.

## Plugin API

```python
self.states.declare('online','Service online',type='boolean',access='readonly')
self.states.update('online',True,expires_at=time.time()+120)
row=self.states.read('my_plugin.online')
```

Full ID: `<owner_plugin>.<local_name>`. Types: string/number/boolean/json. `values` is an optional enum value-to-label dictionary; numbers may declare minimum/maximum. Access: readonly (only declaring plugin writes), readwrite (other plugins, Agent and console may write). `self.states.update` binds the caller's actual plugin ID, rather than accepting an owner override. `compute` optionally declares a synchronous computed value, maintained by the framework. Computations must be cheap and must not perform blocking I/O.

Read/list returns ordinary dicts: id, owner, name, type, values, access, minimum, maximum, description, value(any JSON), status(valid/unknown/unavailable), updated_at(Unix seconds), expires_at(Unix seconds or null), version(integer), metadata(dict). Updates accept optional expected_version and reject stale edits. Same-value refreshes update timestamps/expiry without emitting duplicate change events. Unknown status may be explicitly published with status='unknown'. Provider unload changes validity, preserving the value; re-declaration restores the provider, with expiry still respected.

## Tools, page and events

Manual properties are created and edited in the System States page or with `system_state(action='create'|'update',definition={name,type,values?,minimum?,maximum?,description?,value?,expected_version?},id='')`; delete uses action='delete'. IDs are stable `states.manual_<id>`. All public states include `origin='manual'|'plugin'`, with existing declarations defaulting to plugin. Manual declarations restore on restart. Definition edits cannot replace plugin declarations; deleting a property requires removing endpoint references first. REST uses POST `/api/system-states`, PUT/DELETE `/api/system-states/{id}`. Service endpoints may query selected plugin properties, but may update only manual ones, regardless of plugin readwrite access.

`system_state(action='list'|'get'|'set',id='',value=None,expected_version=None)` lists/reads/writes. Agent and console cannot bypass readonly. The built-in System States page lists live values and allows editing readwrite properties. Authenticated HTTP: GET `/api/system-states`, PATCH `/api/system-states/{id}` with `{value,expected_version?}`.

`states.changed.<owner>.<name>` payload is a dict: id, previous, value, previous_status, status, at, version, by. Runtime value and validity changes enter a persistent outbox, then the existing automation bus. Worker startup establishes the initial baseline while change publication is paused. Worker shutdown invalidates providers while publication is paused. Both phases still record values, validity and history, and existing outbox entries remain queued. Plugin enablement and reload during normal operation use the live change rules. Outbox delivery is at least once. Binding and event UID deduplication remains the automation runner's responsibility. Expiry transitions are reconciled about once per second. Declarations are soft, so bindings may refer to currently unavailable properties.

An event whose old and new values exceed the automation payload budget carries `values_omitted: true` and omits `previous` and `value`. The exact values remain in `system_state_history`, referenced by `history_seq` when available. The current state is still available from `system_state(action='get')`. The outbox retries failed delivery with a bounded delay and preserves the order of changes for each state. Other states continue to deliver independently. Invalid stored entries are retained for diagnosis, and failures are logged as `state.outbox.failed`.

## Conditions

`runtime.states.conditions(rules,mode='all',unknown='block')` returns `{matched:bool,items:list}`. Each rule is `{state_id:string,operator:'eq'|'ne',value:any JSON}`. `all`/`any` combines results; no rules means unrestricted. Unknown/unavailable/missing states use the explicit allow/block policy; `ne` must never accidentally allow an unknown value. Rules do not grant state write access.

Virtual Life has a structured condition editor in its page. Old DeepSeek gating migrates to `deepseek_balance.pricing_period == off_peak`, preserving its missing-state policy. Conditions replace the vendor-specific gate for manual, scheduled and autonomous activity. Optional trigger_on_match starts on false→true (checked every five seconds); first observation establishes the baseline. Automatic transition activities obey automatic enablement, active hours and daily allowance, and count as automatic activity. Manual activity still does not count. No model is called merely to evaluate a condition.

## Providers and migration

DeepSeek Balance declares readonly `deepseek_balance.pricing_period` (peak/off_peak). Its internal local-time loop computes immediately, at boundaries and periodically for validity renewal. No calendar subscription, model call or balance request is needed. The official pricing rule snapshot and known holiday coverage remain those documented by that plugin; uncovered dates publish unknown.

Virtual Life declares readonly `virtual_life.activity`. Affect dimensions use the same state store, e.g. `virtual_life.affect_vl_mood`. The affect API/UI remains a presentation adapter with backwards-compatible field names, not a second value store. Legacy numeric/text values and timestamps migrate on declaration; old history remains readable. Diaries remain calendar records.

Old calendar-state values are transferred idempotently; original object data is retained in state metadata. Known IDs map to the IDs above, other legacy IDs map to `calendar_legacy.<old_id>` and remain unavailable until a provider declares them. Old DeepSeek subscriptions are archived/disabled. Existing matching calendar-state bindings are translated to the new event IDs without discarding actions; scripts using the removed `calendar_state` tool must switch to `system_state`. Legacy affect tables are retained read-only for historical records. Source data and calendar documents are not deleted as part of migration.
