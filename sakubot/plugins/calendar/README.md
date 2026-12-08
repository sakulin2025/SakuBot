# Calendar and schedules

The built-in `calendar` plugin supplies UI, Agent tools, subscription providers and durable time-boundary events. `runtime.calendar` is the shared SQLite service; `Plugin.calendars` exposes the same object. Storage remains accessible to plugins when the calendar UI/scheduler is disabled; the calorie plugin requires calendar to be enabled for its tools and UI. This is independent of the existing timers plugin: calendars describe occurrences and emit events; timers execute explicit scheduled tasks.

## Storage and identity

The framework database `/data/sakubot.sqlite3` contains `calendar_objects`, `calendar_documents`, `calendar_outbox`, `calendar_fired`. No separate calendar database is required.

Object fields:

| Field | Type | Meaning |
|---|---|---|
| id | string | Stable globally unique ID; letters, digits, underscore, colon, hyphen, up to160 characters |
| kind | string | calendar / schedule / subscription / record / state |
| calendar_id | string | Parent calendar ID; calendar objects use their own ID |
| subscription_id | string | Source subscription ID; empty for manual objects |
| source_key | string | Provider's stable key; unique within a subscription |
| data | dict | Object-specific JSON body, preserving extension fields |
| version | integer | Increments on replacement |
| updated | number | Unix seconds |

A document is `{ref:string, namespace:string, key:string, value:any JSON, version:int}`. Missing documents read as `value=null,version=0`. `set` replaces, `merge` shallow-merges dicts, `delete` removes; `list` optionally filters ref and namespace. Optimistic `expected_version` is optional; `0` means create-only. Nothing imposes a mandatory plugin typing layer.

Reference conventions:

- Calendar, schedule, subscription, record: object ID.
- Year/month/day: `year:<calendar_id>:YYYY`, `month:<calendar_id>:YYYY-MM`, `day:<calendar_id>:YYYY-MM-DD`.
- Occurrence: `<schedule_id>@YYYY-MM-DD`, in the schedule timezone.
- Subscription category: `category:<subscription_id>:<category>`.
- `namespace=calendar,key=override` is reserved for instance overrides. Other namespaces belong to plugins/business features. Documents outlive source deletion and subscription refresh, so notes are not lost.

## Agent methods

All methods are also callable by scripts as `await tools['method']({...})`; consult current development documentation each time before editing a script.

| Method | Inputs | Result |
|---|---|---|
| calendar_manage | action list/get/save/delete/record_list/record_save; id?, data?, expected_version? | Object, array, or `{deleted:id}` |
| calendar_schedule | action list/get/save/delete/override; id?, calendar_id=personal, data?, expected_version? | Object, array, or versioned override document |
| calendar_subscription | action list/providers/get/save/delete/sync/import_ics; id?, calendar_id=personal, data?, expected_version? | Object, array, or provider list |
| calendar_state | action list/get/save/delete/set; id?, calendar_id=personal, data?, value?, expected_version? | State object or array |
| calendar_data | action get/set/merge/delete/list; ref, namespace, key, value?, expected_version? | Document or document array |
| calendar_query | start/end YYYY-MM-DD, optional calendar_id or date_value | `{start,end,occurrences,states,holidays,subscriptions}` |

`calendar_manage(save)` body: `{title:string,timezone:string='Asia/Shanghai',enabled:bool=true,...}`. `record_save` body: `{calendar_id:string,data:dict}`. Edits replace the body; fetch current data/version first and preserve fields you are not changing. Deleting a calendar requires clearing its objects/subscriptions first. Subscription deletion withdraws its schedules but retains source objects/documents for history.

Schedule body:

```json
{
  "title":"午间散步","description":"20分钟","start":"2026-11-18T12:30:00+08:00",
  "end":"2026-11-18T12:50:00+08:00","timezone":"Asia/Shanghai","all_day":false,
  "repeat":{"freq":"weekly","interval":1,"weekdays":[0,1,2,3,4],"until":"2027-01-31"},
  "reminders":[5],"category":"health","cancelled":false
}
```

`repeat.freq`: none/daily/weekly/monthly/yearly; interval positive integer default1; count optional positive integer; until optional inclusive date; weekdays 0 Monday through6 Sunday; exclude array of dates. Count counts scheduled positions before EXDATE exclusions. Monthly/yearly impossible dates are skipped rather than shifted. All-day end is exclusive; timed equal start/end is an instantaneous event. API query range is at most366 days apart. Recurrences retain local wall time under timezone transitions; ambiguous times use the first fold. No natural-language parsing, lunar recurrence, shared CalDAV writeback or meeting invitations are provided.

