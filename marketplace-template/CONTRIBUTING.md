# 插件上架与更新指南（PR 规范）

## 提交流程

1. 将插件发布到公开的 HTTPS Git 仓库，确保满足 SakuBot Git 插件包结构（`plugin.json`、`__init__.py`、可选 `requirements.txt` 与 `web/`）。
2. 在插件包内维护完整元信息：市场会自动从指定 `commit` 读取 `plugin.json`（`label`、`icon`、`summary`/`description`、`version`、`requires.sakubot`、`category`、`tags`、`author`、`homepage`、`license`）以及 `__init__.py`、`README.md`、`LICENSE` 与仓库信息，**无需且禁止在市场提交文件中手填元信息**。
3. Fork 本仓库，在 `plugins/` 目录下新增或更新 `<id>.json`（文件名必须与插件包内 `plugin.json` 的 `name` 一致），只需提供仓库地址与精确的 `commit` 编号（多插件仓库可附 `subdir`）。
4. 提交 Pull Request。GitHub Actions 会自动拉取该精确 `commit` 并执行与 SakuBot 安装器一致的校验（Schema、语法、符号链接、依赖、`requires.sakubot` 等）。
5. 维护者审核并合入后，`build-index.yml` 会自动拉取对应 `commit` 的元信息并生成最新的 `index.json`。之后更新插件只需提交 PR 更新 `commit` 编号。

> 请勿手动修改 `index.json` 或 `verified.json`。

## `plugins/<id>.json` 字段说明

```json
{
  "repo": "https://github.com/github-username/sbp-my_plugin.git",
  "commit": "0123456789abcdef0123456789abcdef01234567"
}
```

多插件仓库可附加可选的 `subdir` 字段：

```json
{
  "repo": "https://github.com/github-username/my-plugins.git",
  "commit": "0123456789abcdef0123456789abcdef01234567",
  "subdir": "plugins/my_plugin"
}
```

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `repo` | 是 | 公开 `https://` Git 仓库地址，禁止内嵌凭据、查询参数或片段 |
| `commit` | 是 | 完整的 40 位（或 64 位）十六进制 Git 提交编号，不允许使用分支名或标签 |
| `subdir` | 否 | 多插件仓库中的相对子目录，单插件根目录包可省略或留空 |

## 市场自动获取的元信息来源

| 字段 | 自动获取优先级 |
| --- | --- |
| `id` | 文件名 `<id>.json`，并强制与 `plugin.json` 的 `name` 一致 |
| `name` | `plugin.json` 的 `label`（或 `title`） → 回退为 `id` |
| `icon` | `plugin.json` 的 `icon` → `__init__.py` 中 `page`/`management` 的 `icon` → `plugins` |
| `summary` | `plugin.json` 的 `summary`/`description` → `__init__.py` 文档字符串 → `README.md` 首段 → GitHub 仓库简介 |
| `author` | `plugin.json` 的 `author` → GitHub 仓库所有者 → Git 提交作者 |
| `category` | `plugin.json` 的 `category` → `__init__.py` 的 `group_id` 映射 → GitHub Topics → `other` |
| `tags` | `plugin.json` 的 `tags` → GitHub Topics |
| `license` | `plugin.json` 的 `license` → `LICENSE` 文件识别 → GitHub 协议信息 |
| `homepage` | `plugin.json` 的 `homepage` → 仓库主页地址 |
| `version` / `requires_sakubot` / `page_mode` / `dependencies` | 由指定 `commit` 的 `plugin.json`、`requirements.txt` 与 `web/` 自动解析 |
