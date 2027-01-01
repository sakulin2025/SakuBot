# 提交插件

普通作者新增或更新时，只修改 `plugins/<小写 GitHub 登录名>/<插件短 ID>/`。同一次插件 PR 不要改工作流、脚本、注册表或索引。下架可删除自己的整个插件目录。

`plugin.json` 的 `name` 与目录短 ID 一致。市场包 ID 由市场生成，例如 `plugins/alice/weather/` 对应 `weather@alice`。新安装使用短 ID，同一实例只能安装一个同名插件。已有运行时 ID 保持不变。声明资源时只填写局部 ID。使用 `label` 作为展示名，`version` 使用递增的三段版本号。发布者由目录与 PR 身份确定，`author` 只用于展示。

```json
{
  "name": "weather",
  "label": "天气查询",
  "version": "1.0.0",
  "summary": "查询天气与预报",
  "category": "utility",
  "tags": ["天气"],
  "requires": {"sakubot": ">=1.2.0"}
}
```

提供导出 Extension 的 `__init__.py`，按需提供 `requirements.txt`、`web/`、说明和许可证。只放发布所需文件。不要包含访问令牌、运行数据、虚拟环境、符号链接或 node_modules。插件不得人为限制文件大小。

## 自定义图标

图标在插件卡片、市场详情和菜单中使用同一圆角比例。PNG、JPEG、WebP 居中裁切铺满，SVG 保持比例并在四周各留 16% 空间。默认使用浅主题色背景。

- 原色图标可以在 `plugin.json` 中设置 `"icon_background": "#19345C"`，支持 `#RGB` 和 `#RRGGBB`。
- 透明底的单色 SVG 可设置 `"icon_monochrome": true`，按图形的不透明度使用当前主题主色，保留描边和镂空。请移除 SVG 中的实色底板。此模式不能同时设置 `icon_background`。

插件可以附带自定义图片图标，支持 `.svg`、`.png`、`.webp`、`.jpeg`、`.jpg`，单文件不超过 64 KiB：

- **自动发现**：在插件根目录放置 `icon.svg`、`icon.png`、`icon.webp`、`icon.jpeg` 或 `icon.jpg`（按此优先级）即可自动识别。
- **显式声明**：也可在 `plugin.json` 中使用 `"icon_file": "assets/icon.png"` 指定相对路径（不得位于 `web/` 目录内，写 `""` 可关闭自动发现）。
- **向下兼容**：建议继续在 `plugin.json` 保留 `"icon"` 内置图标名（如 `"chat"`），作为加载失败及旧版 SakuBot 的回退图标。
- **SVG 安全审查**：`.svg` 图标会经过严格静态白名单审查，禁止 `DOCTYPE`/`ENTITY`、`<script>`、`<foreignObject>`、`<image>`、`<a>`、动画元素、事件属性（`on*`）、外部链接（仅允许站内 `#id` 引用）及高危 CSS 规则。

## 页面发布方式

在 plugin.json 的 web.build 指定模式。省略时根据入口推断，两个入口同时存在时优先 sdk。只提交可读的 Python 后端，暂不接受原生动态库和 Python 字节码。

| 模式 | 提交内容 | 市场处理 |
|---|---|---|
| none | 两个入口文件均不存在 | 直接打包 |
| sdk | web/index.html、Vue 或 TypeScript 源码、可选 web/public | 使用固定的 SakuBot SDK 编译，忽略已有 dist |
| prebuilt | web/dist/index.html 和运行资源，可另附页面源码供审核 | 只分发 web/dist，不重复编译 |

使用 React、自定义依赖或特殊工具链时，请在本地编译并把完整 dist 纳入 Git。页面资源请使用相对路径。预构建插件鼓励附可读源码或主页链接。允许常规压缩，请勿故意混淆业务逻辑。审核用源码应放在 web 下的 dist 目录之外。

WASM 文件必须在 web.assets 中逐个声明路径、来源和用途。sdk 使用 web/public，prebuilt 使用 web/dist。以下是 plugin.json 中的一个字段示例。

```json
{
  "web": {
    "build": "sdk",
    "assets": [
      {"path": "web/public/decoder.wasm", "origin": "作者自研", "purpose": "解码图片"}
    ]
  }
}
```

市场生成 sakubot-release.json 和构建修订号，请勿手填。标准页面仅支持框架 SDK 自带依赖，禁止提交额外的 Vite 或 PostCSS 配置。

## 命令行

安装 Python 3.13、packaging、Git 和 GitHub CLI。首次发布前用 `gh auth login` 登录。也可直接 Fork 市场仓库，复制插件目录并发起 PR。

```sh
scripts/sakubot-plugin init /path/to/weather
scripts/sakubot-plugin validate /path/to/weather
scripts/sakubot-plugin publish /path/to/weather
```

发布命令要求插件目录为干净的独立 Git 仓库根目录，使用 HEAD 源码快照。它会创建分支、按需 Fork 并发起 PR。自建市场请附加 `--market owner/repo`。更新已有插件时必须提高版本。

## 市场维护插件

仓库管理员可以通过 PR 维护 `plugins/root/<市场缩写>_<插件短 ID>/`。例如 `sbp_devtool@root`。前缀由市场自行约定，发布后应保持稳定。管理员可用 `scripts/sakubot-plugin publish /path/to/plugin --market-owned` 投稿。PR 校验按投稿人账号检查管理权限，登录名恰好为 root 的普通用户也不能占用该目录。管理权限不允许替其他作者修改插件。

首次启用时先将工作流及校验脚本合入 main，再单独投稿插件。PR 使用基线版本的校验脚本。请将校验设为合并必需检查，并限制工作流和校验脚本的修改权限。
