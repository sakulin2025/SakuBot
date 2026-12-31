#!/usr/bin/env python3
"""Validate SakuBot plugin marketplace PR submissions against repository and package rules."""
from __future__ import annotations

import ast
import json
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

try:
    from packaging.requirements import InvalidRequirement, Requirement
    from packaging.specifiers import InvalidSpecifier, SpecifierSet
except ImportError:  # pragma: no cover - fallback when packaging is unavailable locally
    Requirement = None
    InvalidRequirement = ValueError
    SpecifierSet = None
    InvalidSpecifier = ValueError


ID_RE = re.compile(r"^[a-z][a-z0-9_]{0,40}$")
SEMVER_RE = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$"
)
GITHUB_USER_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?$")
ICON_RE = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
REPO_SLUG_RE = re.compile(r"^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$")

SYSTEM_IDS = frozenset({
    "apis", "arrangements", "calendar", "memory", "messaging", "scripts",
    "skills", "states", "system_control", "timers", "utilities", "web", "workspace",
})
BUILTIN_IDS = frozenset({"office"})
ALIASES = frozenset({"pdf", "documents", "spreadsheets"})
RETIRED_IDS = frozenset({"affect", "team", "subagents", "virtual_life"})
RESERVED_IDS = SYSTEM_IDS | BUILTIN_IDS | ALIASES | RETIRED_IDS

CATEGORIES = (
    "messaging",
    "integration",
    "media",
    "smart_home",
    "productivity",
    "utility",
    "other",
)
CATEGORY_SET = frozenset(CATEGORIES)

GROUP_TO_CATEGORY = {
    "conversation": "messaging",
    "smart_home": "smart_home",
    "media": "media",
    "productivity": "productivity",
    "network": "integration",
}

IGNORED_NAMES = frozenset({"__pycache__", ".git", ".venv", "node_modules", ".DS_Store", ".env"})
MAX_EXPANDED_BYTES = 150 * 1024 * 1024
MAX_FILES = 5000

class ValidationError(ValueError):
    """Raised when a marketplace submission or plugin package fails validation."""


def _has_control(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def _clean_text(value: object, max_len: int) -> str:
    if not isinstance(value, str):
        return ""
    cleaned = re.sub(r"\s+", " ", value).strip()
    if not cleaned or _has_control(cleaned):
        return ""
    return cleaned[:max_len].strip()


def validate_http_url(url: object, field: str, *, required: bool = False, max_len: int = 500) -> str:
    if url in (None, ""):
        if required:
            raise ValidationError(f"{field} 不能为空")
        return ""
    if not isinstance(url, str):
        raise ValidationError(f"{field} 必须是字符串")
    url = url.strip()
    if len(url) > max_len or _has_control(url) or any(ch.isspace() for ch in url):
        raise ValidationError(f"{field} 格式无效")
    parsed = urlsplit(url)
    if parsed.scheme.lower() not in ("https", "http") or not parsed.hostname:
        raise ValidationError(f"{field} 必须为 http(s):// 链接")
    if parsed.username is not None or parsed.password is not None:
        raise ValidationError(f"{field} 不能包含账号或密码")
    return url


def _safe_http_url(url: object, max_len: int = 500) -> str:
    try:
        return validate_http_url(url, "url", required=False, max_len=max_len)
    except ValidationError:
        return ""


def github_owner_from_repo(repo_url: str) -> str:
    parsed = urlsplit(repo_url.strip())
    if parsed.scheme.lower() != "https" or (parsed.hostname or "").lower() != "github.com":
        return ""
    parts = [part for part in parsed.path.strip("/").split("/") if part]
    if len(parts) < 2:
        return ""
    owner = parts[0].strip()
    return owner if GITHUB_USER_RE.fullmatch(owner) else ""


def sanitize_tags(raw: object) -> list[str]:
    if not isinstance(raw, list):
        return []
    tags: list[str] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, str):
            continue
        clean = item.strip().lower()
        if not 1 <= len(clean) <= 24 or _has_control(clean):
            continue
        if clean not in seen:
            seen.add(clean)
            tags.append(clean)
        if len(tags) >= 8:
            break
    return tags


def _scan_package_tree(package: Path) -> list[Path]:
    files: list[Path] = []
    total = 0
    for current, dirs, names in os.walk(package, topdown=True, followlinks=False):
        current_path = Path(current)
        kept = []
        for name in sorted(dirs):
            if name in IGNORED_NAMES:
                raise ValidationError(f"不允许发布 {name}")
            path = current_path / name
            if path.is_symlink():
                raise ValidationError(f"插件包不能包含符号链接：{path.relative_to(package)}")
            kept.append(name)
        dirs[:] = kept
        for name in sorted(names):
            if name in IGNORED_NAMES:
                raise ValidationError(f"不允许发布 {name}")
            path = current_path / name
            if path.is_symlink():
                raise ValidationError(f"插件包不能包含符号链接：{path.relative_to(package)}")
            if not path.is_file():
                continue
            total += path.stat().st_size
            if total > MAX_EXPANDED_BYTES:
                raise ValidationError("插件包解压体积超过 150 MiB 上限")
            files.append(path.relative_to(package))
            if len(files) > MAX_FILES:
                raise ValidationError("插件包文件数量超过 5000 上限")
    return files


