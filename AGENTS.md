# SakuBot Agent Handoff and Working Instructions

This file records the owner's standing requirements and the current architectural decisions. Read it before changing this project. New explicit instructions from the owner override this document. Inspect the current implementation rather than treating historical version numbers, examples, or this file as an API specification.

## Working with the owner

- Communicate with the owner in concise Chinese. This handoff document is intentionally written in English.
- Treat requests to implement or fix something as authorization to complete the change and deploy it. Do not stop at a proposal when implementation has been requested.
- When the owner explicitly asks for analysis, planning, or an explanation without changes, remain read-only.
- Resolve routine implementation details yourself. Ask about actual ambiguities, conflicting requirements, unavailable credentials, or a genuinely destructive choice before performing the dependent action.
- Give short progress updates during substantial work. Explain findings and remaining work without repeatedly asking for permission.
- Prefer small, cohesive modules and shared services. Do not pile unrelated logic into large runtime methods or add duplicate abstraction layers.
- Preserve unrelated uncommitted changes. Do not reset the repository or overwrite another deployment's independent changes.
- Do not commit, push, publish an image, or create a release unless explicitly requested. When requested, carry it through and report the actual outcome.

## Testing and local deployment

- Before deployment, targeted tests may cover the changed functional logic. Use isolated test data and mock external integrations as needed.
- Deploy completed application changes locally. Source inspection and the production builds needed to deploy may run beforehand.
- Frontend page testing, including browser walkthroughs and layout or appearance checks, may only run against the successfully deployed local application.
- Keep tests free of real external side effects. Do not call model providers, fetch gallery pushes, send messages, click callback buttons, operate devices, or upload/download real files as part of testing unless the owner explicitly requests those actions.
- Necessary investigation of a reported incident is allowed: inspect existing logs, configuration, deployment metadata, and relevant stored records. Do not turn diagnosis into unrelated functional testing.
- Report build results, deployment status, and the checks actually performed.

## Source and deployment locations

The following are observed deployment locations, not universal defaults for released installations:

| Purpose | Location |
| --- | --- |
| Local source repository | `/Users/sakulin/KeepCoding/sakubot` |
| Local operational Compose | `/Users/sakulin/ContainerService/napcat/docker-compose.yml` |
| Local runtime data | `/Users/sakulin/ContainerService/napcat/data/sakubot` |
| Local shared files | `/Users/sakulin/ContainerService/napcat/data/share`, mounted at `/share` |
| Remote server | SSH alias `192.168.31.230`, user `lab` |
| Remote operational Compose | `/repo/docker-compose/sakubot/compose.yml` |
| Remote source mirror | `/repo/docker-compose/sakubot/source` |
| Remote runtime data | `/repo/docker-compose/sakubot/data` |
| Application container and local image tag | `sakubot`, `sakubot:local` |
| Container data and application roots | `/data`, `/app/sakubot` |

- Current owner override: implement and deploy changes locally only. Update the local repository and local deployed application; do not synchronize or deploy to server 230 until explicitly requested again.
- Inspect the actual Compose labels, mounts, source differences, and image architecture when needed. Do not assume the two deployments have identical files or infrastructure.
- Preserve configuration, credentials, databases, workspace files, plugin state, and unrelated services. Recreate only SakuBot when a container rebuild is necessary.
- Built-in changes must survive container recreation through an updated image. External plugin changes must update the installed data-volume copy as well as the repository source; hot reload is appropriate when sufficient.
- Documentation-only changes normally need source synchronization, not an application restart.
- Deployment helper scripts in `/tmp` are session conveniences, not maintained release tooling. Do not depend on their continued existence or blindly reuse an old file list.
- Do not copy private runtime data into Git, an image, or a deployment archive. Do not print tokens or passwords unless the owner explicitly asks for that specific credential.
- Keep the local `start.sh` untracked and ignored. The repository's public `compose.yml` uses `ghcr.io/sakulin2025/sakubot:latest`; the operational local service declaration lives in the NapCat Compose.
- Release images are Linux containers. Preserve existing architectures when publishing a multi-platform tag; never claim a failed push succeeded.
- Do not leave duplicate external copies of plugins that have become built-in. Built-in code takes precedence over a same-name `/data/plugins` copy; stale copies have previously misled the Agent.
- Avoid accumulating unnecessary backup directories. Never delete normal application data as part of cleaning obsolete plugin code.

### Local proxy caveat

The local proxy is now the `ls-nginx` container, not the old Nginx Proxy Manager installation. Its configuration is under `/Users/sakulin/ContainerService/core-service/data/nginx`.

SakuBot's site must resolve Docker container DNS dynamically. A previous static `proxy_pass http://sakubot:6190` retained an obsolete container IP after recreation and caused HTTP 502. The site currently uses Docker DNS `127.0.0.11` with a variable upstream. Preserve this behavior; do not hardcode the current container IP or overwrite server 230's different proxy setup.