Occurrence fields: id/schedule_id/calendar_id/subscription_id/category/title/start/end/all_day/data/version. `data` contains the definition. Instance overrides use the occurrence ID and may change title/start/end/cancelled; they never modify the series. Attach unrelated instance notes under another namespace/key.

Subscription body: `{title:string,provider:string,params:dict,enabled:bool=true,refresh_seconds:int=21600}`; minimum refresh300 seconds. `providers` returns id/owner/name/parameters JSON Schema/categories/kind. Provider loss retains stored data but removes those occurrences from active queries and triggering; restore the owner plugin to resume. Sync failure preserves old objects and records `error,last_attempt`; success records `last_sync,coverage_start,coverage_end,source,source_version`.

The `china_holidays` subscription (provider `calendar.china_holidays`, categories holiday+makeup_work) is preinstalled into the personal calendar on first load. A persisted marker prevents recreating it after deliberate deletion.

## States

A state object must define its possible values before anything can change it: `{title:string,values:{value:title},current:string,previous:string,since:Unix seconds,next_change:ISO|null}`. `calendar_state(save)` replaces the definition; `current` must remain a defined value. `calendar_state(set)` switches the current value manually; undefined values are rejected. A value change updates current/previous/since and emits `state.changed`; an unchanged value is a no-op.

State providers are declared with `plugin.state_provider(key,name,evaluate,parameters=...)` and drive a state through a subscription whose `params.state_id` names the target state object. `evaluate(subscription, now)` may be async and returns `{value,next_change?,coverage_start?,coverage_end?,source?,version?}` or None when the current value is unknown (the state then keeps its last value). The scheduler evaluates enabled state subscriptions every tick, so the current value is always derived from the present time and survives restarts without replaying missed boundaries. State subscriptions produce no schedules; syncing one withdraws any leftover schedule objects from an earlier provider kind. `next_change` is stored at each change and is the next expected boundary.

- `calendar.china_holidays`: params.categories subset of holiday/statutory/adjusted_rest/makeup_work/weekend, defaults holiday+makeup_work. Official coverage2026–2027; unknown years expose `known=false,workday=null`. Preinstalled as subscription `china_holidays`.
- `calendar.ics_url`: params.url HTTP(S). Explicit sync or scheduled refresh streams the UTF-8 feed to a temporary file before parsing. HTTP redirects are disabled.
- `calendar.ics_snapshot`: params.content contains the complete UTF-8 ICS text as a JSON string. Use `import_ics` with `{title,content}`. Supplying an existing subscription ID updates that snapshot. Stable UIDs preserve schedule IDs and their documents.

ICS imports support VEVENT UID/DTSTART/DTEND, SUMMARY/DESCRIPTION, UTC/TZID, basic daily/weekly/monthly/yearly RRULE INTERVAL/COUNT/UNTIL, weekly BYDAY, EXDATE, CANCELLED. Unsupported recurrence constructs, DURATION and per-instance RECURRENCE-ID are rejected explicitly. Embedded alarms/custom VTIMEZONE definitions are not imported; use reminders/IANA timezone. No calendar source text is executed.

## Public plugin API

```python
self.calendar_provider('periods','Service periods',generate,
    parameters={'type':'object','properties':{}},categories=['busy','idle'])

# generate(subscription:dict, begin:date, end:date) may be async.
# Return {'items':[{'source_key':str,'data':schedule_body}],
#         'coverage_start':'YYYY-MM-DD','coverage_end':'YYYY-MM-DD',
#         'source':str|dict,'version':str}.
# Stable source_key is essential. A missing item is withdrawn only inside the
# provider's authoritative coverage; all attached documents are retained.

self.state_provider('mode','Device mode',evaluate,
    parameters={'type':'object','properties':{'state_id':{'type':'string'}}})

# evaluate(subscription:dict, now:datetime) may be async.
# Return {'value':str,'next_change':ISO|None,...} or None when unknown.
# The target state object (params.state_id) must already define the value.

service=self.calendars
service.ensure_calendar('example','Example')
service.ensure_state('example_mode','Example mode',{'on':'开','off':'关'})
row=service.save('record',{'example':1},calendar_id='example')
service.document(row['id'],self.id,'analysis',action='set',value={'tags':['ok']})
```

Provider declarations are withdrawn automatically on plugin unload/reload. The shared service is intended for short synchronous storage operations on the runtime event loop. Do not await while holding a database transaction. Providers await network work before the transactional application of results.