def _validate_requirements(package: Path) -> list[str]:
    req_file = package / "requirements.txt"
    if req_file.is_symlink():
        raise ValidationError("requirements.txt 不能是符号链接")
    if not req_file.is_file():
        return []
    try:
        lines = req_file.read_text(encoding="utf-8-sig").splitlines()
    except UnicodeError:
        raise ValidationError("requirements.txt 编码无效") from None
    result: list[str] = []
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("-") or "://" in line or line.lower().endswith(".whl"):
            raise ValidationError(f"requirements.txt 仅允许 PyPI 包声明：{line}")
        if Requirement is not None:
            try:
                req = Requirement(line)
            except InvalidRequirement:
                raise ValidationError(f"requirements.txt 依赖语法无效：{line}") from None
            if req.url or req.name.lower().endswith(".whl"):
                raise ValidationError(f"requirements.txt 不支持外部 URL 或本地 wheel：{line}")
            result.append(str(req))
        else:
            result.append(line)
    return result


def _has_extension_export(tree: ast.Module) -> bool:
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == "Extension":
            return True
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "Extension":
                    return True
        if isinstance(node, (ast.ImportFrom, ast.Import)):
            for alias in node.names:
                if (alias.asname or alias.name) == "Extension":
                    return True
    return False


def _extract_init_hints(tree: ast.Module) -> dict:
    docstring = ast.get_docstring(tree) or ""
    if not docstring:
        for node in tree.body:
            if isinstance(node, ast.ClassDef) and node.name == "Extension":
                docstring = ast.get_docstring(node) or ""
                break
    doc_summary = ""
    if docstring:
        first_para = docstring.strip().split("\n\n", 1)[0]
        doc_summary = _clean_text(first_para, 200)

    icon = ""
    group_id = ""
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if not (isinstance(func, ast.Attribute) and func.attr in ("page", "management")):
            continue
        for kw in node.keywords:
            if kw.arg == "icon" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                candidate = kw.value.value.strip()
                if ICON_RE.fullmatch(candidate) and not icon:
                    icon = candidate
            elif kw.arg == "group_id" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                candidate = kw.value.value.strip()
                if candidate in GROUP_TO_CATEGORY and not group_id:
                    group_id = candidate

    return {
        "docstring": doc_summary,
        "icon": icon,
        "category": GROUP_TO_CATEGORY.get(group_id, ""),
    }


def _strip_markdown(text: str) -> str:
    text = re.sub(r"!\[[^\]]*\]\([^)]+\)", "", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"`([^`]+)`", r"\1", text)
    text = re.sub(r"\*\*([^*]+)\*\*", r"\1", text)
    text = re.sub(r"__([^_]+)__", r"\1", text)
    text = re.sub(r"~~([^~]+)~~", r"\1", text)
    text = re.sub(r"(?<!\w)\*([^*]+)\*(?!\w)", r"\1", text)
    return _clean_text(text, 200)


def _extract_readme_summary(package: Path, repo_dir: Path) -> str:
    candidates = [
        package / "README.md",
        package / "readme.md",
        repo_dir / "README.md",
        repo_dir / "readme.md",
    ]
    seen: set[Path] = set()
    for path in candidates:
        if path in seen or path.is_symlink() or not path.is_file():
            continue
        seen.add(path)
        try:
            text = path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeError):
            continue
        in_fence = False
        paragraph: list[str] = []
        for raw_line in text.splitlines():
            line = raw_line.strip()
            if line.startswith("```") or line.startswith("~~~"):
                in_fence = not in_fence
                if paragraph:
                    break
                continue
            if in_fence:
                continue
            if not line:
                if paragraph:
                    break
                continue
            if (line.startswith("#") or line.startswith(">") or line.startswith("<")
                    or line.startswith("![") or line.startswith("[![")
                    or re.fullmatch(r"[-=*_]{3,}", line)
                    or re.match(r"^(?:[-*+]|\d+\.)\s+", line)):
                if paragraph:
                    break
                continue
            paragraph.append(line)
        summary = _strip_markdown(" ".join(paragraph))
        if summary:
            return summary
    return ""


