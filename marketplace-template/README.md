# SakuBot 插件市场

市场包 ID 为 `短ID@小写发布者`，例如 `qq@sakulin2025`。每个插件的发布源码位于 `plugins/<publisher>/<id>/`。开发者通过 [源码 PR](CONTRIBUTING.md) 发布。客户端只读取静态的 v2 索引和选定版本的 ZIP。

## 初始化

1. 修改 `registry.json` 的仓库、主页和名称，设置 `.github/CODEOWNERS`。默认分支使用 main。
2. 在 GitHub 中要求插件变更通过 Validate plugin source 和维护者审核。保护工作流、校验脚本、注册信息和索引。允许发布工作流写入索引和创建 Release。
3. 首次导入由维护者审核完整源码后合并，手动运行 Publish marketplace。后续插件变更会自动发布。不要提前提交本地生成的索引。

## 构建

安装 Python 3.13、packaging、Git 和 Docker。以下命令在市场根目录执行。

```sh
sh scripts/prepare-sdk.sh
python scripts/build_index.py --rebuild
```

本地已有框架仓库时，可用 `SAKUBOT_SOURCE=/path/to/sakubot sh scripts/prepare-sdk.sh` 从本地导出锁定的 Git 提交。SDK 镜像使用 `scripts/sdk.json` 指定的框架提交、`frontend/package-lock.json` 和固定 Node 镜像。标准页面在独立的断网容器内编译，只有当前页面副本与输出目录对容器可见。市场不安装插件自己的 npm 依赖，不运行插件提供的构建命令。

PR 使用基准分支的校验器和 SDK 配置，检查提交者、源码、依赖、版本与资源，对标准页面试编译。合并后 build 任务只有仓库读取权限，产物通过工作流制品传给单独的 publish 任务。后者先发布不可覆盖的安装包，最后提交索引。如果发布期间主分支已变化，请重新运行工作流。

## 修订与重建

产物位于 `dist/`。增量构建以根目录已发布的 `index.json` 为准，没有已发布索引时使用本地输出索引。首次本地准备完整镜像请使用 `--rebuild` 生成所有 ZIP。插件作者变更源码时必须提高版本，新版本从 r1 开始。

维护者修改 `scripts/sdk.json` 中的 commit 和 version 切换 SDK。同一 SDK 下需要更新构建工具链时提高 generation。两者都会让源码未变的 sdk 插件获得新修订，其他模式沿用原包。手动全量重建不会凭空增加修订，相同版本和修订必须得到相同 SHA-256。不要通过替换旧 Release 修复问题。

静态校验不能替代人工审核。合并前检查依赖、外部请求、文件访问、权限变化、预构建资源来源和再分发许可。删除目录只下架插件，保留历史 Release。