## Events and multi-action binding

Each source may have multiple bindings, with independent binding ID+event UID deduplication and failure policy. Adding a binding omits its ID; editing supplies its ID. Existing per-script concurrency skip/merge settings still apply. Mattermost slash commands manage only their own generated binding, leaving independent bindings untouched.

| Event ID | event.data fields |
|---|---|
| calendar.object.created/updated/deleted.<calendar_id>.<object_id> | object: complete object above |
| calendar.schedule.created/updated/cancelled.<calendar_id>.<schedule_id> | object: schedule object |
| calendar.occurrence.starting/started/ended.<calendar_id>.<schedule_id> | occurrence: instance above; due_at: Unix seconds; reminder_minutes: integer for starting, null otherwise |
| calendar.subscription.updated.<subscription_id> | subscription_id:string,count:integer |
| calendar.state.changed.<calendar_id>.<state_id> | state_id,calendar_id,value,previous strings; at Unix seconds; next_change ISO or null |
| calendar.subscription.failed.<subscription_id> | subscription_id:string,error:string error type |
| calendar.data.changed | ref,namespace,key,action strings |

Use wildcard segments to bind a calendar, series family or all occurrences. All sources are soft declarations. Large source data may be omitted from event.object.data or occurrence.data with `_omitted=true` and payload_truncated=true; fetch the actual object with calendar_manage(get). Changes use a persistent transactional outbox. Time boundaries use durable deduplication; a new scheduler establishes a baseline, restarts catch up at most15 minutes and do not replay older missed reminders. Mutations remain stored while the calendar plugin is disabled; pending object-change events drain when it is re-enabled. No automatic Agent wake or message is created without an event binding/listener.

## Calorie migration

Existing `/data/plugin_data/calorie_calendar/calories.sqlite3` is read once, in read-only mode. Original entry IDs, timestamps, descriptions, kcal and confirmation states migrate atomically into the framework DB. Record ID is `calorie:<original_id>` in calendar `calories`; the public calorie tool still returns its original entry ID. Daily confirmation is `day:calories:<date>` / namespace `calorie_calendar` / key `confirmation` / `{confirmed:bool,updated:number}`. A migration marker prevents repeated import. The old database is retained untouched; it is no longer written. Existing UI/tools/events remain, and editing never resets confirmation. Use calorie tools for meal uniqueness and reporting rather than editing their raw documents.

## Official sources and DeepSeek subscription

Chinese annual arrangements: [2026 notice](https://www.beijing.gov.cn/zhengce/zhengcefagui/202511/t20251104_4258873.html), [2027 notice](https://www1.xinhuanet.com/politics/20261105/f90cd6ad4df94ab4833b141e52ccfc13/c.html). Statutory dates distinguish legal holidays from the full adjusted rest interval.

`deepseek_balance.peak_periods` is a state provider declared while DeepSeek Balance is enabled. It presets state object `deepseek_pricing` (values peak/off_peak) and migrates older subscriptions: leftover peak schedules are withdrawn and params become `{state_id:'deepseek_pricing',holiday_policy}`. holiday_policy statutory(default) or arrangement. Official pricing rule checked2026-11-17: Beijing Mon–Fri09:00–12:00 and14:00–18:00 excluding Chinese statutory holidays; all other periods off-peak. Weekends are off-peak even if a Chinese makeup workday. statutory follows the literal legal-date wording; arrangement excludes the entire official holiday interval. No rule is invented outside known holiday coverage; unknown years leave the state unchanged. Peak/off-peak are state changes, not schedules; bind `calendar.state.changed.personal.deepseek_pricing` for reactions. The provider is a versioned rule snapshot, not a live billing promise; official changes require updating the provider. It neither queries balances nor switches models. `deepseek_pricing_period(at?,holiday_policy?)` returns current known/category/start/end/holiday/source/rule_version and next_change (null when coverage is insufficient).

Source: [DeepSeek official pricing](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/).

## Presentation visibility

Schedule data and instance overrides accept `visible: bool`, default true. Hidden instances remain available to calendar_query and time-boundary automation, but the management calendar and schedule list omit them. This is a presentation property, not enabled/disabled. DeepSeek peak periods currently use a state provider rather than rendered schedules.

<!-- native-skills:start -->
业务函数使用 `skill_search → skill_read → skill_tool(skill,func,args)`，直接执行，不需要工具加载。逐步交互工具以插件或 MCP 服务器为单位，通过 `tool_search → tool_load(type,id)` 整组加载。
<!-- native-skills:end -->
