#!/usr/bin/env python3
"""Validate SakuBot plugin marketplace PR submissions against repository and package rules."""
from __future__ import annotations

import argparse
import ast
import json
import os
import re
import subprocess
import sys
import tempfile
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
HEX_REF_RE = re.compile(r"^(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})$")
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

ALLOWED_SUBMISSION_KEYS = frozenset({"repo", "commit", "subdir"})
REQUIRED_SUBMISSION_KEYS = frozenset({"repo", "commit"})
AUTO_METADATA_KEYS = frozenset({
    "id", "name", "label", "summary", "description", "author", "homepage",
    "category", "tags", "icon", "license", "version", "verified",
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


def validate_repo_url(url: object, *, allow_file_repo: bool = False) -> str:
    if not isinstance(url, str):
        raise ValidationError("repo 必须是字符串")
    url = url.strip()
    if not url or len(url) > 2000:
        raise ValidationError("repo 长度须为 1～2000 字符")
    if url.startswith("-") or _has_control(url) or any(ch.isspace() for ch in url) or "\\" in url:
        raise ValidationError("repo 格式无效")
    parsed = urlsplit(url)
    scheme = parsed.scheme.lower()
    allowed_schemes = ("https", "file") if allow_file_repo else ("https",)
    if scheme not in allowed_schemes:
        raise ValidationError("repo 必须使用 https:// 地址")
    if parsed.username is not None or parsed.password is not None:
        raise ValidationError("repo 不能包含账号或令牌")
    if parsed.query or parsed.fragment:
        raise ValidationError("repo 不能包含查询参数或片段")
    if scheme == "file":
        if not parsed.path or parsed.path == "/" or parsed.hostname not in (None, "", "localhost"):
            raise ValidationError("file 仓库路径无效")
    else:
        if not parsed.hostname or not parsed.path.strip("/"):
            raise ValidationError("repo 必须包含主机名和仓库路径")
    return url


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


def validate_ref(ref: object) -> str:
    if ref in (None, ""):
        return ""
    if not isinstance(ref, str):
        raise ValidationError("ref 必须是字符串")
    ref = ref.strip()
    if not ref:
        return ""
    if (len(ref) > 200 or ref.startswith("-") or "\\" in ref
            or any(ch.isspace() for ch in ref) or _has_control(ref)):
        raise ValidationError("ref 格式无效")
    if (".." in ref or "//" in ref or ref.startswith("/") or ref.endswith("/")
            or ref.endswith(".") or ref.endswith(".lock") or "@{" in ref):
        raise ValidationError("ref 格式无效")
    if not re.fullmatch(r"[A-Za-z0-9._/@+-]+", ref):
        raise ValidationError("ref 包含不支持的字符")
    return ref


def validate_commit(commit: object) -> str:
    if not isinstance(commit, str):
        raise ValidationError("commit 必须是字符串")
    cleaned = commit.strip().lower()
    if not HEX_REF_RE.fullmatch(cleaned):
        raise ValidationError("commit 须为完整的 40 位（或 64 位）十六进制提交编号")
    return cleaned


def validate_subdir(subdir: object) -> str:
    if subdir in (None, ""):
        return ""
    if not isinstance(subdir, str):
        raise ValidationError("subdir 必须是字符串")
    subdir = subdir.strip()
    if not subdir:
        return ""
    if len(subdir) > 300 or "\\" in subdir or _has_control(subdir) or subdir.startswith("/"):
        raise ValidationError("subdir 格式无效")
    parts = subdir.split("/")
    if any(not part or part in (".", "..") or part in IGNORED_NAMES for part in parts):
        raise ValidationError("subdir 包含非法路径段")
    return "/".join(parts)


def normalize_repo_key(url: str) -> str:
    parsed = urlsplit(url.strip())
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower()
    port = f":{parsed.port}" if parsed.port else ""
    path = parsed.path.rstrip("/")
    if path.lower().endswith(".git"):
        path = path[:-4]
    if scheme == "https" and host == "github.com":
        path = path.lower()
    return f"{scheme}://{host}{port}{path}"


def github_owner_from_repo(repo_url: str) -> str:
    parsed = urlsplit(repo_url.strip())
    if parsed.scheme.lower() != "https" or (parsed.hostname or "").lower() != "github.com":
        return ""
    parts = [part for part in parsed.path.strip("/").split("/") if part]
    if len(parts) < 2:
        return ""
    owner = parts[0].strip()
    return owner if GITHUB_USER_RE.fullmatch(owner) else ""


def default_homepage_from_repo(repo_url: str) -> str:
    if not repo_url.startswith("https://"):
        return ""
    return repo_url[:-4] if repo_url.endswith(".git") else repo_url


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


def validate_submission_data(
    data: object,
    *,
    expected_id: str = "",
    allow_file_repo: bool = False,
) -> dict:
    if not isinstance(data, dict):
        raise ValidationError("提交文件必须是 JSON 对象")
    if "ref" in data:
        raise ValidationError("注册插件必须提供精确的 commit 编号，不支持使用 ref 分支或标签")
    unknown = sorted(set(data) - ALLOWED_SUBMISSION_KEYS)
    if unknown:
        meta_fields = [key for key in unknown if key in AUTO_METADATA_KEYS]
        if meta_fields:
            raise ValidationError(
                f"包含不允许手动填写的元信息字段（由市场自动获取）：{', '.join(meta_fields)}"
            )
        raise ValidationError(f"包含不允许的字段：{', '.join(unknown)}")
    missing = sorted(REQUIRED_SUBMISSION_KEYS - set(data))
    if missing:
        raise ValidationError(f"缺少必填字段：{', '.join(missing)}")

    plugin_id = expected_id.strip() if isinstance(expected_id, str) else ""
    if not plugin_id or not ID_RE.fullmatch(plugin_id):
        raise ValidationError("插件文件名（ID）须匹配 ^[a-z][a-z0-9_]{0,40}$")
    if plugin_id in RESERVED_IDS:
        raise ValidationError(f"id '{plugin_id}' 与 SakuBot 系统/内置/保留插件冲突")

    repo = validate_repo_url(data["repo"], allow_file_repo=allow_file_repo)
    commit = validate_commit(data["commit"])
    subdir = validate_subdir(data.get("subdir", ""))

    return {
        "id": plugin_id,
        "repo": repo,
        "commit": commit,
        "subdir": subdir,
    }


def load_all_submissions(root: Path, *, allow_file_repo: bool = False) -> list[dict]:
    plugins_dir = root / "plugins"
    if not plugins_dir.is_dir():
        raise ValidationError(f"缺少 plugins 目录：{plugins_dir}")
    entries: list[dict] = []
    seen_ids: set[str] = set()
    seen_targets: dict[tuple[str, str], str] = {}
    for file in sorted(plugins_dir.glob("*.json")):
        if file.is_symlink() or not file.is_file():
            raise ValidationError(f"插件条目不能是符号链接：{file.name}")
        try:
            raw = json.loads(file.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError, UnicodeError) as exc:
            raise ValidationError(f"{file.name}: JSON 解析失败（{exc}）") from None
        try:
            entry = validate_submission_data(
                raw, expected_id=file.stem, allow_file_repo=allow_file_repo
            )
        except ValidationError as exc:
            raise ValidationError(f"{file.name}: {exc}") from None
        if entry["id"] in seen_ids:
            raise ValidationError(f"重复插件 ID：{entry['id']}")
        seen_ids.add(entry["id"])
        target_key = (normalize_repo_key(entry["repo"]), entry["subdir"])
        if target_key in seen_targets:
            raise ValidationError(
                f"{file.name}: 仓库与子目录与已有插件 '{seen_targets[target_key]}' 重复"
            )
        seen_targets[target_key] = entry["id"]
        entries.append(entry)
    return entries


def _run_git(args: list[str], *, timeout: int = 90) -> str:
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    env.setdefault("LC_ALL", "C")
    try:
        completed = subprocess.run(
            ["git", *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
        )
    except OSError:
        raise ValidationError("当前环境未安装 git") from None
    except subprocess.TimeoutExpired:
        raise ValidationError(f"Git 操作超时（>{timeout}s）") from None
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip().splitlines()
        message = detail[-1][:300] if detail else f"exit {completed.returncode}"
        raise ValidationError(f"Git 操作失败：{message}")
    return completed.stdout


def _fetch_pinned_commit(repo_dir: Path, repo_url: str, commit: str) -> None:
    _run_git(["init", "-q", str(repo_dir)])
    try:
        _run_git([
            "-C", str(repo_dir), "fetch", "--quiet", "--depth", "1", "--no-tags",
            "--", repo_url, commit,
        ])
    except ValidationError:
        # Fallback for Git servers that disallow fetching raw commit SHAs directly.
        _run_git(["-C", str(repo_dir), "fetch", "--quiet", "--no-tags", "--", repo_url])
    try:
        _run_git(["-C", str(repo_dir), "checkout", "--quiet", "--detach", commit])
    except ValidationError:
        raise ValidationError(f"仓库中未找到指定提交：{commit}") from None


def _find_package(repo: Path, subdir: str) -> Path:
    if subdir:
        package = repo
        for part in subdir.split("/"):
            package = package / part
            if package.is_symlink():
                raise ValidationError("插件子目录不能包含符号链接")
        if not package.is_dir():
            raise ValidationError(f"插件子目录不存在：{subdir}")
        return package
    if (repo / "plugin.json").exists() or (repo / "__init__.py").exists():
        return repo
    candidates = []
    for current, dirs, files in os.walk(repo, topdown=True, followlinks=False):
        dirs[:] = sorted(
            name for name in dirs
            if name not in IGNORED_NAMES and not (Path(current) / name).is_symlink()
        )
        if "plugin.json" in files and (Path(current) / "__init__.py").is_file():
            candidates.append(Path(current))
    if not candidates:
        raise ValidationError("仓库中未找到包含 plugin.json 与 __init__.py 的插件包")
    unique = list(dict.fromkeys(candidates))
    if len(unique) > 1:
        raise ValidationError("仓库包含多个插件包，必须在提交元数据中指定 subdir")
    return unique[0]


def _scan_package_tree(package: Path) -> list[Path]:
    files: list[Path] = []
    total = 0
    for current, dirs, names in os.walk(package, topdown=True, followlinks=False):
        current_path = Path(current)
        kept = []
        for name in sorted(dirs):
            if name in IGNORED_NAMES:
                continue
            path = current_path / name
            if path.is_symlink():
                raise ValidationError(f"插件包不能包含符号链接：{path.relative_to(package)}")
            kept.append(name)
        dirs[:] = kept
        for name in sorted(names):
            if name in IGNORED_NAMES:
                continue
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


def inspect_remote_plugin(entry: dict, *, allow_file_repo: bool = False) -> dict:
    """Fetch exact pinned commit of target plugin repository, validate, and auto-extract metadata."""
    repo_url = validate_repo_url(entry["repo"], allow_file_repo=allow_file_repo)
    pinned_commit = validate_commit(entry["commit"])
    with tempfile.TemporaryDirectory(prefix="sakubot-mkt-") as tmp:
        repo_dir = Path(tmp) / "repo"
        repo_dir.mkdir()
        _fetch_pinned_commit(repo_dir, repo_url, pinned_commit)
        head_info = _run_git(["-C", str(repo_dir), "show", "-s", "--format=%H%n%cI%n%an", "HEAD"]).splitlines()
        commit = head_info[0].strip().lower() if head_info else ""
        updated_at = head_info[1].strip() if len(head_info) > 1 else ""
        git_author = head_info[2].strip() if len(head_info) > 2 else ""
        if commit != pinned_commit:
            raise ValidationError("检出的提交与声明的 commit 编号不一致")

        package = _find_package(repo_dir, entry.get("subdir", ""))
        resolved_subdir = "" if package == repo_dir else package.relative_to(repo_dir).as_posix()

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
        if version:
            if not isinstance(version, str) or not SEMVER_RE.fullmatch(version):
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
        page_mode = "none"
        if web_dir.exists() or web_dir.is_symlink():
            if web_dir.is_symlink() or not web_dir.is_dir():
                raise ValidationError("web 目录无效")
            if (web_dir / "index.html").is_file():
                page_mode = "source"
            elif (web_dir / "dist" / "index.html").is_file():
                page_mode = "prebuilt"
            elif any(web_dir.iterdir()):
                raise ValidationError("web 目录缺少 index.html 或 dist/index.html")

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
        homepage = _safe_http_url(manifest.get("homepage")) or default_homepage_from_repo(repo_url)
        author = _extract_author(manifest, repo_url, git_author)

        return {
            "resolved_subdir": resolved_subdir,
            "commit": commit,
            "latest_commit": commit,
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
            "page_mode": page_mode,
            "dependencies": dependencies,
            "updated_at": updated_at,
        }


def validate_registry_files(root: Path) -> tuple[dict, list[str]]:
    registry_file = root / "registry.json"
    if not registry_file.is_file():
        raise ValidationError("缺少 registry.json")
    try:
        registry = json.loads(registry_file.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise ValidationError(f"registry.json 解析失败：{exc}") from None
    if not isinstance(registry, dict):
        raise ValidationError("registry.json 必须是对象")
    repo = registry.get("repository", "")
    if not isinstance(repo, str) or not REPO_SLUG_RE.fullmatch(repo.strip()):
        raise ValidationError("registry.json 的 repository 须为 owner/repo")
    branch = validate_ref(registry.get("branch", "main")) or "main"
    name = str(registry.get("name") or repo).strip()
    homepage = validate_http_url(
        registry.get("homepage") or f"https://github.com/{repo.strip()}", "registry.homepage", required=True
    )

    verified_file = root / "verified.json"
    verified: list[str] = []
    if verified_file.exists():
        try:
            raw_verified = json.loads(verified_file.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:
            raise ValidationError(f"verified.json 解析失败：{exc}") from None
        if not isinstance(raw_verified, list) or any(
            not isinstance(item, str) or not ID_RE.fullmatch(item) for item in raw_verified
        ):
            raise ValidationError("verified.json 必须是合法插件 ID 字符串数组")
        verified = sorted(set(raw_verified))
    return {"name": name, "repository": repo.strip(), "branch": branch, "homepage": homepage}, verified


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate SakuBot marketplace submissions.")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent)
    parser.add_argument("--files", nargs="*", default=[], help="Specific plugin JSON files to inspect remotely.")
    parser.add_argument("--all", action="store_true", help="Validate all plugins/*.json entries.")
    parser.add_argument("--skip-remote", action="store_true", help="Skip cloning remote Git repositories.")
    parser.add_argument("--allow-file-repo", action="store_true", help="Allow file:// repos for local testing.")
    parser.add_argument("--summary-file", type=Path, default=None, help="Optional Markdown summary output path.")
    args = parser.parse_args(argv)

    root = args.root.resolve()
    errors: list[str] = []
    checked_rows: list[tuple[str, str, str]] = []

    try:
        validate_registry_files(root)
        all_entries = load_all_submissions(root, allow_file_repo=args.allow_file_repo)
    except ValidationError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    by_id = {item["id"]: item for item in all_entries}
    if args.all or not args.files:
        targets = all_entries
    else:
        targets = []
        for raw_file in args.files:
            path = Path(raw_file)
            if path.suffix != ".json":
                continue
            if path.stem in by_id:
                targets.append(by_id[path.stem])

    for entry in targets:
        if args.skip_remote:
            checked_rows.append((entry["id"], "PASS (static)", f"{entry['repo']}@{entry['commit'][:12]}"))
            continue
        try:
            info = inspect_remote_plugin(entry, allow_file_repo=args.allow_file_repo)
            detail = (
                f"{info['name']}@{info['commit'][:12]} "
                f"({info['version'] or 'unversioned'}, icon={info['icon']}, page={info['page_mode']})"
            )
            checked_rows.append((entry["id"], "PASS", detail))
        except ValidationError as exc:
            errors.append(f"{entry['id']}: {exc}")
            checked_rows.append((entry["id"], "FAIL", str(exc)))

    summary_lines = [
        "### SakuBot 插件市场提交校验结果",
        "",
        "| 插件 ID | 状态 | 详情 |",
        "| --- | --- | --- |",
        *[f"| `{pid}` | {status} | {detail} |" for pid, status, detail in checked_rows],
    ]
    summary_text = "\n".join(summary_lines) + "\n"
    print(summary_text)

    summary_path = args.summary_file
    if summary_path is None and os.environ.get("GITHUB_STEP_SUMMARY"):
        summary_path = Path(os.environ["GITHUB_STEP_SUMMARY"])
    if summary_path is not None:
        with summary_path.open("a", encoding="utf-8") as fh:
            fh.write(summary_text)

    if errors:
        for err in errors:
            print(f"ERROR: {err}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
