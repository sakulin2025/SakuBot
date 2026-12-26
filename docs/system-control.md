# 系统管理

SakuBot 0.23.0 增加可选内置插件 `system_control`。默认停用，在插件列表启用“系统管理”后，主智能体获得管理函数与 Skill。协作智能体和脚本不会获得这些函数。普通人格的插件列表不屏蔽这项显式授权，`with_tools(False)` 仍禁止全部工具。

开关控制框架的正式管理接口，不是文件系统沙箱。已有 Shell 和可信 Python 插件仍遵循进程自身的文件访问权限。

## 架构

| 模块 | 职责 |
| --- | --- |
| `control/operations.py` | SQLite 操作队列、状态、脱敏结果、构建日志 |
| `control/plugins.py` | 发现、启停、重载、删除、导入导出、Git 安装/检查/更新 |
| `plugin_git.py` | Git 地址与引用校验、浅克隆、包校验、页面构建、来源记录脱敏 |
| `control/configuration.py` | 配置验证、增量应用，不再全量停止 Runtime |
| `control/projects.py` | 开发项目、版本检查、静态检查、Vue 构建、发布和代码回滚 |
| `control/restart.py` | 重启意图、监督进程通信、恢复唤醒 |
| `control/startup_wake.py` | 独立预约和投递一次下次启动唤醒 |
| `control/service.py` | 框架拥有的执行队列和共享管理入口 |
| `supervisor.py` | 父进程托管工作进程，不需要 Docker socket |
| `sakubot/system/system_control` | 随系统启动的主智能体工具、Skill 和管理接口 |
| `frontend/src/views/settings/RestartSystemAction.vue` | 「设置 → 系统维护」中的重启入口 |

「设置 → 系统维护 → 重新安装已删除的预装插件」通过 `GET /api/preinstalled-plugins/missing` 列出当前镜像预装清单中缺少本地程序的插件。没有有效 Git 来源的条目显示“无法安装”。重装通过 `POST /api/system-operations` 提交 `{"action":"plugin.reinstall","payload":{"id":"qq"}}`。服务端只使用镜像清单声明的仓库、引用和子目录，从 Git 拉取并核对包名。成功后恢复预装标记和 Git 更新入口，默认停用，保留未清除的配置与数据。拉取失败时不使用镜像中的旧程序替代。

控制台重启与智能体管理工具使用同一套底层服务。队列和操作查询 API 不依赖插件生命周期。插件停用会取消尚未执行的智能体管理请求；正在执行的操作由核心收尾。

## 工具

| 函数 | 功能 |
| --- | --- |
| `system_status` | 版本、平台、运行状态、重启支持、插件和脱敏配置 |
| `system_plugins` | 列表、增量扫描、启用、停用、重载、删除、ZIP 导入导出、Git 安装与手动检查/更新 |
| `system_config` | 读取或更新框架 Settings |
| `plugin_project` | 创建、签出、编辑、检查、构建页面、发布、历史版本和回滚 |
| `system_operations` | 查询结果、构建日志，取消尚未执行的操作 |
| `system_restart` | 本轮结束后重启，可在新进程中继续目标 |
| `system_startup_wake` | 独立预约、查看或取消下一次启动唤醒 |

变更返回持久 `operation_id`，不代表执行成功。主智能体提交的操作等当前 wake 完整结束并保存后执行，不能在当前轮循环等待。操作完成或失败后，会发送一次去重的 wake 告知主智能体，再查询操作详情并继续目标；报告标志沿用提交时的 `send_result_to_source`，网页始终可见。重启本身仅在提供 `resume` 时唤醒。

操作状态：`queued / running / done / failed / cancelled / interrupted / restarting`。进程中断后，已经执行中的操作标为 `interrupted`，不会重放；未开始的操作继续排队。重启意图独立恢复。

## 插件生命周期

`scan` 读取插件清单和程序哈希，返回新增、变更和消失的插件，不自动执行代码。新目录须明确启用。

重载清理目标插件的注册项和 Python 子模块缓存，再执行入口与启动钩子。默认等目标插件的工具与智能体任务结束，最多等待五分钟；`force=true` 才中断任务。基础能力不能单独停用、删除或重载，需要时重启系统。