## Versioning and releases

- Framework version is `MAJOR.MINOR.PATCH` (SemVer). MAJOR is a major or breaking release; MINOR is a feature update or plugin API update; PATCH is a bug fix, frontend update, or any update that does not affect the API.
- `sakubot/__init__.py` (`__version__`) is the authoritative version. Keep `frontend/package.json` and both version fields in `frontend/package-lock.json` identical; update the current-version marker in `README.md` and the applicable-version line in `docs/plugin-development.md` when releasing. The publish workflow validates the code versions and rejects a release tag that already points to another commit.
- `.github/workflows/publish.yml` is manual (`workflow_dispatch`): after both architecture builds and the manifest check succeed, it publishes `sha-<commit>` and `latest`, then creates the formal GitHub Release `v<version>` with auto-generated notes. Never create a release for a failed or partial image push.
- SakuBot checks the latest GitHub Release for the repository on demand with a 6-hour success cache and 30-minute failure cache. The overview shows a notice below the greeting only when a newer formal version is available; it links to the release page and can be ignored per version. Ignored versions are stored server-side in SQLite KV.

## Workspace tools

- Workspace file and Shell tools are permanent `core` tools; no tool loading is needed. Preserve Agent visibility and authorization.
- `workspace_list_sources` and `workspace_switch` inspect and select Shell destinations. Selections are local to an Agent run. An explicit `workspace_id` applies to one command. The container is `local`. File tools and artifact publishing use the local shared file area.
- Plugins replace their own source declarations through `manage_workspaces`. SSH supplies authenticated connections and handles SFTP via `ssh_file(workspace_id=...)`. The framework handles commands and keeps background jobs bound to their original target.
- Model-facing `workspace_shell` requires `command` and a one-line `description`. `wait_seconds` is optional, defaults to 10, and accepts 0–30. At the wait deadline the same process continues in the background and returns its job `id`; 0 returns immediately. Total `timeout` is independent (default 3600, maximum 604800 seconds).
- `workspace_shell_wait(id, message, wait_seconds=10)` replaces model-facing status. It validates the job, submits the required message through the same configured main-conversation response route as `message_send`, then waits. It is for the main Agent. Do not send the same message again.
- Do not retain workspace_shell_run/start/status aliases or silently adapt automation calls to an old Shell protocol. Update affected saved automation scripts explicitly and save new revisions. Programs may use Python file/process APIs for synchronous automation; Agent tools use the new interface. Short commands that already returned their result do not generate another completion wake; detached work retains completion notifications.

## Code discovery

If the repository root contains `.codegraph/`, use CodeGraph before grep, find, or opening implementation files to locate/understand code. Use its MCP exploration tool when available, or `codegraph explore`. If no index exists, skip it; indexing is the owner's decision. Otherwise prefer `rg` and `rg --files` for searches.

## Frontend requirements

