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

IGNORED_NAMES = frozenset({"__pycache__", ".git", ".venv", "node_modules", ".DS_Store", ".env"})
MAX_EXPANDED_BYTES = 150 * 1024 * 1024
MAX_FILES = 5000

ALLOWED_SUBMISSION_KEYS = frozenset({
    "id", "name", "summary", "author", "repo", "ref", "subdir",
    "homepage", "category", "tags", "icon", "license",
})
REQUIRED_SUBMISSION_KEYS = frozenset({"id", "name", "summary", "author", "repo", "category"})


class ValidationError(ValueError):
    """Raised when a marketplace submission or plugin package fails validation."""


def _has_control(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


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


def validate_submission_data(
    data: object,
    *,
    expected_id: str = "",
    allow_file_repo: bool = False,
) -> dict:
    if not isinstance(data, dict):
        raise ValidationError("提交文件必须是 JSON 对象")
    unknown = sorted(set(data) - ALLOWED_SUBMISSION_KEYS)
    if unknown:
        raise ValidationError(f"包含不允许的字段：{', '.join(unknown)}")
    missing = sorted(REQUIRED_SUBMISSION_KEYS - set(data))
    if missing:
        raise ValidationError(f"缺少必填字段：{', '.join(missing)}")

    plugin_id = data["id"]
    if not isinstance(plugin_id, str) or not ID_RE.fullmatch(plugin_id):
        raise ValidationError("id 须匹配 ^[a-z][a-z0-9_]{0,40}$")
    if plugin_id in RESERVED_IDS:
        raise ValidationError(f"id '{plugin_id}' 与 SakuBot 系统/内置/保留插件冲突")
    if expected_id and plugin_id != expected_id:
        raise ValidationError(f"id '{plugin_id}' 与文件名 '{expected_id}.json' 不一致")

    name = data["name"]
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 60 or _has_control(name):
        raise ValidationError("name 须为 1～60 字符的非空字符串")
    name = name.strip()

    summary = data["summary"]
    if not isinstance(summary, str) or not 1 <= len(summary.strip()) <= 200 or _has_control(summary):
        raise ValidationError("summary 须为 1～200 字符的非空字符串")
    summary = summary.strip()

    author_raw = data["author"]
    if not isinstance(author_raw, dict):
        raise ValidationError("author 必须是对象（包含 name、可选 github 与 url）")
    author_unknown = sorted(set(author_raw) - {"name", "github", "url"})
    if author_unknown:
        raise ValidationError(f"author 包含不支持的字段：{', '.join(author_unknown)}")
    author_name = author_raw.get("name")
    if not isinstance(author_name, str) or not 1 <= len(author_name.strip()) <= 60 or _has_control(author_name):
        raise ValidationError("author.name 须为 1～60 字符")
    author_github = author_raw.get("github", "")
    if author_github not in ("", None):
        if not isinstance(author_github, str) or not GITHUB_USER_RE.fullmatch(author_github.strip()):
            raise ValidationError("author.github 不是有效的 GitHub 用户名")
        author_github = author_github.strip()
    else:
        author_github = ""
    author_url = validate_http_url(author_raw.get("url", ""), "author.url")
    if not author_url and author_github:
        author_url = f"https://github.com/{author_github}"

    repo = validate_repo_url(data["repo"], allow_file_repo=allow_file_repo)
    ref = validate_ref(data.get("ref", ""))
    subdir = validate_subdir(data.get("subdir", ""))
    homepage = validate_http_url(data.get("homepage", ""), "homepage")
    if not homepage and repo.startswith("https://"):
        homepage = repo[:-4] if repo.endswith(".git") else repo

    category = data["category"]
    if not isinstance(category, str) or category not in CATEGORIES:
        raise ValidationError(f"category 须为以下之一：{', '.join(CATEGORIES)}")

    tags_raw = data.get("tags", [])
    if not isinstance(tags_raw, list) or len(tags_raw) > 8:
        raise ValidationError("tags 必须是最多 8 项的字符串数组")
    tags = []
    seen_tags = set()
    for item in tags_raw:
        if not isinstance(item, str) or not 1 <= len(item.strip()) <= 24 or _has_control(item):
            raise ValidationError("每个 tag 须为 1～24 字符")
        clean = item.strip().lower()
        if clean not in seen_tags:
            seen_tags.add(clean)
            tags.append(clean)

    icon = data.get("icon", "plugins")
    if icon in (None, ""):
        icon = "plugins"
    if not isinstance(icon, str) or not ICON_RE.fullmatch(icon.strip()):
        raise ValidationError("icon 格式无效")
    icon = icon.strip()

    license_name = data.get("license", "")
    if license_name in (None, ""):
        license_name = ""
    elif not isinstance(license_name, str) or len(license_name.strip()) > 40 or _has_control(license_name):
        raise ValidationError("license 须为不超过 40 字符的字符串")
    else:
        license_name = license_name.strip()

    return {
        "id": plugin_id,
        "name": name,
        "summary": summary,
        "author": {"name": author_name.strip(), "github": author_github, "url": author_url},
        "repo": repo,
        "ref": ref,
        "subdir": subdir,
        "homepage": homepage,
        "category": category,
        "tags": tags,
        "icon": icon,
        "license": license_name,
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


def _resolve_ref(repo_url: str, ref: str) -> tuple[str, str]:
    """Return (resolved_ref_name, fetch_refspec)."""
    if not ref:
        output = _run_git(["ls-remote", "--symref", "--", repo_url, "HEAD"], timeout=30)
        branch = ""
        for line in output.splitlines():
            left, _, right = line.partition("\t")
            if right.strip() == "HEAD" and left.startswith("ref: refs/heads/"):
                branch = left[len("ref: refs/heads/"):].strip()
                break
        if not branch:
            raise ValidationError("无法解析仓库默认分支，请显式指定 ref")
        return branch, f"refs/heads/{branch}"
    if ref.startswith("refs/heads/"):
        name = ref[len("refs/heads/"):]
        out = _run_git(["ls-remote", "--", repo_url, ref], timeout=30)
        if not any(line.endswith("\t" + ref) for line in out.splitlines()):
            raise ValidationError(f"远程分支不存在：{name}")
        return name, ref
    if ref.startswith("refs/tags/"):
        name = ref[len("refs/tags/"):]
        out = _run_git(["ls-remote", "--", repo_url, ref], timeout=30)
        if not any(line.endswith("\t" + ref) for line in out.splitlines()):
            raise ValidationError(f"远程标签不存在：{name}")
        return name, ref
    if HEX_REF_RE.fullmatch(ref):
        return ref.lower(), ref.lower()
    out = _run_git(
        ["ls-remote", "--", repo_url, f"refs/heads/{ref}", f"refs/tags/{ref}"],
        timeout=30,
    )
    refs = {line.partition("\t")[2].strip() for line in out.splitlines() if "\t" in line}
    if f"refs/heads/{ref}" in refs:
        return ref, f"refs/heads/{ref}"
    if f"refs/tags/{ref}" in refs:
        return ref, f"refs/tags/{ref}"
    raise ValidationError(f"远程分支或标签不存在：{ref}")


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


def inspect_remote_plugin(entry: dict, *, allow_file_repo: bool = False) -> dict:
    """Shallow-clone target plugin repository and validate full SakuBot package rules."""
    repo_url = validate_repo_url(entry["repo"], allow_file_repo=allow_file_repo)
    resolved_ref, fetch_spec = _resolve_ref(repo_url, entry.get("ref", ""))
    with tempfile.TemporaryDirectory(prefix="sakubot-mkt-") as tmp:
        repo_dir = Path(tmp) / "repo"
        repo_dir.mkdir()
        _run_git(["init", "-q", str(repo_dir)])
        _run_git([
            "-C", str(repo_dir), "fetch", "--quiet", "--depth", "1", "--no-tags",
            "--", repo_url, fetch_spec,
        ])
        _run_git(["-C", str(repo_dir), "checkout", "--quiet", "--detach", "FETCH_HEAD"])
        head_info = _run_git(["-C", str(repo_dir), "show", "-s", "--format=%H%n%cI", "HEAD"]).splitlines()
        commit = head_info[0].strip().lower() if head_info else ""
        updated_at = head_info[1].strip() if len(head_info) > 1 else ""
        if not HEX_REF_RE.fullmatch(commit):
            raise ValidationError("无法解析插件提交哈希")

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

        return {
            "resolved_ref": resolved_ref,
            "resolved_subdir": resolved_subdir,
            "version": version,
            "requires_sakubot": requires_sakubot,
            "page_mode": page_mode,
            "dependencies": dependencies,
            "latest_commit": commit,
            "updated_at": updated_at,
            "manifest_label": str(manifest.get("label") or "").strip(),
            "manifest_icon": str(manifest.get("icon") or "").strip(),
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
            checked_rows.append((entry["id"], "PASS (static)", entry["repo"]))
            continue
        try:
            info = inspect_remote_plugin(entry, allow_file_repo=args.allow_file_repo)
            detail = f"{info['resolved_ref']}@{info['latest_commit'][:8]} ({info['version'] or 'unversioned'}, page={info['page_mode']})"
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
