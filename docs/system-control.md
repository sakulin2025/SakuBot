# 系统管理

SakuBot 0.23.0 增加可选内置插件 `system_control`。默认停用，在插件列表启用“系统管理”后，主智能体获得管理函数与 Skill。协作智能体和脚本不会获得这些函数。普通人格的插件列表不屏蔽这项显式授权，`with_tools(False)` 仍禁止全部工具。

开关控制框架的正式管理接口，不是文件系统沙箱。已有 Shell 和可信 Python 插件仍遵循进程自身的文件访问权限。

## 架构

| 模块 | 职责 |
| --- | --- |
| `control/operations.py` | SQLite 操作队列、状态、脱敏结果、构建日志 |
| `control/plugins.py` | 发现、启停、重载、删除、导入导出、市场安装和插件开发 |
| `plugin_build.py` | 包校验、页面构建、开发与发行记录 |
| `control/configuration.py` | 配置验证、增量应用，不再全量停止 Runtime |
| `control/restart.py` | 重启意图、监督进程通信、恢复唤醒 |
| `control/startup_wake.py` | 独立预约和投递一次下次启动唤醒 |
| `control/service.py` | 框架拥有的执行队列和共享管理入口 |
| `supervisor.py` | 父进程托管工作进程，不需要 Docker socket |
| `sakubot/system/system_control` | 随系统启动的主智能体工具、Skill 和管理接口 |
| `frontend/src/views/settings/CheckUpdatesAction.vue` | 「设置 → 系统维护」中的更新检查入口 |
| `frontend/src/views/settings/RestartSystemAction.vue` | 「设置 → 系统维护」中的重启入口 |

控制台重启与智能体管理工具使用同一套底层服务。手动重启只需确认弹窗，提交空的 `system.restart` 参数即可，不要求重启原因、进度或续办目标，也不会安排重启后唤醒。队列和操作查询 API 不依赖插件生命周期。插件停用会取消尚未执行的智能体管理请求；正在执行的操作由核心收尾。

## 工具

| 函数 | 功能 |
| --- | --- |
| `system_status` | 版本、平台、运行状态、重启支持、插件和脱敏配置 |
| `system_plugins` | 列表、增量扫描、启用、停用、重载、删除、ZIP 导入导出、源码开发与市场转换 |
| `system_config` | 读取或更新框架 Settings |
| `system_operations` | 查询结果、构建日志，取消尚未执行的操作 |
| `system_restart` | 本轮结束后重启，可在新进程中继续目标 |
| `system_startup_wake` | 独立预约、查看或取消下一次启动唤醒 |

除立即执行的开发状态快捷操作外，变更返回持久 `operation_id`，不代表执行成功。主智能体提交的操作等当前 wake 完整结束并保存后执行，不能在当前轮循环等待。同一轮提交且投递开关相同的待通知操作全部结束后，主智能体收到一条汇总唤醒。用 `wake_event_info` 查看 `management_operations` 中的操作 ID 和状态，再用 `system_operations` 查询各项结果与日志。报告标志沿用提交时的 `send_result_to_source`，网页始终可见。重启本身仅在提供 `resume` 时唤醒。

操作状态：`queued / running / done / failed / cancelled / interrupted / restarting`。进程中断后，已经执行中的操作标为 `interrupted`，不会重放；未开始的操作继续排队。重启意图独立恢复。

## 插件生命周期

`scan` 读取插件清单和程序哈希，返回新增、变更和消失的插件，不自动执行代码。新目录须明确启用。

重载清理目标插件的注册项和 Python 子模块缓存，再执行入口与启动钩子。默认等目标插件的工具与智能体任务结束，最多等待五分钟；`force=true` 才中断任务。基础能力不能单独停用、删除或重载，需要时重启系统。

框架回滚不能撤销插件自行执行的数据迁移、已发消息、SSH 命令或外部设备操作。Python 依赖的已导入模块不能靠单插件重载可靠替换，依赖变化后应重启。

`system_plugins` 的插件包动作也复用操作队列：`import` 传 `path`（容器内 ZIP 路径）和可选 `include_data`，排队暂存校验后发布，默认不启用、不恢复数据；`export` 传 `id` 和可选 `include_data`，结果写入 `/data/workspace/artifacts/plugin-<id>-<operation>.zip`，含数据时可能包含密钥。`list` 对第三方插件返回 `source`。

## 插件开发状态

1. 用 `system_plugins(action=list)` 查已安装的完整 ID 和发行绑定。仅第三方插件可开发。调用 `dev_enable` 开启开发状态，再调用 `dev_bind`，传入 `id` 和 `path`。目录必须是持久挂载的 `/share/...` 或 `/data/workspace/...` 下的绝对路径，直接包含 `plugin.json` 和 `__init__.py`。禁止路径穿越和符号链接。请勿直接编辑运行目录。
2. 绑定不替换程序。用 `dev_status` 检查变化，显式调用 `dev_apply` 才从当前文件构建 SDK 页面、校验依赖并替换运行快照。用 `dev_unbind` 解除目录绑定。`dev_enable`、`dev_bind`、`dev_unbind` 和本地插件的 `dev_exit` 立即生效并返回更新后的源码状态，不创建系统任务；`dev_apply`、市场插件的 `dev_exit`、转换和市场更新排队，当前轮结束后通过 `system_operations` 查看结果。
3. 退出前告知用户后果并取得确认。`dev_exit` 必须显式传 `confirm=true` 和布尔值 `clear_data`。本地插件保留快照，传 false。市场插件移除实例后重新下载绑定发行包，只有用户明确要求清除配置和数据时才传 true。普通市场更新用 `marketplace_update`。
4. 转换前调用 `marketplace_candidates`，多个目标时请用户选择来源与发布者。`convert_marketplace` 传 `id`、`source_id`、`package_id`。普通插件必传 `enter_development`，false 立即迁移到发行版，true 安装发行版后进入未绑定开发状态。已开发插件省略此参数，保留运行快照和源码绑定。市场发布仍走独立的 PR 流程。