- Use Vue 3 components and the shared SakuBot UI library. Build actual reusable components rather than disconnected page-specific CSS wrappers.
- All visible UI colors must use the global light/dark palettes. Support light, dark, and system themes, including chat bubbles, composer, popovers, tables, and plugin pages.
- Do not add descriptive paragraphs, explanations, declarations, tutorials, or implementation notes to views. Keep titles where needed, field labels, values, statuses, concise validation errors, and actions. A specific later request for field guidance or examples overrides this rule for that field.
- Do not restore the large title at the top of each page.
- Keep layouts consistent, reasonably dense, and responsive. Use compact tables for Agent management, not oversized sparse cards.
- Keep the global header fixed. Give core and iframe plugin pages consistent usable heights and scrolling behavior, including nested tabs.
- Move isolated action rows such as refresh/new-device/new-task to a fixed bottom-right action area.
- Configuration pages such as runtime settings and Mattermost connection settings use a centered single column with a maximum width. Keep one floating save action, highlighted while changes are unsaved.
- Dialogs must not dismiss on backdrop clicks or Escape. Use explicit close/cancel/complete actions.
- Select controls are custom dropdown components, not native browser selects with cosmetic styling only.
- Plugin cards: status tags on the left, icon-only actions on the right. System capabilities are not plugin cards. Keep accessible action names and tooltips.
- Plugin toggles take effect immediately, without a save step. Refresh the registered pages, routes, tools, and Agents accordingly.
- Plugin pages and routes must be declared by plugins. Do not hardcode plugin pages into the core router and hide them with enablement checks.
- Navigation uses the intelligence section for models, Agents, plugins/tools, and runtime settings. Agent/persona management and plugin/skill/MCP management use internal tabs. Optional built-in plugins are in a collapsed accordion. Skills use a card grid. Timed Tasks groups timers, arrangements, and calendar views. Playground groups workspace, public endpoints, the state table, script programs, trigger bindings, and script executions. The event center belongs to Activity Center.
- The System Features group contains native console routes for system management panels; never register them as plugin pages or embed them in iframes. Use the shared segmented tabs in native console views. In Playground, tab dividers separate Workspace and Public Endpoints, the State Table, and the three script tabs. Actual plugin pages still declare their own routes and groups. Network search is named Network Search rather than the old generic networking label.
- The overview presents the greeting and scheduling status, the optional update notice (ignore this version / release notes link), initialization, planning frequency, today's upcoming plans, and active random arrangements in that order. Planning frequency is collapsed by default and shows the configured interval. Keep the GitHub link at the bottom. Context usage and confirmed manual compression are in Settings → Context.
- The global header's 自主规划 switch controls arrangement scheduling. Manage the main Agent's enabled state in Agent settings. When the main Agent is paused, disable the chat composer and show its red glow.
- The chat page fills the space outside navigation/header. Its composer is a floating blurred card with an auto-growing input and the send button at the bottom right.
- Do not restore chat-header status tags, a web-sync toggle, an avatar, or a refresh button.
- Wake content is always fully visible. Do not show model-request cards in the chat flow.
- Tool calls appear inline as an icon plus function name, grouped under a tool-call heading. Show the latest three by default, with an option to show all. Clicking opens a detail dialog, not an inline parameter expansion. Show an error badge only for errors; show duration only after ten seconds. Animate the running function name.
- Tool declarations may provide `ToolDisplay(label=..., matched=..., icon=...)`. Chat uses the stored presentation for live and historical calls, with the tool ID as the fallback and in the detail dialog. Render the default label on start. Update it after authorized tool or target resolution, independently of the execution outcome. Gateway tools report authorized target metadata to the registry. Do not reconstruct presentation from tool IDs, raw arguments, or output.
- Preserve actual chronological ordering across absorbed messages, tool calls, and explicit message sends. `message_send` is a sent-message boundary, not a displayed tool call.
- Wake details default to a lightweight view of the original message, its packaged wire messages (including message metadata and attached details), and temporary injections from the first request containing that wake. Fetch only the projected fields; never rebuild actual messages from current templates or load the full trace for the default view. An Advanced Details entry loads the existing full detail on demand, retaining structured visualization, JSON, actual message order/provenance, tool definitions, requests and results. Individual request previews are newest first, initially ten, with an option to show all. Event cards show the event body.
- Support simultaneous logins. Persist credentials per browser, attempt automatic reauthentication, and clear remembered credentials on explicit logout.
- Avoid overlapping polling, repeated route registration, and stale responses overwriting newer session/configuration state. Preserve the single-flight polling and revision-based refresh behavior.

## Core Agent and context model