def _detect_license(package: Path, repo_dir: Path) -> str:
    names = ("LICENSE", "LICENSE.md", "LICENSE.txt", "COPYING")
    candidates = [package / name for name in names] + [repo_dir / name for name in names]
    seen: set[Path] = set()
    for path in candidates:
        if path in seen or path.is_symlink() or not path.is_file():
            continue
        seen.add(path)
        try:
            head = path.read_text(encoding="utf-8-sig", errors="replace")[:2000]
        except OSError:
            continue
        lower = head.lower()
        if "mozilla public license" in lower and "2.0" in lower:
            return "MPL-2.0"
        if "apache license" in lower and "2.0" in lower:
            return "Apache-2.0"
        if "mit license" in lower or "permission is hereby granted, free of charge" in lower:
            return "MIT"
        if "gnu affero general public license" in lower and "version 3" in lower:
            return "AGPL-3.0"
        if "gnu lesser general public license" in lower and "version 3" in lower:
            return "LGPL-3.0"
        if "gnu general public license" in lower and "version 3" in lower:
            return "GPL-3.0"
        if "isc license" in lower:
            return "ISC"
        if "redistribution and use in source and binary forms" in lower:
            return "BSD-3-Clause" if "neither the name of" in lower else "BSD-2-Clause"
    return ""


def _extract_author(manifest: dict, repo_url: str, git_author: str) -> dict:
    gh_owner = github_owner_from_repo(repo_url)
    raw = manifest.get("author")
    if isinstance(raw, dict):
        name = _clean_text(raw.get("name"), 60)
        gh_raw = raw.get("github")
        github = gh_raw.strip() if isinstance(gh_raw, str) and GITHUB_USER_RE.fullmatch(gh_raw.strip()) else ""
        url = _safe_http_url(raw.get("url"))
        if not github and gh_owner and (not name or name.lower() == gh_owner.lower()):
            github = gh_owner
        if not url and github:
            url = f"https://github.com/{github}"
        if name or github:
            return {"name": name or github, "github": github, "url": url}
    elif isinstance(raw, str):
        name = _clean_text(raw, 60)
        if name:
            github = gh_owner if gh_owner and name.lower() == gh_owner.lower() else ""
            url = f"https://github.com/{github}" if github else ""
            return {"name": name, "github": github, "url": url}

    if gh_owner:
        return {"name": gh_owner, "github": gh_owner, "url": f"https://github.com/{gh_owner}"}
    clean_git = _clean_text(git_author, 60)
    return {"name": clean_git, "github": "", "url": ""}



