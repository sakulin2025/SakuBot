# SakuBot 插件市场（GitHub PR 驱动）

SakuBot 插件市场采用**元数据索引 + GitHub PR 审核**架构：插件源码继续独立维护在各自的公开 HTTPS Git 仓库中，市场注册表仓库只维护单个插件的元数据清单（`plugins/<id>.json`）以及由 GitHub Actions 自动聚合发布的静态索引（`index.json`）。安装与更新完全复用框架既有的安全 Git 插件流水线。

## 整体流程

1. 开发者将插件发布到公开 HTTPS Git 仓库，满足 SakuBot Git 插件包结构（`plugin.json`、`__init__.py`、可选 `requirements.txt` 与 `web/`）。
2. 开发者在 SakuBot 控制台「插件与工具 → 插件市场 → 提交插件」填写表单，或手动向市场仓库（默认 `sakulin2025/sakubot-marketplace`）提交 PR 新增 `plugins/<id>.json`。
3. 市场仓库的 `validate-pr.yml` 自动执行：
   - 元数据 Schema、ID 规范、保留名冲突与仓库去重检查；
   - 浅克隆目标仓库，按与 SakuBot `plugin_git` 一致的规则校验 `plugin.json`、`__init__.py`（AST 含 `Extension`）、Python/JSON 语法、符号链接、体积/文件数、`requirements.txt` 与 `web/` 目录。
4. PR 审核合并至 `main` 后，`build-index.yml`（以及每日定时任务）自动聚合生成确定性的 `index.json`，同步插件最新 `version`、`requires_sakubot`、`page_mode`、`dependencies`、`latest_commit`、`updated_at` 与 GitHub Stars。
5. SakuBot 控制台按配置的多个市场源拉取 `index.json`，自动结合本地已安装目录和 `requires.sakubot` 兼容范围完成对账，提供一键安装与跳转 `GitSourceDialog` 检查更新。

## 独立市场仓库模板

本仓库的 [`marketplace-template/`](../marketplace-template) 目录包含可直接初始化独立 GitHub 市场仓库的全套文件：

- `registry.json`：市场源名称、仓库 `owner/repo`、分支与主页；
- `verified.json`：维护者管控的官方认证插件 ID 列表（配合 `.github/CODEOWNERS` 保护，外部 PR 无法在 `plugins/<id>.json` 内伪造 `verified`）；
- `plugins/*.json`：一插件一文件，预置 8 个官方预装插件与 `minecraft_status`；
- `scripts/validate_submission.py`：PR 自动校验脚本；
- `scripts/build_index.py`：索引聚合脚本（支持 `--offline` 与 `--check`）；
- `.github/workflows/validate-pr.yml` 与 `build-index.yml`：PR 校验与索引发布工作流。

## 索引协议（`schema_version: 1`）

### 单插件提交文件 `plugins/<id>.json`

```json
{
  "id": "minecraft_status",
  "name": "Minecraft 服务器状态",
  "summary": "Java/基岩服务器目录、状态查询、轮询、人数和在线变化主动事件",
  "author": {
    "name": "sakulin2025",
    "github": "sakulin2025",
    "url": "https://github.com/sakulin2025"
  },
  "repo": "https://github.com/sakulin2025/sbp-minecraft_status.git",
  "ref": "main",
  "subdir": "",
  "homepage": "https://github.com/sakulin2025/sbp-minecraft_status",
  "category": "integration",
  "tags": ["minecraft", "game", "monitor"],
  "icon": "monitor",
  "license": "MPL-2.0"
}
```

### 聚合索引 `index.json`

顶层字段包含 `schema_version`（固定 `1`）、`registry`、`generated_at` 与 `plugins` 数组。每个插件条目在提交字段基础上附带 `verified`、`version`、`requires_sakubot`、`page_mode`、`dependencies`、`latest_commit`、`updated_at` 与 `stars`。

## 控制台 API

所有接口均要求管理员令牌（`Authorization: Bearer <admin_token>`）：

| 方法与路径 | 说明 |
| --- | --- |
| `GET /api/plugin-marketplace?refresh=false` | 获取聚合后的市场快照、源状态、脱敏网络配置与本地对账后的插件列表 |
| `POST /api/plugin-marketplace/refresh` | 强制刷新全部或指定 `source_id` 的市场源索引 |
| `PUT /api/plugin-marketplace/settings` | 更新多市场源列表、`raw_mirror`、`git_mirror` 与可选 `github_token`（留空保持原值，`clear_github_token=true` 清除） |
| `POST /api/plugin-marketplace/install` | 校验兼容性与来源后委派至 `Control.submit('plugin.git_install', ...)` 排队安装 |

## 多源、缓存与安全策略

- **默认源覆写**：可通过环境变量 `SAKUBOT_MARKETPLACE_REPO=owner/repo` 覆写默认官方源仓库，或在控制台「市场源」弹窗中直接修改/追加多个 GitHub 或自定义 URL 市场源。
- **缓存与降级**：正常响应内存缓存 15 分钟，失败退避 2 分钟，并使用 `ETag`（`If-None-Match`）节省配额；同时将上次成功解析结果持久化在 SQLite KV（`marketplace:cache`），当远端暂不可达时降级展示缓存并提示源异常。
- **镜像与 Token 隔离**：
  - `raw_mirror` 支持前缀形式（如 `https://gh-proxy.com/`）或占位符模板（`{url}` / `{owner}` / `{repo}` / `{branch}` / `{path}`）；
  - `git_mirror` 仅针对 `https://github.com/...` 插件仓库生效，并在详情安装弹窗中由管理员显式勾选；
  - `github_token` 仅存储于 SQLite KV，不暴露给公开接口，且仅在请求主机为 `raw.githubusercontent.com` 或 `api.github.com` 时附带，跨主机重定向会自动剥离，绝不发往第三方镜像站。
- **仓库地址限制**：外部市场索引条目强制仅接受 `https://` 仓库地址（拒绝 `file://`、`ssh://` 与内嵌凭据）。
