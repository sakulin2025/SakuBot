# 第三方插件开发

## 插件开发状态

1. 用 `system_plugins(action=list)` 查已安装的完整 ID 和发行绑定。仅第三方插件可开发。调用 `dev_enable` 开启开发状态，再调用 `dev_bind`，传入 `id` 和 `path`。目录必须是持久挂载的 `/share/...` 或 `/data/workspace/...` 下的绝对路径，直接包含 `plugin.json` 和 `__init__.py`。禁止路径穿越和符号链接。请勿直接编辑运行目录。
2. 绑定不替换程序。用 `dev_status` 检查变化，显式调用 `dev_apply` 才从当前文件构建 SDK 页面、校验依赖并替换运行快照。用 `dev_unbind` 解除目录绑定。写操作排队，当前轮结束后通过 `system_operations` 查看结果。
3. 退出前告知用户后果并取得确认。`dev_exit` 必须显式传 `confirm=true` 和布尔值 `clear_data`。本地插件保留快照，传 false。市场插件移除实例后重新下载绑定发行包，只有用户明确要求清除配置和数据时才传 true。普通市场更新用 `marketplace_update`。
4. 转换前调用 `marketplace_candidates`，多个目标时请用户选择来源与发布者。`convert_marketplace` 传 `id`、`source_id`、`package_id`。普通插件必传 `enter_development`，false 立即迁移到发行版，true 安装发行版后进入未绑定开发状态。已开发插件省略此参数，保留运行快照和源码绑定。市场发布仍走独立的 PR 流程。