- There is one main Agent and one shared main conversation. Do not reintroduce separate per-group main histories or QQ-specific startup requirements.
- Web chat is always synchronized and remains usable without QQ/Mattermost. External conversation connections are optional plugins and may be unavailable without blocking the main Agent.
- Plugins dynamically declare reusable singleton Agents. The same declaration returns the same instance; different Agents may run concurrently, while one Agent serializes its own work.
- Clear-context preserves tools/callbacks; reset interrupts current and queued work and clears context while retaining configuration. Unloading a plugin or withdrawing a declaration invalidates old references.
- Agent configuration resolves explicit override, then plugin defaults, then global defaults. Persona visibility controls which plugin capabilities are exposed. Do not revive obsolete per-session function permissions or collaboration permission layers.
- Explicitly disabled tools must include system, plugin, and temporary tools. QQ's response-judgment and summary assistants must remain tool-free.
- Context compression is a global runtime setting, not distributed per-Agent configuration.
- Main conversation activity uses the whole run lifecycle: `get_agent('main').on('started'/'finished', callback)`. `finished` follows response delivery, history persistence and terminal handling, including failure/cancellation; absorbed messages do not start separate runs. `runtime.main_activity.snapshot()` is the authoritative clock; forks, other Agents and compression maintenance do not reset it.
- Keep stable framework and persona rules in a stable prefix. Put capability and skill documentation in on-demand tools and skills. Put changing source data, time, retrieved memory, and temporary requirements near the current task. Freeze wake-time information within a wake; exact current time remains available through tools.
- Use the centralized injection ordering and provenance mechanism. Require a concrete reason tied to the current wake before injecting a temporary message. Do not automatically add general plugin instructions, workspace agreements, skill indexes, current source routing summaries, or unrelated state to each wake.
- Message trailers use the shared `message_tail` category/field protocol (`info`, `source`, then custom categories). Compare full snapshots of adjacent business messages in actual admission order, independently per Agent; assistant/tool/temporary rows do not advance the baseline. Omit unchanged fields and empty categories. Missing fields/categories remove their baseline entries without emitting a clearing marker; reappearance is sent. Framework time belongs to `info.time`; keep event IDs internal. Freeze the rendered message and decision on actual request capture, persist trailer metadata, and restore full categories when compression removes required anchors. Lightweight wake details project the recorded decisions, including omitted fields; never infer them from current templates.
- Separate summary-Agent instructions from main-Agent instructions. External-message response requirements must be prominent temporary requirements, not buried in permanent history or copied from the summarizer's prompt.
- Persist model-facing history and completed tool pairs consistently. Live wake assembly and history recovery share the same event message builder. Keep persistence and provenance explicit on each model message. Do not silently discard history or split an assistant tool-call batch from its results.
- Main web history must remain visible even when external result delivery is disabled. Per-wake `send_result_to_source` is temporary; web-originated and external-message-response wakes default to false. Preserve the existing report enable/disable tools under their current names rather than assuming historical names are still current.
- Conversation output follows the current conversation source. Source changes occur when a wake is activated, or when the Agent explicitly changes the source. Web input and background events do not invent a new external source. Source-change reminders compare against the last activated main-wake source, not the persisted response route changed by background effects; explicit message_select_source can remind without advancing that baseline. Catalog/exposed source items include persisted `last_used_at` (selected/activated/durably delivered; legacy inferred from activated wakes and sent deliveries). Only trusted sources can be fallback targets. Switching to an effective fallback target skips the source-change notice. Conversation sources expose `fallback` with precedence managed `conversation_source_fallback` override > plugin declaration default > `false`; QQ private and Mattermost `manual` main sources default to true.
- Auto-fallback applies only to each run's first actual final-content delivery: silent sends, fixed `reply_target` deliveries and bracket/similar-filtered messages do not consume it. If the Agent explicitly switches the source with `message_select_source` before that first actual delivery, auto-fallback is suppressed for the run, leaving the manually selected source and reply location intact (failed delivery still updates source invalidity). Any successful multipart part counts as success; only total failure retries the whole part group in descending `last_used_at` order (unknown last, stable ties) over enabled, non-invalid `fallback` sources, skipping unavailable candidates without invalidating them. Failed first/candidate sources enter a process-local invalid set cleared by that source's next successful delivery and never block wakes, explicit `message_select_source` or manual selection. Exhausting candidates sets the response source to empty and clears the live reply location without throwing to the Agent; fallback switching emits no source-change notice and never updates `last_wake_source`.
- Temporary wakes are requested through `receive_main(..., temporary=True)`. Their events are marked `temporary_wake`, always queue, and are neither absorbed by normal runs nor absorb other pending wakes while active. A temporary wake switches to its declared source, suppresses auto-fallback for the entire run, and on completion/failure/interruption silently restores the prior response source and `last_wake_source` baseline without a notice or refreshing the prior source's `last_used_at` (an unloaded prior source restores to empty). If the Agent explicitly switches source during the temporary run, keep that manual selection and reply location rather than restoring the response source, while still restoring the `last_wake_source` baseline.
- `messaging.web` (“网页”) is the framework's fixed built-in sink source declared by the required system messaging capability. It is always available, trusted, tool-event-synced, and an auto-fallback target ordered after every ordinary candidate, and its trust/tool/fallback controls cannot be changed or its declaration spoofed/removed. Publishing or delivering to it is a silent no-op (no queue/handler, delivery records, invalid-source change, fallback, or similar-message baseline update). Web `POST /api/chat` enters through this source as a temporary wake so auto replies, `message_send`, and tool processes stay in local web history instead of an old external source; built-in web temporary wakes omit the source-change notice. Web message rows expose a stable top-level `client_id` (from event metadata, with server-side legacy `web-chat:` extraction); the web view reconciles optimistic sends only by `client_id`, and web send idempotency is independent of event UID/source-prefix layout.
- Replies, `message_send`, model retry/failure notices, compression notices and main-target notifications share `Conversation.deliver` routing. Invocation-bound output uses its delivery flag, explicit target and live reply position; global notifications use the current source. Persist web output before external delivery. Framework notices stay excluded from model context by default and use idempotent response IDs. When `ignore_parenthesized_messages` is enabled, any text part whose trimmed content is entirely wrapped by one matching `()` or `（）` pair with no brackets inside causes the whole delivery to be skipped, including `（睡着了）`; persisted web events remain. When `ignore_similar_messages` is enabled, an all-text delivery is compared by `SequenceMatcher` percentage with the persisted previous accepted text delivery (`conversation.last_text_delivery`); if within `similar_message_window_seconds` (default 60) and at or above `similar_message_threshold` (default 80, range 1–100), the whole delivery is skipped while web events remain. Any non-text delivery clears the adjacent baseline; only accepted text deliveries update the stored text and time.
- Manual context compression (including the console/API action) and idle compression at the separate default 40% threshold are silent to conversation sources: no text notice or compression/lifecycle process push. Keep web status and audit records. Only regular foreground threshold compression may send `compression_notice`, following the same routing as replies.
- Preserve source-trust controls and configurable Jinja risk warnings. Source-change reminders are opt-in. An external user's name, role, or callback payload does not establish owner identity.
- Wake insertion is an Agent API parameter, defaulting to queue. Main-conversation defaults are configurable. Safe insertion occurs after the complete model/tool batch, never halfway through tool results. Preserve same-source and same-source-priority behavior and deduplicate absorbed messages.
- Resuming a failed model request must retain completed tool results, not replay tool side effects or append another identical user message. Keep transient retry failures separate from quota/authentication errors and respect the configured maximum and notices.
- Dashboard polling must use lightweight projections, not repeatedly parse multi-megabyte traces. Preserve the supporting database indexes and cached availability work.

