"""Prepare third-party plugin packages cloned from Git before publication."""
import ast
import asyncio
import hashlib
import json
import os
import re
import shutil
import signal
import time
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from .components import RETIRED, PUBLISHER_ID
from .plugin_icons import resolve_icon_file
from .plugin_packages import IGNORED, MAX_EXPANDED, MAX_FILES, check_requirements, identifier, tree_version

SDK = Path('/app/plugin-sdk')
SOURCES_KEY = 'control:plugin-git-sources'
GIT_TIMEOUT = 120
LS_REMOTE_TIMEOUT = 30
BUILD_TIMEOUT = 180

SCHEMES = {'https', 'http', 'ssh', 'git', 'file'}
SEMVER = re.compile(r'^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$')
HEX_REF = re.compile(r'^(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})$')


def git_identity(name, url):
    """Only a canonical GitHub repository URL supplies a marketplace publisher."""
    match = re.fullmatch(r'(?:(?:https|ssh)://(?:git@)?github[.]com/|git@github[.]com:)'
                         r'([^/]+)/[a-zA-Z0-9_.-]+/?', url, re.IGNORECASE)
    if match and re.fullmatch(PUBLISHER_ID, match[1].lower()):
        return name + '@' + match[1].lower()
    return name


def _has_control(value):
    return any(ord(char) < 32 or ord(char) == 127 for char in value)


def validate_url(url):
    if not isinstance(url, str):
        raise ValueError('仓库地址无效')
    url = url.strip()
    if not url or len(url) > 2000:
        raise ValueError('仓库地址须为 1～2000 字')
    if url.startswith('-') or _has_control(url) or any(char.isspace() for char in url) or '\\' in url:
        raise ValueError('仓库地址无效')
    if '://' in url:
        try:
            parsed = urlsplit(url)
        except ValueError:
            raise ValueError('仓库地址无效') from None
        scheme = parsed.scheme.lower()
        if scheme not in SCHEMES:
            raise ValueError('仅支持 HTTP(S)、SSH、git 或 file Git 仓库地址')
        if parsed.password is not None or (scheme != 'ssh' and parsed.username is not None):
            raise ValueError('仓库地址不能包含账号或令牌，请使用容器 Git 凭据')
        if parsed.query or parsed.fragment:
            raise ValueError('仓库地址不能包含查询参数或片段')
        if scheme == 'file':
            if not parsed.path or parsed.path == '/' or parsed.hostname not in (None, '', 'localhost'):
                raise ValueError('仓库地址无效')
        elif not parsed.hostname:
            raise ValueError('仓库地址无效')
        return url
    match = re.fullmatch(r'(?:([A-Za-z0-9._-]+)@)?([A-Za-z0-9.-]+):(.+)', url)
    if ('::' in url or '?' in url or '#' in url or not match
            or match.group(2).lower() in SCHEMES or not match.group(3).strip('/')):
        raise ValueError('仓库地址无效')
    return url


def public_url(url):
    if not isinstance(url, str) or not url:
        return ''
    if '://' in url:
        try:
            parsed = urlsplit(url)
        except ValueError:
            return ''
        host = parsed.hostname or ''
        if ':' in host and not host.startswith('['):
            host = '[' + host + ']'
        try:
            port = parsed.port
        except ValueError:
            port = None
        netloc = host + (':' + str(port) if port else '')
        return urlunsplit((parsed.scheme, netloc, parsed.path, '', ''))
    match = re.fullmatch(r'(?:([A-Za-z0-9._-]+)@)?([A-Za-z0-9.-]+):(.+)', url)
    if match:
        return match.group(2) + ':' + match.group(3)
    return url


def sanitize_output(value):
    text = value or ''
    text = re.sub(r'([A-Za-z][A-Za-z0-9+.-]*://)[^/\s@]+@', r'\1', text)
    return re.sub(r'(?<![\w.-])[A-Za-z0-9._-]+@([A-Za-z0-9.-]+:)', r'\1', text)


