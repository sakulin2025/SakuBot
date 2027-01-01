#!/usr/bin/env python3
"""Validate SakuBot plugin marketplace PR submissions against repository and package rules."""
from __future__ import annotations

import ast
import base64
import json
import os
import re
import xml.etree.ElementTree as ET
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

MAX_ICON_BYTES = 64 * 1024
MAX_SVG_ELEMENTS = 1000
MAX_SVG_DEPTH = 32
DEFAULT_ICON_NAMES = (
    "icon.svg",
    "icon.png",
    "icon.webp",
    "icon.jpeg",
    "icon.jpg",
)
MIME_BY_ICON_SUFFIX = {
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".webp": "image/webp",
    ".jpeg": "image/jpeg",
    ".jpg": "image/jpeg",
}
_XML_DECL_RE = re.compile(r"^\s*<\?xml(?:\s[^?]*)?\?>", re.IGNORECASE)
_XML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_CSS_COMMENT_RE = re.compile(r"/\*.*?\*/", re.DOTALL)
_FRAGMENT_REF_RE = re.compile(r"^#[A-Za-z_][A-Za-z0-9_.:-]*$")
_FORBIDDEN_CSS_RE = re.compile(
    r"@import\b|@charset\b|@namespace\b|@font-face\b|expression\s*\(|javascript\s*:|vbscript\s*:|data\s*:|behavior\s*:|-moz-binding|https?\s*:|//",
    re.IGNORECASE,
)
_FORBIDDEN_ATTR_VAL_RE = re.compile(
    r"javascript\s*:|vbscript\s*:|data\s*:|expression\s*\(|https?\s*:|//",
    re.IGNORECASE,
)
_COMPACT_FORBIDDEN_SCHEME_RE = re.compile(r"javascript:|vbscript:|data:", re.IGNORECASE)
SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"
XML_NS = "http://www.w3.org/XML/1998/namespace"
ALLOWED_SVG_TAGS = frozenset({
    "svg", "g", "defs", "symbol", "use", "clipPath", "mask", "pattern",
    "title", "desc",
    "path", "circle", "ellipse", "rect", "line", "polyline", "polygon",
    "linearGradient", "radialGradient", "stop",
    "filter", "feGaussianBlur", "feOffset", "feBlend", "feColorMatrix",
    "feComposite", "feFlood", "feMerge", "feMergeNode", "feDropShadow",
    "text", "tspan", "style",
})
ALLOWED_HREF_TAGS = frozenset({"use", "linearGradient", "radialGradient", "pattern", "filter"})
FORBIDDEN_SVG_ATTRS = frozenset({
    "src", "srcdoc", "action", "formaction", "ping", "poster", "background", "data",
})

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



def _split_svg_tag(name: str) -> tuple[str, str]:
    if name.startswith("{"):
        ns, _, local = name[1:].partition("}")
        return ns, local
    return "", name


def _validate_svg_url_calls(text: str, label: str) -> None:
    if "url(" not in text.lower() and not re.search(r"url\s*\(", text, re.IGNORECASE):
        return
    pos = 0
    for match in re.finditer(r"url\s*\(", text, re.IGNORECASE):
        end = text.find(")", match.end())
        if end < 0:
            raise ValidationError(f"{label}包含未闭合的 url()")
        inner = text[match.end():end].strip()
        if len(inner) >= 2 and inner[0] == inner[-1] and inner[0] in ("'", '"'):
            inner = inner[1:-1].strip()
        if not _FRAGMENT_REF_RE.fullmatch(inner):
            raise ValidationError(f"{label}仅允许站内片段引用 url(#id)")
        pos = end + 1
    if pos == 0:
        raise ValidationError(f"{label}包含无效的 url()")


def _validate_svg_css(css: str) -> None:
    if "\\" in css:
        raise ValidationError("SVG 样式不能包含反斜杠转义")
    cleaned = _CSS_COMMENT_RE.sub("", css)
    if "/*" in cleaned or "*/" in cleaned:
        raise ValidationError("SVG 样式注释无效")
    if _FORBIDDEN_CSS_RE.search(cleaned) or _COMPACT_FORBIDDEN_SCHEME_RE.search(re.sub(r"[\s\x00-\x1f]+", "", cleaned)):
        raise ValidationError("SVG 样式包含不允许的规则或外部引用")
    _validate_svg_url_calls(cleaned, "SVG 样式")


