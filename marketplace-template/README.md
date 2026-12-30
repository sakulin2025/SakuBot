# SakuBot 插件市场注册表

本仓库是 [SakuBot](https://github.com/sakulin2025/SakuBot) 的 GitHub PR 驱动插件市场索引仓库。插件源码保留在开发者各自的独立 Git 仓库中，本仓库仅记录每个插件经过审核的仓库地址与精确 `commit` 编号，由 CI 自动从该 `commit` 提取名称、图标、描述、依赖等全部元信息并聚合生成静态索引 `index.json`。

## 目录结构

```text
.
├── registry.json                      # 市场源基本信息
├── verified.json                      # 维护者管控的官方认证插件 ID 列表
├── index.json                         # GitHub Actions 自动聚合生成的静态索引（请勿手动修改）
├── plugins/
│   └── <plugin_id>.json               # 每个插件的仓库与 commit 锁定文件（避免 PR 冲突）
├── scripts/
│   ├── validate_submission.py         # PR 自动校验脚本（Schema + 精确 commit 插件包校验）
│   └── build_index.py                 # 合并后与定时聚合脚本（自动抓取元信息）
└── .github/
    ├── CODEOWNERS
    ├── PULL_REQUEST_TEMPLATE.md
    └── workflows/
        ├── validate-pr.yml            # PR 校验工作流
        └── build-index.yml            # 索引聚合发布工作流
```

## 提交与更新插件

请阅读 [CONTRIBUTING.md](CONTRIBUTING.md) 或直接在 SakuBot 控制台「插件与工具 → 插件市场 → 提交插件」中填写仓库与 `commit` 编号并一键跳转 GitHub 创建 PR。更新插件时只需提交 PR 修改 `commit` 编号。

## 本地验证

```bash
pip install packaging
python3 scripts/validate_submission.py --all --skip-remote
python3 scripts/validate_submission.py --files plugins/minecraft_status.json
python3 scripts/build_index.py --offline --check
```