def validate_ref(ref):
    if ref is None:
        return ''
    if not isinstance(ref, str):
        raise ValueError('分支或标签无效')
    if not ref:
        return ''
    if len(ref) > 200 or ref.startswith('-') or '\\' in ref or any(char.isspace() for char in ref) or _has_control(ref):
        raise ValueError('分支或标签无效')
    if '..' in ref or '//' in ref or ref.startswith('/') or ref.endswith('/') or ref.endswith('.') or ref.endswith('.lock') or '@{' in ref:
        raise ValueError('分支或标签无效')
    if not re.fullmatch(r'[A-Za-z0-9._/@+-]+', ref):
        raise ValueError('分支或标签无效')
    return ref


def validate_subdir(subdir):
    if subdir is None:
        return ''
    if not isinstance(subdir, str):
        raise ValueError('插件子目录无效')
    subdir = subdir.strip()
    if not subdir:
        return ''
    if len(subdir) > 300 or '\\' in subdir or _has_control(subdir) or subdir.startswith('/'):
        raise ValueError('插件子目录无效')
    parts = subdir.split('/')
    if any(not part or part in ('.', '..') or part in IGNORED for part in parts):
        raise ValueError('插件子目录无效')
    return '/'.join(parts)


def sdk_directory():
    if (SDK / 'build-page.mjs').is_file():
        return SDK
    local = Path(__file__).resolve().parent.parent / 'frontend'
    if (local / 'build-page.mjs').is_file():
        return local
    return SDK


def sdk_version():
    root = sdk_directory()
    script = root / 'build-page.mjs'
    if not script.is_file():
        return ''
    digest = hashlib.sha256()
    version = ''
    for name in ('package.json', 'package-lock.json'):
        file = root / name
        if file.is_file():
            raw = file.read_bytes()
            digest.update(name.encode())
            digest.update(raw)
            if name == 'package.json':
                try:
                    version = str(json.loads(raw).get('version') or '')
                except (ValueError, AttributeError):
                    version = ''
    files = [script]
    sdk_src = root / 'src'
    if sdk_src.is_dir():
        files.extend(file for file in sorted(sdk_src.rglob('*'))
                     if file.is_file() and not file.is_symlink()
                     and not any(part in ('node_modules', '__pycache__') for part in file.relative_to(root).parts))
    for file in sorted(files):
        digest.update(str(file.relative_to(root)).encode())
        digest.update(file.read_bytes())
    return (version + '+' if version else '') + digest.hexdigest()[:12]


async def run_git(args, *, timeout=GIT_TIMEOUT, allowed_codes=()):
    env = os.environ.copy()
    env['GIT_TERMINAL_PROMPT'] = '0'
    env.setdefault('LC_ALL', 'C')
    try:
        process = await asyncio.create_subprocess_exec(
            'git', *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            env=env, start_new_session=os.name != 'nt')
    except OSError:
        raise RuntimeError('当前环境未安装 Git') from None
    try:
        try:
            async with asyncio.timeout(timeout):
                stdout, stderr = await process.communicate()
        except TimeoutError:
            raise RuntimeError(f'Git 操作超过 {timeout} 秒') from None
    finally:
        if process.returncode is None:
            if os.name == 'nt':
                process.kill()
            else:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            await process.wait()
    output = sanitize_output(stdout.decode('utf-8', 'replace'))
    error = sanitize_output(stderr.decode('utf-8', 'replace'))
    if process.returncode and process.returncode not in allowed_codes:
        detail = error.strip().splitlines()[-1] if error.strip() else f'退出码 {process.returncode}'
        raise RuntimeError('Git 操作失败：' + detail[:500])
    return output


async def ls_remote(url, patterns=(), flags=()):
    output = await run_git(['ls-remote', *flags, '--', url, *patterns], timeout=LS_REMOTE_TIMEOUT)
    rows = []
    for line in output.splitlines():
        if not line.strip():
            continue
        left, _, right = line.partition('\t')
        if right:
            rows.append((left.strip(), right.strip()))
    return rows