def _validate_svg_attr_value(value: str) -> None:
    if _FORBIDDEN_ATTR_VAL_RE.search(value) or _COMPACT_FORBIDDEN_SCHEME_RE.search(re.sub(r"[\s\x00-\x1f]+", "", value)):
        raise ValidationError("SVG 属性包含不允许的协议或外部引用")
    _validate_svg_url_calls(value, "SVG 属性")


def _validate_svg_bytes(content: bytes) -> bytes:
    if not content or len(content) > MAX_ICON_BYTES:
        raise ValidationError(f"SVG 图标大小须在 1 字节至 {MAX_ICON_BYTES // 1024} KiB 之间")
    if b"\x00" in content:
        raise ValidationError("SVG 图标包含非法空字节")
    try:
        text = content.decode("utf-8-sig")
    except UnicodeError:
        raise ValidationError("SVG 图标必须为有效 UTF-8 编码") from None

    stripped = _XML_DECL_RE.sub("", text, count=1)
    if "<?" in stripped:
        raise ValidationError("SVG 图标不允许包含 XML 处理指令")
    if re.search(r"<!(?!--)", stripped):
        raise ValidationError("SVG 图标不允许包含 DOCTYPE、ENTITY 或 CDATA 声明")
    no_comments = _XML_COMMENT_RE.sub("", stripped)
    if "<!--" in no_comments or "-->" in no_comments:
        raise ValidationError("SVG 图标注释格式无效")

    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        raise ValidationError("SVG 图标 XML 格式无效") from None

    root_ns, root_local = _split_svg_tag(root.tag)
    if root_ns not in ("", SVG_NS) or root_local != "svg":
        raise ValidationError("SVG 图标根节点必须为 <svg>")

    count = 0
    stack: list[tuple[ET.Element, int]] = [(root, 1)]
    while stack:
        elem, depth = stack.pop()
        count += 1
        if count > MAX_SVG_ELEMENTS:
            raise ValidationError(f"SVG 图标元素数量超过 {MAX_SVG_ELEMENTS} 上限")
        if depth > MAX_SVG_DEPTH:
            raise ValidationError(f"SVG 图标嵌套层级超过 {MAX_SVG_DEPTH} 上限")

        ns, local = _split_svg_tag(elem.tag)
        if ns not in ("", SVG_NS) or local not in ALLOWED_SVG_TAGS:
            raise ValidationError(f"SVG 图标包含不支持的元素：<{local}>")

        if local == "style":
            if len(elem):
                raise ValidationError("SVG <style> 不允许包含子元素")
            _validate_svg_css(elem.text or "")

        for raw_key, raw_val in elem.attrib.items():
            attr_ns, attr_local = _split_svg_tag(raw_key)
            attr_lower = attr_local.lower()
            if attr_lower.startswith("on") or attr_lower in FORBIDDEN_SVG_ATTRS:
                raise ValidationError(f"SVG 图标包含不允许的属性：{attr_local}")
            if attr_ns == "":
                pass
            elif attr_ns == XML_NS and attr_local in ("space", "lang"):
                pass
            elif attr_ns == XLINK_NS and attr_local == "href":
                pass
            else:
                raise ValidationError(f"SVG 图标包含不允许的属性命名空间：{raw_key}")

            if attr_lower == "href":
                if local not in ALLOWED_HREF_TAGS:
                    raise ValidationError(f"SVG 元素 <{local}> 不允许使用 href")
                if not _FRAGMENT_REF_RE.fullmatch(raw_val.strip()):
                    raise ValidationError("SVG href 仅允许站内片段引用（#id）")
            elif attr_lower == "style":
                _validate_svg_css(raw_val)
            else:
                _validate_svg_attr_value(raw_val)

        for child in elem:
            stack.append((child, depth + 1))

    return content


