## 提交类型

- [ ] 新增插件（`plugins/<id>.json`）
- [ ] 更新已有插件的 `commit` 编号
- [ ] 下架 / 移除插件

## 提交前自查

- [ ] 插件代码托管在独立公开 HTTPS Git 仓库中
- [ ] `plugins/<id>.json` 仅包含 `repo`、`commit`（以及可选的 `subdir`），未手填名称、图标、描述等自动提取元信息
- [ ] `commit` 为完整的 40 位（或 64 位）十六进制提交编号，且该提交已推送至远端仓库
- [ ] 文件名 `<id>.json` 与目标提交 `plugin.json` 的 `name` 完全一致，不与 SakuBot 内置或系统能力重名
- [ ] 目标提交包含合法的 `plugin.json`（推荐维护 `label`、`icon`、`summary`/`description` 等元信息）与导出 `Extension` 类的 `__init__.py`
- [ ] 如声明了 `requirements.txt`，仅包含 PyPI 包名与版本/环境条件（不含外部 URL 或本地路径）
- [ ] 未在插件中人为硬编码文件上传/下载/媒体体积上限（符合 SakuBot 文件策略）
- [ ] 未修改 `verified.json` 与 `index.json`（`index.json` 将在合入后由 GitHub Actions 自动生成）