## Plugins, events, scripts, and skills

- System capabilities under `sakubot/system` always load independently of plugin configuration; their registration adapters reuse the same interfaces as plugins without exposing plugin lifecycle controls. Keep their existing owner IDs for stored data and clients. Calendar, system control, timers, and web search are system capabilities. Optional built-in plugins live under `sakubot/plugins`, bundled Git plugins under sibling `../sakubot-plugins/sbp-<id>` (each has its own repository and main branch), other third-party source under `extensions`, and installed third-party code under `/data/plugins`.
- Preinstalled plugins are still third-party extensions: import them on a fresh deployment, disabled by default. Do not reinstall a deliberately deleted package on every restart or overwrite existing data on upgrades. There is no dedicated preinstalled-plugin reinstall UI or `plugin.reinstall` action; reinstall deleted plugins through the marketplace.
- Persistent data belongs under `/data`, including plugin data, workspace, skills, and installed plugins. Plugin removal/reload must release owned subscriptions, routes, Agents, tools, and skill declarations.
- Plugin settings forms are publicly declared. Missing required settings produce a pending-configuration state. Settings must remain editable while the plugin is disabled. Preserve secrets when a blank field means keep the saved value.
- Tools are the exposed callable methods. Script calls use globally unique method names without an extra plugin ID.
- Script entry points use ordinary dictionaries, currently `main(ctx, event, tools)`. Do not restore the abandoned strict typing/Pyright/generated-contract system, mandatory return annotations, or hard-save overrides.
- Types, fields, examples, and return semantics still need clear documentation. Documentation is guidance, not mandatory payload typing enforcement.
- Every script creation or edit must consult the current plugin documentation and skills again, using the current development-documentation tools. Agents must not guess interfaces from memory or previous experience.
- Event declarations are soft: bindings can reference undeclared concrete IDs or wildcard sources. Both named event IDs and wildcard patterns may have multiple independent bindings. Deduplicate by binding ID plus event ID, never by source alone.
- Support direct wake bindings with configurable prompts as well as scripts. Prefer generic event families over declarations tied to only one device/entity.
- Temporary listeners support one-shot/continuous modes, expiry, and optional blocking of newly triggered automation scripts. They participate in subscription demand even without a permanent script binding. Do not cancel already-running scripts as a side effect of listener blocking.
- Plugins should use the shared trigger-consumer API when deciding whether to subscribe/poll. Looking only at persistent script bindings breaks temporary listeners.
- Skills load on demand from metadata, then full text and references. Plugin-owned skills follow the plugin lifecycle and persona visibility; their management UI is read-only.
- **Mandatory file policy:** Plugins must never introduce their own maximum file size for uploads, downloads, received media, outgoing attachments, storage, or file transformations. This rule applies to built-in, preinstalled, community, and Agent-generated plugins, both in the backend and in the management UI. Do not reject files based on byte length, Content-Length, encoded length, or estimated size. Stream file data to disk or its destination, remove partial files after errors, and propagate the upstream service's actual rejection. Pagination, presentation output budgets, format validation, protocol control-message checks, and framework package-processing controls apply to their own operations.
- Workspace files are shared and persistent across Agent resets. Preserve atomic writes, conflict handling, path handling, streaming, and cleanup. Shell runs in the SakuBot container, not implicitly on the host.
- Long-term memory requires an enabled, healthy Embedding model from the framework. Do not restore keyword fallback. Automatic semantic recall uses only the original event text or direct wake goal; exclude packaged message metadata, attached details and injected context from the query. Batch original texts in event order. Keep semantic recall temporary to the wake, support explicit memory/retrieval, automatic extraction, and document ingestion. Warn before switching models and rebuilding indexes.

## Integration-specific decisions

### Mattermost

- Dynamic services live in `runtime.apis`; see `docs/dynamic-api.md`. The unified API page and `api_endpoint` share manual endpoints. `manage_apis` declarations are plugin-owned and read-only in the framework. Endpoints that require authentication use the same console management token as `Authorization: Bearer`, never a separate service key.
- Manual modes are event/state_update/state_query. Event wait responses require explicit `api_respond`, associated with the actual trigger execution; script return is execution output only. Waiting requests must not be merged/skipped. External API writes are restricted to origin=manual properties, even if a plugin property is readwrite.
- Mattermost keeps webhook configuration, tools, old URL credentials and sources. New requests use framework ingress; legacy pending outbox entries and dedup receipts must remain usable.