def inspect_package(package: Path, publisher: str, plugin_id: str) -> dict:
    if (not GITHUB_USER_RE.fullmatch(publisher) or publisher.lower() != publisher
            or not ID_RE.fullmatch(plugin_id) or plugin_id in RESERVED_IDS):
        raise ValidationError(f"发布者或插件 ID 无效：{publisher}/{plugin_id}")
    if package.is_symlink() or package.parent.is_symlink() or not package.is_dir():
        raise ValidationError("插件路径无效")
    repo_dir = package
    entry = {"id": plugin_id}
    repo_url = f"https://github.com/{publisher}/sbp-{plugin_id}"
    git_author = publisher
    manifest_path = package / "plugin.json"
    if manifest_path.is_symlink() or not manifest_path.is_file():
        raise ValidationError("插件包缺少 plugin.json")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, UnicodeError):
        raise ValidationError("plugin.json 不是有效 JSON") from None
    if not isinstance(manifest, dict):
        raise ValidationError("plugin.json 必须是 JSON 对象")
    if manifest.get("name") != entry["id"]:
        raise ValidationError(
            f"plugin.json 的 name ({manifest.get('name')!r}) 与提交 id ({entry['id']!r}) 不一致"
        )

    version = manifest.get("version") or ""
    if not isinstance(version, str) or len(version) > 80 or not SEMVER_RE.fullmatch(version):
        raise ValidationError(f"plugin.json version 须为 SemVer：{version!r}")

    requires_sakubot = ""
    requires = manifest.get("requires")
    if requires is not None:
        if not isinstance(requires, dict):
            raise ValidationError("plugin.json 的 requires 必须是对象")
        req_ver = requires.get("sakubot")
        if req_ver is not None:
            if not isinstance(req_ver, str) or not req_ver.strip():
                raise ValidationError("requires.sakubot 版本范围无效")
            if SpecifierSet is not None:
                try:
                    SpecifierSet(req_ver)
                except InvalidSpecifier:
                    raise ValidationError(f"requires.sakubot 版本范围无效：{req_ver!r}") from None
            requires_sakubot = req_ver.strip()

    init_path = package / "__init__.py"
    if init_path.is_symlink() or not init_path.is_file():
        raise ValidationError("插件包缺少 __init__.py")
    try:
        init_tree = ast.parse(init_path.read_text(encoding="utf-8-sig"), filename="__init__.py")
    except (SyntaxError, UnicodeError) as exc:
        raise ValidationError(f"__init__.py 语法或编码错误：{exc}") from None
    if not _has_extension_export(init_tree):
        raise ValidationError("__init__.py 未定义或导出 Extension 类")

    files = _scan_package_tree(package)
    for relative in files:
        if relative.parts[:2] == ("web", "dist"):
            continue
        target = package / relative
        if target.suffix == ".py":
            try:
                ast.parse(target.read_text(encoding="utf-8-sig"), filename=str(relative))
            except (SyntaxError, UnicodeError) as exc:
                raise ValidationError(f"Python 语法错误 {relative}：{exc}") from None
        elif target.suffix == ".json":
            try:
                json.loads(target.read_text(encoding="utf-8-sig"))
            except (ValueError, UnicodeError) as exc:
                raise ValidationError(f"JSON 格式错误 {relative}：{exc}") from None

    dependencies = _validate_requirements(package)

    web_dir = package / "web"
    web = manifest.get("web", {})
    if not isinstance(web, dict) or set(web) - {"build", "assets"}:
        raise ValidationError("web 仅支持 build 和 assets")
    source = (web_dir / "index.html").is_file()
    built = (web_dir / "dist/index.html").is_file()
    mode = web.get("build", "sdk" if source else "prebuilt" if built else "none")
    if mode not in ("sdk", "prebuilt", "none"):
        raise ValidationError("web.build 仅支持 sdk、prebuilt、none")
    if mode == "sdk" and not source:
        raise ValidationError("sdk 需要 web/index.html")
    if mode == "prebuilt" and not built:
        raise ValidationError("prebuilt 需要 web/dist/index.html")
    if mode == "none" and web_dir.exists():
        raise ValidationError("无页面插件不能包含 web 目录")
    assets = web.get("assets", [])
    if not isinstance(assets, list):
        raise ValidationError("web.assets 必须是数组")
    declared = set()
    for asset in assets:
        if not isinstance(asset, dict) or not all(isinstance(asset.get(k), str) and asset[k].strip()
                                                  for k in ("path", "origin", "purpose")):
            raise ValidationError("静态资源须声明 path、origin 和 purpose")
        declared.add(asset["path"])
    for relative in files:
        if mode == 'sdk' and relative.parts[0] == 'web' and (
                relative.name == 'package.json' or relative.name.startswith(('postcss.config.', '.postcssrc', 'vite.config.'))):
            raise ValidationError("SDK 页面不能包含自定义构建配置，请使用 prebuilt")
        if relative.as_posix() == 'sakubot-release.json':
            raise ValidationError('发行信息由市场生成')
        if relative.suffix.lower() in {".pyd", ".dll", ".dylib", ".so", ".pyc"} or ".so." in relative.name:
            raise ValidationError(f"暂不分发原生库或 Python 字节码：{relative}")
        if relative.suffix.lower() == ".wasm":
            prefix = ("web", "public" if mode == "sdk" else "dist")
            if relative.parts[:2] != prefix or relative.as_posix() not in declared:
                raise ValidationError(f"WASM 须放入指定静态目录并声明用途和来源：{relative}")
    if declared - {p.as_posix() for p in files}:
        raise ValidationError("web.assets 引用了不存在的文件")

    init_hints = _extract_init_hints(init_tree)
    name = _clean_text(manifest.get("label") or manifest.get("title"), 60) or entry["id"]

    raw_icon = manifest.get("icon")
    icon = raw_icon.strip() if isinstance(raw_icon, str) and ICON_RE.fullmatch(raw_icon.strip()) else ""
    if not icon:
        icon = init_hints["icon"] or "plugins"

    summary = (
        _clean_text(manifest.get("summary") or manifest.get("description"), 200)
        or init_hints["docstring"]
        or _extract_readme_summary(package, repo_dir)
    )

    raw_category = manifest.get("category")
    category = raw_category.strip() if isinstance(raw_category, str) and raw_category.strip() in CATEGORY_SET else ""
    if not category:
        category = init_hints["category"]

    tags = sanitize_tags(manifest.get("tags"))
    license_name = _clean_text(manifest.get("license"), 40) or _detect_license(package, repo_dir)
    homepage = _safe_http_url(manifest.get("homepage"))
    author = ({'name': '市场维护者', 'github': '', 'url': ''} if publisher == 'root'
              else _extract_author(manifest, repo_url, git_author))

    return {
        "name": name,
        "summary": summary,
        "author": author,
        "homepage": homepage,
        "category": category,
        "tags": tags,
        "icon": icon,
        "license": license_name,
        "version": version,
        "requires_sakubot": requires_sakubot,
        "page_mode": mode,
        "web": {"build": mode},
        "dependencies": dependencies,
    }