代码回滚仅恢复程序，不回滚数据迁移、已发消息、SSH 命令或外部设备操作。Python 依赖的已导入模块不能靠单插件重载可靠替换，依赖变化后应重启。

`system_plugins` 的插件包动作也复用操作队列：`import` 传 `path`（容器内 ZIP 路径）和可选 `include_data`，排队暂存校验后发布，默认不启用、不恢复数据；`export` 传 `id` 和可选 `include_data`，结果写入 `/data/workspace/artifacts/plugin-<id>-<operation>.zip`，含数据时可能包含密钥。`list` 对 Git 安装插件返回脱敏 `source`。

Git 安装与更新复用同一操作队列：`git_install`（参数 `url`、`ref`、`subdir`、`enable`）与 `git_update`（`id`，可选 `force`）返回 `operation_id`，日志和结果脱敏；`git_check` 为只读同步检查，返回远程提交与 SDK 页面重建需求，不排队也不自动触发更新。安装默认不启用，`ref` 留空时固定安装时解析的默认分支；更新只能使用原来源，不能原地改仓库或分支。更新在暂存目录完成拉取、校验与页面构建后才停启替换，失败恢复旧程序与来源记录，保留 `plugin_data`/KV 数据和原启用状态，依赖声明变化时标记建议重启。源码页面构建依赖运行镜像内置 `/app/plugin-sdk`，不运行 `npm install` 或插件安装脚本；容器未内置 SDK 时构建失败并保持旧版。删除插件或开发项目发布后清除 Git 来源绑定。

## 开发目录与流程

```text
/data/plugins/              已安装运行程序
/data/plugin_projects/      开发项目，不自动执行
/data/plugin_revisions/     发布前保存的旧版程序
/data/plugin_data/          原有配置与业务文件
/data/workspace/artifacts/  导出的 ZIP
/app/plugin-sdk/src/        公共 Vue 组件、主题和插件 SDK
/app/plugin-sdk/docs/       开发文档
/app/plugin-sdk/build-page.mjs
```

通过 `plugin_project`：

```json
{"action":"create","id":"example_plugin","label":"示例","with_page":true}
```

`create` 生成使用公共 Plugin API 和 `@sakubot/ui` 的脚手架。修改既有第三方插件使用 `checkout`，不会覆盖已有开发目录。

1. `read` 取得文件内容与 `file_version`。
2. `write` 提供 `path/content/file_version`，并发变更时拒绝覆盖。
3. `check` 检查 Python 语法、JSON 清单和 requirements 依赖。
4. 有页面时提交 `build`；在收到完成唤醒后，再次 `check`。
5. `publish` 传最新 `check` 返回的项目 `version`。旧版保存在 revisions。
6. `versions` 列出版本，`rollback` 传 `revision` 恢复。

页面源码变化后须重新构建。构建是生产打包，不运行测试。依赖检查支持版本与平台条件；缺失或不满足时拒绝发布，不自动安装依赖，不接受外部 URL。Python 依赖由镜像或已有 `/data/plugin_dependencies` 提供。SDK 自带公共 Vue/Vite 依赖，不自动安装插件自定义 npm 依赖。

替换已有插件失败时尝试恢复旧程序并重新加载，首次发布失败时移除失败程序。回滚失败会记录错误，不假报成功。

## 重启与恢复

启动入口为 `python -m sakubot`。监督父进程监听随机本地端口，用每次启动生成的内部凭据接受重启通知，凭据不暴露给模型。收到外部停止信号时停止整个服务。内部重启至少间隔 30 秒，15 分钟最多三次。

重启等当前主轮和其他智能体任务结束，期间不认领新的主队列事件。Shell 后台任务在停机时停止，重启不续跑。参数示例：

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
- `POST /api/plugin-git/install`，Git 安装入口
- `GET /api/plugins/{id}/git-check`，手动只读检查
- `POST /api/plugins/{id}/git-update`，Git 更新入口

工具声明支持 `self.tool(..., audience='main')`，仅主智能体及 main_fork_tools_enabled 允许的主副本直接模型调用可用。模型工具和原生技能共用调用范围、可见性与实时撤权策略；Plugin.call_tool、脚本及插件智能体不能调用专属功能。开关默认开启，关闭即时撤权，重新开启从新的唤醒轮生效。默认 all 为通用，已获授权的插件智能体可以使用自动化编排。