async def resolve_remote_ref(url, ref=''):
    url = validate_url(url)
    ref = validate_ref(ref)
    hint = ''
    if ref.startswith('refs/heads/'):
        hint, ref = 'branch', ref[len('refs/heads/'):]
    elif ref.startswith('refs/tags/'):
        hint, ref = 'tag', ref[len('refs/tags/'):]
    if not ref:
        rows = await ls_remote(url, ('HEAD',), ('--symref',))
        branch = commit = ''
        for left, right in rows:
            if right != 'HEAD':
                continue
            if left.startswith('ref: '):
                target = left[5:].strip()
                if target.startswith('refs/heads/'):
                    branch = target[len('refs/heads/'):]
            elif HEX_REF.fullmatch(left):
                commit = left.lower()
        if not branch or not commit:
            raise ValueError('无法识别仓库默认分支，请指定分支或标签')
        return {'ref': branch, 'ref_kind': 'branch', 'commit': commit}
    if hint == 'branch':
        rows = await ls_remote(url, (f'refs/heads/{ref}',))
        target = f'refs/heads/{ref}'
        match = next((left.lower() for left, right in rows if right == target), '')
        if not match:
            raise ValueError('远程分支不存在：' + ref)
        return {'ref': ref, 'ref_kind': 'branch', 'commit': match}
    if hint == 'tag':
        rows = await ls_remote(url, (f'refs/tags/{ref}', f'refs/tags/{ref}^{{}}'))
        target = f'refs/tags/{ref}'
        peeled = next((left.lower() for left, right in rows if right == target + '^{}'), '')
        plain = next((left.lower() for left, right in rows if right == target), '')
        commit = peeled or plain
        if not commit:
            raise ValueError('远程标签不存在：' + ref)
        return {'ref': ref, 'ref_kind': 'tag', 'commit': commit}
    if HEX_REF.fullmatch(ref):
        return {'ref': ref.lower(), 'ref_kind': 'commit', 'commit': ref.lower()}
    rows = await ls_remote(url, (f'refs/heads/{ref}', f'refs/tags/{ref}', f'refs/tags/{ref}^{{}}'))
    head = next((left.lower() for left, right in rows if right == f'refs/heads/{ref}'), '')
    if head:
        return {'ref': ref, 'ref_kind': 'branch', 'commit': head}
    target = f'refs/tags/{ref}'
    tag = next((left.lower() for left, right in rows if right == target + '^{}'), '')
    plain = next((left.lower() for left, right in rows if right == target), '')
    if tag or plain:
        return {'ref': ref, 'ref_kind': 'tag', 'commit': tag or plain}
    raise ValueError('远程分支或标签不存在：' + ref)


async def remote_commit(record):
    kind = record.get('ref_kind') or 'branch'
    if kind not in ('branch', 'tag', 'commit'):
        raise ValueError('Git 来源类型无效')
    ref = record.get('ref', '')
    if kind == 'commit':
        commit = str(record.get('commit') or ref).lower()
        if not HEX_REF.fullmatch(commit):
            raise ValueError('Git 提交记录无效')
        return commit
    ref = validate_ref(ref)
    if not ref:
        raise ValueError('Git 来源引用无效')
    url = validate_url(record.get('url'))
    if kind == 'tag':
        rows = await ls_remote(url, (f'refs/tags/{ref}', f'refs/tags/{ref}^{{}}'))
        target = f'refs/tags/{ref}'
        peeled = next((left.lower() for left, right in rows if right == target + '^{}'), '')
        plain = next((left.lower() for left, right in rows if right == target), '')
        if not (peeled or plain):
            raise ValueError('远程标签不存在：' + ref)
        return peeled or plain
    rows = await ls_remote(url, (f'refs/heads/{ref}',))
    target = f'refs/heads/{ref}'
    commit = next((left.lower() for left, right in rows if right == target), '')
    if not commit:
        raise ValueError('远程分支不存在：' + ref)
    return commit