- The Agent can call the native API through `mattermost_request`. `mattermost_send(body=...)` sends the native post body without convenience splitting, trimming, or thread inference; convenience arguments and native body are mutually exclusive.
- Do not restore the removed dedicated button-registration system. The Agent constructs native button/menu payloads and creates generic callback URLs with `mattermost_webhook`.
- Generic Webhooks receive arbitrary supported request data and emit events. The URL is a capability, not proof of the user identity asserted in the payload. Do not require a pre-registered Bot message to accept a generic callback.
- Slash commands remain plugin-managed, with automatic registration/token handling. Callback base addresses must be reachable by the Mattermost server; a Mattermost server URL is not a SakuBot callback address.
- Channel modes are `manual` (manual main source), `event` (event source), and `main` (Agent-manageable main source). Migrate legacy effective-channel IDs to `manual`.
- `mattermost_channels` must not create, change, downgrade, or delete a manual entry. The administrator's management page can edit all modes.
- Event channels emit `mattermost.channel_message.<channel_id>`, excluding the Bot's own messages, without automatically waking or switching the main source. Explicit event mode takes precedence over automatic direct-message discovery.
- Channel configuration cards show the fetched name or Anonymous Channel and mode selector on the first row, then ID input and delete action on the second row.
- Thread/root-message tracking is an internal reply position, not a separate main source. The latest actually absorbed message determines the position. Explicit source switching clears it. Preserve the root-message context and explicit `thread_id` behavior.
- Reaction events are scoped by channel and exclude the Bot reacting to itself. Existing reaction actions are provided by the native post-action tool.
- `mattermost_file` has no plugin-imposed upload or download size cap. Downloads stream to temporary files and do not overwrite existing targets; uploads use file streams. Remote-server, proxy, timeout, and storage limits still apply.

### QQ

- Support selecting NapCat or SnowLuma with separate saved connection settings. Show compatibility target versions as guidance, not hard version gates.
- Reconnection uses exponential backoff capped at two minutes; do not flood disconnect logs.
- QQ owns its message archive, image interpretation, and external-message-response logic. Do not move QQ-specific message processing back into core runtime settings.
- Preserve the configured external-response templates, Jinja requirements, and separate tool-free judgment/summary Agents. Avoid overlapping external-response subscriptions and declared main sources.
- Tool-process forwarding sends only the start notice in the owner's requested hammer/function format, subject to process-sync and per-wake delivery settings.

### Gallery and Home Assistant

- Gallery push acquisition emits image ID arrays, not image bodies. Preserve the outbox, acknowledgement, quiet hours, event-consumer checks, and independent push target.
- Gallery intervals use feedback-biased randomness: full acquisition favors shorter delays, partial/empty acquisition favors longer delays, within configured bounds. Persist actual attempted/received counts; do not infer them from the configured maximum.
- `gallery_push_now` advances a check only when more than ten seconds away; avoid parallel duplicate acquisition. `ignore_quiet` bypasses quiet hours for that one check, not the global setting.
- HA manual text is shared user memory/instructions, not a per-session authorization ticket. Do not restore the old exact-action/session preauthorization mechanism.
- The unrestricted `ha_api` tool is an explicit exception: its description and skill require the owner's explicit request or permission for its use.
- HA event user metadata is best-effort: stable `user_id`, display name `user_name`, and login `username`. Missing metadata stays null. Never borrow the previous state's actor or interpret a display name as owner authorization.
- Preserve existing plugin-specific behavior unless the current task requests a change. Examples include HA room/ignored-entity filtering, calorie-day confirmation as a completeness flag that survives edits, and notification/task behavior targeting the single main conversation rather than obsolete ambiguous private/group destinations.

## Handoff discipline

Keep this document current when the owner changes a standing requirement. Record limitations truthfully in the completion message. Do not turn a documentation task into an unsolicited deployment, Git push, permission redesign, or external-service test.

## Calendar integration

- Built-in `calendar` owns the calendar UI, provider declarations and durable time-boundary scheduler. Shared storage is `runtime.calendar`, exposed to plugins as `self.calendars`; avoid singular property names that collide with existing plugin methods.
- Objects and arbitrary namespaced documents live in the framework SQLite database. Stable object/source/occurrence IDs retain attached data across subscription refresh. Refer to `docs/calendar.md` before using the API.
- Calorie data now uses the `calories` calendar. Its old SQLite file is retained read-only after an idempotent import; never reset confirmation on record edits, never resume writing the legacy database.
- The `china_holidays` subscription is preinstalled once. Preserve the marker that prevents recreating a deliberately deleted subscription. Never invent unknown-year holiday classifications.
- DeepSeek pricing uses the independent system state service described below. The provider uses the official rule snapshot and known holiday coverage without calling balance/model endpoints or automatically changing models.