## 重启与恢复

启动入口为 `python -m sakubot`。监督父进程监听随机本地端口，用每次启动生成的内部凭据接受重启通知，凭据不暴露给模型。收到外部停止信号时停止整个服务。内部重启至少间隔 30 秒，15 分钟最多三次。

重启等当前主轮和其他智能体任务结束，期间不认领新的主队列事件。Shell 后台任务在停机时停止，重启不续跑。智能体工具提供续办参数时可用以下示例；手动重启无需任何参数：

```json
{
  "reason":"应用新依赖",
  "progress":"配置已保存，尚未检查依赖导入；没有需重放的设备操作",
  "resume":"查看插件状态并继续整理开发项目",
  "send_result_to_source":false
}
```

新进程将 `resume` 转为带固定去重标识的新 wake，不恢复旧协程、不重放旧工具。主智能体停用或模型未配置时暂缓恢复唤醒，不自动启用。

Compose 建议保留 `init: true`、`stop_grace_period: 60s`。直接启动 `sakubot.web:app` 没有监督父进程，内部重启明确返回不支持。

### 外部重启后的单次唤醒

Docker、Compose 或宿主机重启前，调用 `system_startup_wake(action="schedule", prompt="检查服务是否启动并继续任务")`。确认预约成功后，再在宿主机执行重启。也可以先只预约，等待之后的启动。

预约写入 SakuBot 的数据卷。保留该数据卷时，新的工作进程就绪后会投递一次 wake，包括 Docker、Compose 或宿主机重启导致的启动。主智能体暂停或模型未就绪时，预约保留，等待主智能体可运行。用 `action="status"` 查看，用 `action="cancel"` 取消尚未投递的预约。

内部重启续办与外部启动预约都会保存提交时的主会话源，以及当轮的自动投递开关。提供 `send_result_to_source` 时以传入值为准。恢复唤醒真正开始时恢复该会话源，随后仍可按平常规则切换会话。保存的会话源离线时，结果保留在网页且不会改发到其他会话。没有来源快照的旧预约按仅网页处理。

## 公共接口

```python
receipt = runtime.control.submit('plugin.reload', {'id': 'example_plugin'})
operation = runtime.control.operations.get(receipt['operation_id'])
# 智能体适配器传 invocation=inv，服务会检查主智能体和授权插件状态。
```

可信管理面板沿用原登录：

- `GET /api/system-control`
- `GET /api/system-operations`
- `GET /api/system-operations/{id}`
- `POST /api/system-operations`，正文 `{"action":"...","payload":{...}}`
- `DELETE /api/system-operations/{id}`，仅取消排队项
- `GET /api/plugins/{id}/development` 查询状态和源码变化
- `GET /api/plugins/{id}/marketplace-candidates` 获取可转换目标
- `POST /api/plugins/{id}/development/{action}` 执行上述开发与发行写操作；`dev_enable`、`dev_bind`、`dev_unbind` 和本地插件的 `dev_exit` 直接返回更新后的源码状态，其余排队

工具声明支持 `self.tool(..., audience='main')`，仅主智能体及 main_fork_tools_enabled 允许的主副本直接模型调用可用。模型工具和原生技能共用调用范围、可见性与实时撤权策略；Plugin.call_tool、脚本及插件智能体不能调用专属功能。开关默认开启，关闭即时撤权，重新开启从新的唤醒轮生效。默认 all 为通用，已获授权的插件智能体可以使用自动化编排。

### 系统任务与控制台状态

框架内部通过 `runtime.console_state.set(key, value)` 发布 JSON 状态，通过 `remove(key)` 删除。状态仅驻留当前进程，重启时由所属服务重新发布。控制台独立连接 `/api/state/live`，首帧提交管理令牌，认证后接收完整 snapshot，随后按键接收 set 或 remove。同一键的连续更新可合并，重连以全量快照为准。

`systemTasks` 仅包含排队、运行和重启中的摘要。`systemTaskHistory` 变化通知活动中心刷新历史。已结束记录通过 `GET /api/system-tasks?before=<seq>` 按创建序号倒序读取，每页展示 50 条，第 51 条表示还有下一页。管理操作与插件任务共用 system_operations，管理操作保留原有执行顺序、回执和日志。市场和开发操作的百分比表示执行阶段，不代表下载字节比例。

`taskInbox` 包含活动任务和未读终态。控制台共享已读状态，升级前已结束的历史默认已读。侧栏“全部已读”只确认点击时列出的终态 ID。市场安装失败后可使用原始参数重新排队，保留版本和风险校验。重试确认原失败项并保留历史。插件自定义任务由插件选择是否注册重试回调。