async def clone_ref(url, ref_info, destination, log=None):
    url = validate_url(url)
    kind = ref_info.get('ref_kind') or 'branch'
    if kind not in ('branch', 'tag', 'commit'):
        raise ValueError('Git 来源类型无效')
    ref = validate_ref(ref_info.get('ref', ''))
    if kind == 'commit':
        commit = str(ref_info.get('commit') or ref).lower()
        if not HEX_REF.fullmatch(commit):
            raise ValueError('Git 提交记录无效')
        ref = commit
    elif not ref:
        raise ValueError('Git 来源引用无效')
    destination.mkdir(parents=True, exist_ok=False)
    await run_git(['init', '-q', str(destination)])
    if log:
        log('拉取插件仓库 ' + public_url(url) + '\n')
    if kind == 'commit':
        try:
            await run_git(['-C', str(destination), 'fetch', '--quiet', '--depth', '1', '--no-tags', '--', url, ref])
            await run_git(['-C', str(destination), 'checkout', '--quiet', '--detach', ref])
        except RuntimeError:
            await run_git(['-C', str(destination), 'fetch', '--quiet', '--no-tags', '--', url])
            await run_git(['-C', str(destination), 'checkout', '--quiet', '--detach', ref])
    else:
        fetch_ref = f'refs/{"heads" if kind == "branch" else "tags"}/{ref}'
        await run_git(['-C', str(destination), 'fetch', '--quiet', '--depth', '1', '--no-tags', '--', url, fetch_ref])
        await run_git(['-C', str(destination), 'checkout', '--quiet', '--detach', 'FETCH_HEAD'])
    commit = (await run_git(['-C', str(destination), 'rev-parse', 'HEAD'])).strip().lower()
    if not HEX_REF.fullmatch(commit):
        raise RuntimeError('无法解析插件提交版本')
    if kind == 'commit' and commit != ref:
        raise RuntimeError('拉取的提交与目标提交编号不一致')
    return commit


def scan_tree(root):
    files = []
    total = 0
    for current, dirs, names in os.walk(root, topdown=True, followlinks=False):
        current_path = Path(current)
        kept = []
        for name in sorted(dirs):
            if name in IGNORED:
                continue
            path = current_path / name
            if path.is_symlink():
                raise ValueError('插件包不能包含符号链接')
            kept.append(name)
        dirs[:] = kept
        for name in sorted(names):
            if name in IGNORED:
                continue
            path = current_path / name
            if path.is_symlink():
                raise ValueError('插件包不能包含符号链接')
            if not path.is_file():
                continue
            total += path.stat().st_size
            if total > MAX_EXPANDED:
                raise ValueError('插件包解压体积不能超过 150 MiB')
            files.append(path.relative_to(root))
            if len(files) > MAX_FILES:
                raise ValueError('插件包文件数不能超过 5000')
    return files


def find_package(repo, subdir=''):
    subdir = validate_subdir(subdir)
    if subdir:
        package = repo
        for part in subdir.split('/'):
            package = package / part
            if package.is_symlink():
                raise ValueError('插件子目录不能包含符号链接')
        if not package.is_dir():
            raise ValueError('插件子目录不存在或无效')
        return package
    if (repo / 'plugin.json').exists() or (repo / '__init__.py').exists():
        return repo
    candidates = []
    for current, dirs, files in os.walk(repo, topdown=True, followlinks=False):
        dirs[:] = sorted(name for name in dirs if name not in IGNORED and not (Path(current) / name).is_symlink())
        if 'plugin.json' not in files:
            continue
        package = Path(current)
        if (package / '__init__.py').is_file():
            candidates.append(package)
    if not candidates:
        raise ValueError('仓库中未找到包含 plugin.json 与 __init__.py 的插件包')
    unique = list(dict.fromkeys(candidates))
    if len(unique) > 1:
        raise ValueError('仓库包含多个插件包，请指定子目录')
    return unique[0]


