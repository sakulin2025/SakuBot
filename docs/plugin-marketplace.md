# SakuBot 插件市场（GitHub PR 驱动）

SakuBot 插件市场采用**精确 Commit 索引 + GitHub PR 审核**架构：插件源码继续独立维护在各自的公开 HTTPS Git 仓库中，市场注册表仓库仅记录每个插件经过审核的仓库地址与精确 `commit` 编号（`plugins/<id>.json`），由 GitHub Actions 自动从对应 `commit` 拉取图标、名称、描述、依赖等全部元信息并聚合发布静态索引（`index.json`）。安装与更新复用框架既有的安全 Git 插件流水线，并对市场安装的插件实施市场源绑定与审核提交检查。

## 整体流程

1. 开发者将插件发布到公开 HTTPS Git 仓库，满足 SakuBot Git 插件包结构（`plugin.json`、`__init__.py`、可选 `requirements.txt` 与 `web/`），并在 `plugin.json`（及可选 `README.md`/`LICENSE`）中维护名称、图标、描述等元信息。
2. 开发者在 SakuBot 控制台「插件与工具 → 插件市场 → 提交插件」填写插件 ID、仓库地址与完整 `commit` 编号（多插件仓库可附 `subdir`），或手动向市场仓库（默认 `sakulin2025/sakubot-marketplace`）提交 PR 新增或更新 `plugins/<id>.json`。
3. 市场仓库的 `validate-pr.yml` 自动执行：
   - 元数据 Schema、ID 规范、保留名冲突与仓库去重检查（强制要求完整 40/64 位 `commit`，禁止 `ref` 分支/标签，禁止手填由市场自动获取的元信息字段）；
   - 精确检出指定 `commit`，按与 SakuBot `plugin_git` 一致的规则校验 `plugin.json`、`__init__.py`（AST 含 `Extension`）、Python/JSON 语法、符号链接、体积/文件数、`requirements.txt` 与 `web/` 目录。
4. PR 审核合并至 `main` 后，`build-index.yml` 自动检出该精确 `commit` 并提取 `name`、`icon`、`summary`、`author`、`category`、`tags`、`license`、`homepage`、`version`、`requires_sakubot`、`page_mode`、`dependencies`、`updated_at` 与 GitHub Stars，生成确定性的 `index.json`。后续发布新版本只需提交 PR 更新 `commit` 编号。
5. 从市场安装的插件自动标记为**市场插件**并记录绑定的市场源，且固定拉取市场注册的精确 `commit`：
   - 检查更新时默认向**绑定的市场源**获取最新审核的 `commit` 编号，再去对应 Git 仓库校验并拉取该精确 `commit`（而非直接拉取仓库分支的未审核最新提交）；
   - 在插件的「Git 来源」弹窗中可执行**解除市场绑定**（含风险提示与二次确认）；解除后自动解析仓库默认分支，后续检查更新将直接从 Git 仓库拉取。

## 独立市场仓库模板

本仓库的 [`marketplace-template/`](../marketplace-template) 目录包含可直接初始化独立 GitHub 市场仓库的全套文件：

- `registry.json`：市场源名称、仓库 `owner/repo`、分支与主页；
- `verified.json`：维护者管控的官方认证插件 ID 列表（配合 `.github/CODEOWNERS` 保护，外部 PR 无法在 `plugins/<id>.json` 内伪造 `verified`）；
- `plugins/*.json`：一插件一文件，仅声明 `repo`、`commit`（及可选 `subdir`）；
- `scripts/validate_submission.py`：PR 自动校验与元信息自动提取脚本；
- `scripts/build_index.py`：索引聚合脚本（支持 `--offline` 与 `--check`）；
- `.github/workflows/validate-pr.yml` 与 `build-index.yml`：PR 校验与索引发布工作流。

## 索引协议（`schema_version: 1`）

### 单插件提交文件 `plugins/<id>.json`

