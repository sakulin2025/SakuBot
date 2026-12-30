# 插件上架指南（PR 规范）

## 提交流程

1. 将插件发布到公开的 HTTPS Git 仓库，确保满足 SakuBot Git 插件包结构（`plugin.json`、`__init__.py`、可选 `requirements.txt` 与 `web/`）。
2. Fork 本仓库，在 `plugins/` 目录下新增 `<id>.json`（文件名必须与 `id` 和插件包内 `plugin.json` 的 `name` 一致）。
3. 提交 Pull Request。GitHub Actions 会自动拉取目标仓库并执行与 SakuBot 安装器一致的校验（Schema、语法、符号链接、依赖、`requires.sakubot` 等）。
4. 维护者审核并合入后，`build-index.yml` 会自动聚合生成最新的 `index.json`，SakuBot 控制台刷新插件市场即可发现并一键安装。

> 请勿手动修改 `index.json` 或 `verified.json`。

## `plugins/<id>.json` 字段说明

```json
{
  "id": "my_plugin",
  "name": "我的插件",
  "summary": "一句话说明插件的核心功能（不超过 200 字）",
  "author": {
    "name": "作者名称",
    "github": "github-username",
    "url": "https://github.com/github-username"
  },
  "repo": "https://github.com/github-username/sbp-my_plugin.git",
  "ref": "main",
  "subdir": "",
  "homepage": "https://github.com/github-username/sbp-my_plugin",
  "category": "utility",
  "tags": ["tag1", "tag2"],
  "icon": "plugins",
  "license": "MPL-2.0"
}
```

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `id` | 是 | 插件唯一 ID，匹配 `^[a-z][a-z0-9_]{0,40}$`，不得与系统/内置插件重名 |
| `name` | 是 | 插件展示名称（1–60 字） |
| `summary` | 是 | 简短摘要（1–200 字） |
| `author` | 是 | 对象，必填 `name`，可选 `github`、`url` |
| `repo` | 是 | 公开 `https://` Git 仓库地址，禁止内嵌凭据、查询参数或片段 |
| `ref` | 否 | 分支或标签，留空则自动解析仓库默认分支 |
| `subdir` | 否 | 多插件仓库中的相对子目录，单插件根目录包留空 |
| `homepage` | 否 | 项目主页 `http(s)://` 链接，留空默认取仓库地址 |
| `category` | 是 | `messaging` / `integration` / `media` / `smart_home` / `productivity` / `utility` / `other` |
| `tags` | 否 | 最多 8 个简短标签 |
| `icon` | 否 | SakuBot 控制台图标名，默认 `plugins` |
| `license` | 否 | 开源协议标识，如 `MPL-2.0`、`MIT` |