def validate_package(package, *, expected_name=''):
    if package.is_symlink() or not package.is_dir():
        raise ValueError('插件包目录无效')
    manifest = package / 'plugin.json'
    if manifest.is_symlink() or not manifest.is_file():
        raise ValueError('插件包缺少 plugin.json')
    try:
        metadata = json.loads(manifest.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError, UnicodeError):
        raise ValueError('plugin.json 不是有效 JSON') from None
    if not isinstance(metadata, dict):
        raise ValueError('plugin.json 必须是对象')
    try:
        name = identifier(metadata.get('name'))
        if '@' in name:
            raise ValueError('插件清单只允许短 ID')
    except ValueError:
        raise
    if name in RETIRED:
        raise ValueError('插件功能已移除')
    if expected_name and name != expected_name.partition('@')[0]:
        raise ValueError('插件清单的 name 与当前插件不一致，不能更改来源或插件 ID')
    version = metadata.get('version')
    if version not in (None, ''):
        if not isinstance(version, str) or not SEMVER.fullmatch(version):
            raise ValueError('插件 version 须为 SemVer，例如 1.0.0')
    requires = metadata.get('requires')
    if requires is not None:
        if not isinstance(requires, dict):
            raise ValueError('plugin.json 的 requires 必须是对象')
        required_version = requires.get('sakubot')
        if required_version is not None:
            if not isinstance(required_version, str) or not required_version.strip():
                raise ValueError('requires.sakubot 版本范围无效')
            from packaging.specifiers import InvalidSpecifier, SpecifierSet
            try:
                specifier = SpecifierSet(required_version)
            except InvalidSpecifier:
                raise ValueError('requires.sakubot 版本范围无效') from None
            from . import __version__
            if not specifier.contains(__version__, prereleases=True):
                raise ValueError(f'插件要求 SakuBot {required_version}，当前版本为 {__version__}')
    entry = package / '__init__.py'
    if entry.is_symlink() or not entry.is_file():
        raise ValueError('插件包缺少 __init__.py')
    files = scan_tree(package)
    for relative in files:
        if relative.parts[:2] == ('web', 'dist'):
            continue
        file = package / relative
        if file.suffix == '.py':
            try:
                ast.parse(file.read_text(encoding='utf-8-sig'), filename=str(relative))
            except (SyntaxError, UnicodeError) as exc:
                line = f':{exc.lineno}' if isinstance(exc, SyntaxError) else ''
                message = exc.msg if isinstance(exc, SyntaxError) else '编码无效'
                raise ValueError(f'Python 语法错误 {relative}{line}：{message}') from None
        elif file.suffix == '.json':
            try:
                json.loads(file.read_text(encoding='utf-8-sig'))
            except (ValueError, UnicodeError) as exc:
                line = f':{exc.lineno}:{exc.colno}' if isinstance(exc, json.JSONDecodeError) else ''
                raise ValueError(f'JSON 格式错误 {relative}{line}') from None
    dependencies = check_requirements(package)
    resolve_icon_file(package, metadata, strict=True)
    web = package / 'web'
    page_mode = 'none'
    if web.exists() or web.is_symlink():
        if web.is_symlink() or not web.is_dir():
            raise ValueError('插件页面目录无效')
        if (web / 'index.html').is_file():
            page_mode = 'source'
        elif (web / 'dist' / 'index.html').is_file():
            page_mode = 'prebuilt'
        elif any(web.iterdir()):
            raise ValueError('插件页面缺少 web/index.html 或 web/dist/index.html')
    return {'name': name, 'metadata': metadata, 'page_mode': page_mode, 'dependencies': dependencies}


def hash_web(web, mode):
    if mode not in ('source', 'prebuilt') or not web.is_dir():
        return ''
    digest = hashlib.sha256()
    for file in sorted(web.rglob('*')):
        relative = file.relative_to(web)
        if any(part in ('node_modules', '__pycache__') for part in relative.parts):
            continue
        if mode == 'source' and 'dist' in relative.parts:
            continue
        if file.is_file() and not file.is_symlink():
            digest.update(str(relative).encode())
            digest.update(file.read_bytes())
    return digest.hexdigest()


