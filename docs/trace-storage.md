# 运行轨迹存储与迁移

新写入的轨迹使用 SQLite 表内去重和 zlib 无损压缩。相同消息、工具定义等对象按原始 JSON 字节的 SHA-256 共享。每条轨迹独立保存有序拼装信息与完整校验值。非规范 JSON 按原字节压缩。替换轨迹时只清理由该轨迹释放且没有其他引用的对象。轨迹、引用、唤醒索引和摘要在同一事务内更新。

读完整记录请使用 `Store.run_record(id)` 或管理接口 `GET /api/v1/runs/{id}`。直接查询 `runs.trace` 只能获取列表所需字段和格式标记。旧版 JSON 仍可读取。轻量唤醒详情使用 `trace_wakes`，只解压首次相关请求的对应消息。请备份整个数据库，不能只导出 runs 表。

## 离线迁移旧库

在旧应用首次切换到新版之前操作。迁移脚本适用于 SakuBot 普通 SQLite 旧库，在仓库根目录使用 Python 3.11 或更高版本运行。准备独立的私有目录，将一致性快照放到其中。可用 SQLite 备份接口制作快照，或在服务停止且 WAL 完成检查点后复制。不要直接复制正在写入的主文件。

```sh
umask 077
python3 scripts/migrate-traces.py prepare "$snapshot" "$stage"
python3 scripts/migrate-traces.py verify "$snapshot" "$stage"
# 停止旧服务，确认没有写入，完整备份最终数据库和对应镜像。
cp "$stage" "$next"
python3 scripts/migrate-traces.py finish "$final_backup" "$next"
```

每次迁移使用全新的暂存路径。prepare 可针对同一快照续跑。verify 将所有还原结果逐字节与快照比较。finish 重核最终备份的 SHA-256，补迁新增或改变的记录并逐字节校验，复制其他表、索引、视图和触发器，核对原始行及完整性。任一步失败都不能切换。已含新版轨迹表、虚拟表或特殊 SQLite 内部表的源库不适用此流程。

确认服务仍停止、无遗留 WAL/SHM 且文件权限适合应用用户后，在同一文件系统原子替换主文件并启动新版。抽查完整请求及唤醒详情。旧版无法读取新版对象，回滚需同时恢复配套旧镜像和旧库。切换后如已产生新数据，应先另存当前完整数据库并完成增量对账，避免丢失新记录。