## Virtual wake (temporary agent forks)

- `await self.virtual_wake(goal, agent="main", temporary_context="", timeout=600, visible=False)` runs a one-shot fork of any declared agent (including main) and destroys it afterwards. Fork IDs are `fork:<random>`; name/persona/model/visible plugins/permissions match the source. Main forks snapshot the main context from the same stable summary and ordered model history as the main Agent; they never write back history, update `agent:main-summary`, absorb main wakes, stream to the main conversation, or auto-deliver results.
- `runtime.agents.is_main(id)` remains an identity predicate for prompt rendering. Tool audiences use `runtime.tool_access`: only direct model calls by main or an allowed main fork may invoke audience='main'. `main_fork_tools_enabled` defaults true; disabling revokes subsequent fork calls immediately, and re-enabling grants access only to new wakes. Source trust and other business preconditions remain separate. Literal-main lifecycle gates retain their behavior. `context_archive` maps forks to their source.
- Fork creation, wake and destruction are code-only. The console lists persistent Agents only and provides no fork controls or fork HTTP routes. The `visible` code parameter is retained for compatibility but does not expose a fork in management UI. Execution records remain available. Plugin unload purges its forks. See `docs/plugin-development.md`.

## Unified system states

- State values live in framework `system_states`, history and outbox tables. Plugins use `self.states`; calendars no longer declare properties. Readonly means only the declaring plugin can write; provider unload/expiry must invalidate current facts.
- Legacy affect and calendar state tables are retained for historical records. Refer to `docs/system-states.md` for IDs, events and migration.
- DeepSeek Balance updates its readonly pricing property internally without a calendar subscription. Virtual Life uses generic state conditions and explicit unknown handling, with optional false-to-true triggering.

## Arrangements

- Timed Tasks → Arrangements manages individual items. Settings → Wake and Main Conversation autosaves the global `arrangement_schedule` configuration in `config.json`. The SQLite clock defaults to 60±15 minutes, with an active window of 09:00–23:00 in the system time zone (Settings → System Maintenance). The main window must end later on the same day. Individual windows may wrap midnight. Check the main window and global state conditions before individual time/state/daily-limit filtering, then draw exactly one item proportional to its positive priority weight. Unknown states never satisfy a negative condition. No match still advances the random clock.
- Arrangements only emit `arrangements.triggered.<id>` under the generic `arrangements.triggered.*` family. Actions use existing script/wake bindings and temporary listeners. Daily allowance counts persisted logical event generation, including unbound events, not downstream completion or number of bindings. Persist each round and outbox payload with the next deadline atomically; retries retain the UID and never redraw or recount. Restart resumes the deadline and checks at most one overdue round. Pausing preserves counts; re-enabling or changing interval/jitter redraws the deadline; other edits preserve it. See `docs/arrangements.md` for tools, API and lifecycle details.

## System voice declarations

- Voices are an always-present system interface. The agent workspace has a separate Voices tab. Manual voices contain only a model selection and provider voice ID. Plugins dynamically declare their own voice lists with `manage_voices`; these rows show self-managed and are read-only in the framework. Provider-specific cloning, samples, style and format belong entirely to the provider plugin.
- The main voice is one selected entry in the entire list, represented by a radio selection. Never create a fixed or undeletable first/main voice record. Do not infer the main voice from ordering. The Agent discovers candidates with `speech_voices`.

## MCP client integration

- MCP is a framework-owned client service (`runtime.mcp`, source `mcp`), not a plugin. Manage it in the MCP tab on the plugin workspace; do not introduce a plugin card, enablement prerequisite or MCP Server endpoint.
- Server configuration lives in `/data/mcp.json`. Server-level Agent allowlists and tool selection control model visibility and execution; Agent forks use their source identity. Preserve the global tools-disabled switch and wake-level tool snapshots.
- Use readable `mcp__server_name__tool_name` function names; reserve short hashes for collisions/length limits. All MCP catalogs, explicit loads and console toggles must resolve the same current name. Agent `with_mcp()` selects MCP server IDs independently of plugin IDs and intersect server allowlists; choices can expose plugin-managed MCP without exposing the provider's ordinary plugin tools.
- Use the official MCP SDK for stdio, Streamable HTTP and legacy SSE (`transport=sse`). Manual SSE uses the complete event-stream URL and shared header/timeout settings; idle event-stream reads must not expire as tool calls. Preserve SDK same-origin endpoint/redirect checks. Plugin-owned transports remain under their provider's control. Reconnection may rediscover tools, but interrupted or timed-out tool calls must not be automatically replayed. Keep credentials out of read projections and exception logs.