async def build_page(web, log=None):
    script = sdk_directory() / 'build-page.mjs'
    if not script.is_file():
        raise ValueError('当前安装未包含前端开发 SDK，请更新运行镜像')
    if log:
        log('构建插件页面...\n')
    try:
        process = await asyncio.create_subprocess_exec(
            'node', str(script), str(web), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
            start_new_session=os.name != 'nt')
    except OSError:
        raise RuntimeError('当前环境未安装 Node.js，无法构建插件页面') from None
    try:
        try:
            async with asyncio.timeout(BUILD_TIMEOUT):
                while chunk := await process.stdout.read(4096):
                    if log:
                        log(chunk.decode(errors='replace'))
                if await process.wait():
                    raise RuntimeError('页面构建失败，请查看操作日志')
        except TimeoutError:
            raise RuntimeError('页面构建超过 180 秒，请检查构建日志') from None
    finally:
        if process.returncode is None:
            if os.name == 'nt':
                process.kill()
            else:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            await process.wait()
    if not (web / 'dist' / 'index.html').is_file():
        raise RuntimeError('页面构建未生成 web/dist/index.html')
    return sdk_version()


async def prepare_program(repo, subdir, destination, *, expected_name='', log=None):
    package = find_package(repo, subdir)
    checked = validate_package(package, expected_name=expected_name)
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists() or destination.is_symlink():
        raise RuntimeError('插件暂存目录冲突')
    shutil.copytree(package, destination, ignore=shutil.ignore_patterns(*sorted(IGNORED)), symlinks=False)
    page_mode = checked['page_mode']
    if page_mode == 'source':
        await build_page(destination / 'web', log=log)
    scan_tree(destination)
    if page_mode in ('source', 'prebuilt') and not (destination / 'web' / 'dist' / 'index.html').is_file():
        raise ValueError('插件页面缺少 web/dist/index.html')
    page = {
        'mode': page_mode,
        'sdk_version': sdk_version() if page_mode == 'source' else '',
        'source_hash': hash_web(destination / 'web', page_mode),
        'built_at': time.time() if page_mode == 'source' else 0,
    }
    return {
        'name': checked['name'], 'metadata': checked['metadata'], 'page': page,
        'dependencies': checked['dependencies'], 'program_hash': tree_version(destination),
        'subdir': '' if package == repo else package.relative_to(repo).as_posix(),
    }


def load_sources(store):
    value = store.kv_get(SOURCES_KEY, {})
    return value if isinstance(value, dict) else {}


def save_sources(store, sources):
    store.kv_set(SOURCES_KEY, sources)


def public_marketplace(record):
    raw = record.get('marketplace') if isinstance(record, dict) else None
    if not isinstance(raw, dict):
        return None
    source_id = str(raw.get('source_id') or '').strip()
    plugin_id = str(raw.get('plugin_id') or '').strip()
    if not source_id or not plugin_id:
        return None
    return {
        'source_id': source_id,
        'source_name': str(raw.get('source_name') or source_id).strip(),
        'plugin_id': plugin_id,
        'package_id': str(raw.get('package_id') or ''),
        'version': str(raw.get('version') or ''),
        'revision': raw.get('revision', 0),
        'web': raw.get('web', {}),
        'use_mirror': bool(raw.get('use_mirror')),
    }


def public_source(record):
    if not isinstance(record, dict):
        return None
    page = record.get('page') if isinstance(record.get('page'), dict) else {}
    return {
        'type': 'git',
        'url': public_url(record.get('url', '')),
        'ref': record.get('ref', ''),
        'ref_kind': record.get('ref_kind', 'branch'),
        'subdir': record.get('subdir', ''),
        'commit': record.get('commit', ''),
        'installed_at': record.get('installed_at', 0),
        'updated_at': record.get('updated_at', 0),
        'page': {'mode': page.get('mode', 'none'), 'sdk_version': page.get('sdk_version', '')},
        'marketplace': public_marketplace(record),
    }


def page_rebuild_required(record, current_sdk=None):
    page = record.get('page') if isinstance(record, dict) else None
    if not isinstance(page, dict) or page.get('mode') != 'source':
        return False
    if (record.get('marketplace') or {}).get('package_id') and record.get('active') != 'dev':
        return False
    current = sdk_version() if current_sdk is None else current_sdk
    return page.get('sdk_version', '') != current
