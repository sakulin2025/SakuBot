"""Shared plugin staging, SDK build and installation metadata."""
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

from .components import RETIRED
from .plugin_icons import resolve_icon_file
from .plugin_packages import IGNORED, MAX_EXPANDED, MAX_FILES, check_requirements, identifier, tree_version

SDK = Path('/app/plugin-sdk')
SOURCES_KEY = 'control:plugin-sources'
BUILD_TIMEOUT = 180

SEMVER = re.compile(r'^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$')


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
                raise ValueError('插件包只能包含普通文件')
            total += path.stat().st_size
            if total > MAX_EXPANDED:
                raise ValueError('插件包解压体积不能超过 150 MiB')
            files.append(path.relative_to(root))
            if len(files) > MAX_FILES:
                raise ValueError('插件包文件数不能超过 5000')
    return files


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


async def prepare_program(package, destination, *, expected_name='', log=None, development=False):
    def stage():
        scan_tree(package)
        shutil.copytree(package, destination, ignore=shutil.ignore_patterns(*IGNORED), symlinks=True)
        return validate_package(destination, expected_name=expected_name), tree_version(destination)

    job = asyncio.create_task(asyncio.to_thread(stage))
    try:
        checked, fingerprint = await asyncio.shield(job)
    except asyncio.CancelledError:
        await job
        raise
    page_mode = checked['page_mode']
    if development:
        spec = checked['metadata'].get('web', {})
        mode = spec.get('build', {'source':'sdk'}.get(page_mode, page_mode)) if isinstance(spec, dict) else None
        if mode not in ('none','sdk','prebuilt'):
            raise ValueError('web.build 无效')
        if mode == 'sdk' and page_mode != 'source':
            raise ValueError('SDK 页面缺少 web/index.html')
        if mode == 'none' and (destination / 'web').exists():
            raise ValueError('无页面插件不能包含 web 目录')
        page_mode = 'source' if mode == 'sdk' else mode
        if page_mode == 'source' and (destination / 'web/dist').exists():
            shutil.rmtree(destination / 'web/dist')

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
        'fingerprint': fingerprint,
    }


def load_sources(store):
    value = store.kv_get(SOURCES_KEY)
    if value is None:
        value = store.kv_get('control:plugin-git-sources', {})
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


def describe(record):
    return {**{k: record[k] for k in ('development', 'path', 'fingerprint', 'applied_at', 'page') if k in record},
            'marketplace': public_marketplace(record)}


def migrate_records(store):
    sources = load_sources(store)
    for name, record in sources.items():
        if not isinstance(record, dict):
            sources[name] = {}
            continue
        clean = {k: record[k] for k in ('marketplace', 'program_hash', 'page', 'installed_at', 'updated_at',
                                        'development', 'path', 'applied_at', 'fingerprint', 'sha256') if k in record}
        if record.get('active') == 'dev':
            clean['development'] = True
        elif clean.get('marketplace') and re.fullmatch('[a-f0-9]{64}', str(record.get('commit'))):
            clean['sha256'] = record['commit']
        if clean.get('marketplace'):
            clean['marketplace'] = public_marketplace(clean)
        sources[name] = clean
    if sources != load_sources(store) or store.kv_get(SOURCES_KEY) is None:
        save_sources(store, sources)
    store.execute("DELETE FROM kv WHERE key='control:plugin-git-sources'")
