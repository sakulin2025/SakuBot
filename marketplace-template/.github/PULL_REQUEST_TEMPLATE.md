## 提交类型

- [ ] 新增插件（`plugins/<id>.json`）
- [ ] 更新已有插件元数据
- [ ] 下架 / 移除插件

## 提交前自查

- [ ] 插件代码托管在独立公开 HTTPS Git 仓库中
- [ ] `plugins/<id>.json` 的文件名与 `id` 字段、目标仓库 `plugin.json` 的 `name` 字段三者完全一致
- [ ] `id` 仅包含小写字母、数字和下划线（匹配 `^[a-z][a-z0-9_]{0,40}$`），不与 SakuBot 内置或系统能力重名
- [ ] 目标仓库包含合法的 `plugin.json` 与导出 `Extension` 类的 `__init__.py`
- [ ] 如声明了 `requirements.txt`，仅包含 PyPI 包名与版本/环境条件（不含外部 URL 或本地路径）
- [ ] 未在插件中人为硬编码文件上传/下载/媒体体积上限（符合 SakuBot 文件策略）
- [ ] 未修改 `verified.json` 与 `index.json`（`index.json` 将在合入后由 GitHub Actions 自动生成）