```json
{
  "repo": "https://github.com/sakulin2025/sbp-minecraft_status.git",
  "commit": "aa0b0f9ce9d1661479ae2a52705ab4587fbae782"
}
```

多插件仓库可额外提供 `"subdir": "path/to/plugin"`。不允许填写 `ref`、名称、图标、描述等字段，所有展示元信息均由市场从对应 `commit` 与仓库自动获取。

### 聚合索引 `index.json`

顶层字段包含 `schema_version`（固定 `1`）、`registry`、`generated_at` 与 `plugins` 数组。每个插件条目包含 `id`、`repo`、`commit`（同时保留 `latest_commit` 兼容字段）、`subdir`、`verified` 以及自动提取的 `name`、`summary`、`icon`、`author`、`homepage`、`category`、`tags`、`license`、`version`、`requires_sakubot`、`page_mode`、`dependencies`、`updated_at` 与 `stars`。

## 控制台 API

所有接口均要求管理员令牌（`Authorization: Bearer <admin_token>`）：

| 方法与路径 | 说明 |
| --- | --- |
| `GET /api/plugin-marketplace?refresh=false` | 获取聚合后的市场快照、源状态、脱敏网络配置与本地对账后的插件列表 |
| `POST /api/plugin-marketplace/refresh` | 强制刷新全部或指定 `source_id` 的市场源索引 |
| `PUT /api/plugin-marketplace/settings` | 更新多市场源列表、`raw_mirror`、`git_mirror` 与可选 `github_token`（留空保持原值，`clear_github_token=true` 清除） |
| `POST /api/plugin-marketplace/install` | 校验兼容性与精确 `commit` 后委派至 `Control.submit('plugin.git_install', ...)` 排队安装，并记录市场源绑定 |
| `POST /api/plugins/{id}/git-check` | 检查更新；市场绑定插件先向绑定市场源获取最新 `commit`，再去对应仓库校验该 `commit` |
| `POST /api/plugins/{id}/git-update` | 排队拉取更新；市场绑定插件只拉取市场指定的精确 `commit` |
| `POST /api/plugins/{id}/git-unbind-marketplace` | 解除市场绑定（需 `{"confirm": true}`），解除后转为直接从 Git 仓库检查并拉取更新 |

## 多源、缓存与安全策略

- **默认源覆写**：可通过环境变量 `SAKUBOT_MARKETPLACE_REPO=owner/repo` 覆写默认官方源仓库，或在控制台「市场源」弹窗中直接修改/追加多个 GitHub 或自定义 URL 市场源。
- **缓存与降级**：正常响应内存缓存 15 分钟，失败退避 2 分钟，并使用 `ETag`（`If-None-Match`）节省配额；同时将上次成功解析结果持久化在 SQLite KV（`marketplace:cache`），当远端暂不可达时降级展示缓存并提示源异常。对市场绑定插件执行 `git-check` 时会强制校验市场最新状态（携带 `ETag`），若市场源不可达或已下架则拒绝静默回退到未审核仓库分支。
- **镜像与 Token 隔离**：
  - `raw_mirror` 支持前缀形式（如 `https://gh-proxy.com/`）或占位符模板（`{url}` / `{owner}` / `{repo}` / `{branch}` / `{path}`）；
  - `git_mirror` 仅针对 `https://github.com/...` 插件仓库生效，并在详情安装弹窗中由管理员显式勾选（市场绑定记录是否使用镜像，后续更新沿用该策略）；
  - `github_token` 仅存储于 SQLite KV，不暴露给公开接口，且仅在请求主机为 `raw.githubusercontent.com` 或 `api.github.com` 时附带，跨主机重定向会自动剥离，绝不发往第三方镜像站。
- **仓库地址限制**：外部市场索引条目强制仅接受 `https://` 仓库地址（拒绝 `file://`、`ssh://` 与内嵌凭据）。