def _validate_icon_bytes(content: bytes, mime: str) -> bytes:
    if not content or len(content) > MAX_ICON_BYTES:
        raise ValidationError(f"插件图标大小须在 1 字节至 {MAX_ICON_BYTES // 1024} KiB 之间")
    if mime == "image/png":
        if not content.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValidationError("PNG 图标文件头无效")
        return content
    if mime == "image/jpeg":
        if not content.startswith(b"\xff\xd8\xff"):
            raise ValidationError("JPEG 图标文件头无效")
        return content
    if mime == "image/webp":
        if len(content) < 12 or not (content.startswith(b"RIFF") and content[8:12] == b"WEBP"):
            raise ValidationError("WebP 图标文件头无效")
        return content
    if mime == "image/svg+xml":
        return _validate_svg_bytes(content)
    raise ValidationError(f"不支持的插件图标类型：{mime}")


def _validate_icon_relative_path(raw: object) -> str:
    if not isinstance(raw, str):
        raise ValidationError("plugin.json 的 icon_file 必须是字符串")
    path = raw.strip()
    if not path:
        return ""
    if (len(path) > 200 or _has_control(path) or "\\" in path or ":" in path
            or path.startswith("/") or path.endswith("/")):
        raise ValidationError(f"plugin.json 的 icon_file 路径无效：{raw!r}")
    parts = path.split("/")
    if any(not part or part in (".", "..") or part in IGNORED_NAMES for part in parts):
        raise ValidationError(f"plugin.json 的 icon_file 路径无效：{raw!r}")
    if parts[0] == "web":
        raise ValidationError("plugin.json 的 icon_file 不能位于 web/ 目录下，请放在插件根目录或非 web 资源目录")
    suffix = Path(parts[-1]).suffix.lower()
    if suffix not in MIME_BY_ICON_SUFFIX:
        raise ValidationError("plugin.json 的 icon_file 仅支持 .svg、.png、.webp、.jpeg、.jpg")
    return "/".join(parts)


def _extract_icon_data(package: Path, manifest: dict) -> str:
    rel_path = ""
    if "icon_file" in manifest and manifest["icon_file"] is not None:
        rel_path = _validate_icon_relative_path(manifest["icon_file"])
        if not rel_path:
            return ""
    else:
        for candidate in DEFAULT_ICON_NAMES:
            target = package / candidate
            if target.is_symlink() or target.exists():
                rel_path = candidate
                break
        if not rel_path:
            return ""

    current = package
    for part in rel_path.split("/"):
        current = current / part
        if current.is_symlink():
            raise ValidationError(f"插件图标不能是符号链接：{rel_path}")
    if not current.is_file():
        raise ValidationError(f"插件图标文件不存在：{rel_path}")
    if not current.resolve().is_relative_to(package.resolve()):
        raise ValidationError(f"插件图标路径越界：{rel_path}")
    size = current.stat().st_size
    if size <= 0 or size > MAX_ICON_BYTES:
        raise ValidationError(f"插件图标 {rel_path} 大小须在 1 字节至 {MAX_ICON_BYTES // 1024} KiB 之间")
    mime = MIME_BY_ICON_SUFFIX[current.suffix.lower()]
    content = current.read_bytes()
    _validate_icon_bytes(content, mime)
    return f"data:{mime};base64,{base64.b64encode(content).decode('ascii')}"


def icon_style(metadata, is_svg):
    background = metadata.get('icon_background')
    mono = metadata.get('icon_monochrome', False)
    if type(mono) is not bool:
        raise ValidationError('icon_monochrome 必须为布尔值')
    if 'icon_background' in metadata:
        if not isinstance(background, str) or not re.fullmatch(r'#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?', background):
            raise ValidationError('icon_background 必须为 #RGB 或 #RRGGBB')
        if mono:
            raise ValidationError('icon_background 与 icon_monochrome=true 不能同时使用')
        return {'icon_background': background}
    if mono:
        if not is_svg:
            raise ValidationError('icon_monochrome 仅适用于 SVG 图标')
        return {'icon_monochrome': True}
    return {}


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
    if mode == "none" and (source or built):
        raise ValidationError("web.build=none 与页面入口文件冲突")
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
    icon_data = _extract_icon_data(package, manifest)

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
        "icon_data": icon_data,
        **icon_style(manifest, icon_data.startswith("data:image/svg+xml;")),
        "license": license_name,
        "version": version,
        "requires_sakubot": requires_sakubot,
        "page_mode": mode,
        "web": {"build": mode},
        "dependencies": dependencies,
    }