- Plugins may dynamically declare self-managed MCP sources through `manage_mcp_sources`. The central MCP UI must not edit or delete their configuration. Keep transport/authentication settings with the owning plugin and revoke its sources before stopping plugin resources.
- SSH access must prefer configured, usable MCP pipelines that satisfy the task. Query `ssh_mcp`/`mcp_servers` and explicitly load tools before creating an SSH session. Fall back when no suitable MCP exists or capabilities are insufficient; never repeat an uncertain write through another transport.
- SSH MCP diagnostics retain the latest 200 stderr lines through connection and calls, decode Windows/PowerShell output, and report stages/deadlines and Session 0 guidance. Publish readiness only after complete tool discovery. The owner explicitly requested targeted real macOS/Windows acceptance for this repair; do not generalize that authorization to unrelated device tests.

## Skill functions and tool groups

- Agent business flow is skill_search -> skill_read -> skill_tool(skill,func,args). Native skill backends have their own registry and direct invocation; never use Registry.call, model snapshots or tool_load for skill execution. File skills export named Python functions with optional ctx, never the automation main(ctx,event,tools) protocol.
- tool_search returns plugin and MCP server groups. tool_load(type,id,lifetime="wake") presents the whole currently authorized group's definitions in subsequent model requests to reduce context size. Lifetimes are wake, 30m, 1h, 2h, today; today expires at the next midnight in the system time zone. Timed presentation persists across wakes and restarts per actual Agent ID; forks never inherit it. Repeated loads replace the deadline, usage does not renew it. Expiry removes definitions from future requests only. Loading state and request snapshots are never execution permissions: any registered, currently authorized tool can be called by a known name without prior loading or schema injection, including internal compatibility tools. Dispatch resolves current registration and validates current parameters, availability, tools-enabled state and audience; recheck after asynchronous hooks. A direct call must not auto-load definitions. Reset/context clear/deletion removes presentation records. Keep truthful request snapshots, live revocation, fork identity and server/Agent scope intersections.
- All Agents without main-tool eligibility (including main forks with exclusive access disabled) automatically receive currently visible and available common plugin/MCP tools at each request, regardless of their declared loading mode. Await authorized enabled MCP connections' first discovery attempts concurrently within their connection timeouts; failed sources do not block other tools, and later discoveries enter at the next request. Preserve tools-disabled switches, server/Agent authorization intersections, exact request definitions and live revocation. Keep internal methods and independent skill functions separate. Eligible main identities retain deferred loading by default.
- Plugins register skill_function/skill_handler with a skill directory ID. tool_exposure=None creates no legacy tool; internal preserves old automation/dashboard methods; deferred additionally offers interactive model tools in the plugin group. Do not generate per-tool forwarding scripts.
- Keep scheduled automation state, identity, protocol and bindings separate and compatible. Skill execution inherits the caller's authorization; never elevate to origin=script/dashboard.
- Exposure (core/deferred/internal) and audience (main/all) are independent. Audience is a restriction, not an extra plugin visibility grant; catalogs and native skill backends share visibility and scope checks. Only the framework's verified model dispatcher establishes main-tool provenance. Third-party handlers/callbacks, file skills and automation cannot inherit it. Plugin.call_tool uses explicit origin=plugin. Automation creation/editing/binding remains common capabilities for authorized auxiliary Agents. Remote MCP business tools remain common; mcp_manage is main-only.
- Maintain docs/skill-execution.md, developer docs, agent prompt policy and migrated skill contracts together. Preserve discovery retry, error reporting, explicit withdrawal and unload behavior.
- memory_search, memory_write, tool_search, tool_load and the mcp_tools compatibility catalog/loader are main-only. Main forks follow main_fork_tools_enabled. Native memory skill calls enforce the same scope; automatic long-term recall is restricted to eligible main identities. Authenticated memory-management pages use validated administrative service methods, not plugin tool calls. skill_search/read/read_file/tool and event_search retain their existing common scope. Automatic tool presentation never calls the privileged loader or creates leases.

## Timer sources and shortcut bindings

- Timers emit `timers.triggered.<id>` under `timers.triggered.*`; schedules and parameter-driven subscriptions are migrated once to persisted named sources. The legacy schedules table is read-only audit data, never a second writer or clock. Keep IDs, next deadlines, script arguments and effective policies. Unsupported legacy modes remain paused with a reason. No legacy action-parameter adapter is provided.
- `schedule_manage` and `arrangement_manage` accept a definition and optional binding changes in one transaction. Existing sources require an integer expected_version; binding edits/deletes require the binding string expected_version. Unmentioned bindings are preserved. Save is configuration only. Public `script_binding` edits/deletes also require expected_version; internal plugin-owned binding reconciliation remains code-managed.
- Native source dialogs embed shared SourceBindings and ExecutorFields components. Only wake and script executors are offered; wildcard bindings are visible but edited in the general event panel. Source deletion removes exact bindings and pending script jobs, keeps wildcard bindings, history and running jobs. Changing only actions must not reset source clocks or arrangement quotas. See docs/timers.md.
