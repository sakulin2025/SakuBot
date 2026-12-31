"""Resolve the union of installed plugins into a replaceable, shared Python prefix."""
import asyncio
import hashlib
import importlib
import importlib.metadata as metadata
import json
import os
import shutil
import subprocess
import sys
import sysconfig
import tempfile
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from urllib.parse import unquote, urlsplit

from packaging.requirements import Requirement, InvalidRequirement
from packaging.utils import canonicalize_name

BUNDLED = Path(__file__).resolve().parent.parent / 'plugin-wheels'


def requirements(package):
    file = package / 'requirements.txt'
    if file.is_symlink():
        raise ValueError('插件依赖文件不能是符号链接')
    if not file.is_file():
        return []
    try:
        lines = file.read_text(encoding='utf-8-sig').splitlines()
    except UnicodeError:
        raise ValueError('requirements.txt 编码无效') from None
    result = []
    for line in map(str.strip, lines):
        if not line or line.startswith('#'):
            continue
        try:
            req = Requirement(line)
        except InvalidRequirement:
            raise ValueError('依赖须为 PyPI 包名和版本声明') from None
        if req.url or req.name.lower().endswith('.whl'):
            raise ValueError('依赖不支持外部 URL')
        result.append(req)
    return result


def collect(plugins, name='', replacement=None, *, only=None):
    packages = [p for p in plugins.iterdir() if not p.name.startswith('.') and p.name != name
                and (only is None or p.name in only) and not p.is_symlink() and (p / '__init__.py').is_file()] if plugins.is_dir() else []
    if replacement is not None:
        packages.append(replacement)
    return sorted({str(req) for package in packages for req in requirements(package)
                   if not req.marker or req.marker.evaluate()})


def site_path(prefix):
    return sysconfig.get_path('purelib', vars={'base': str(prefix), 'platbase': str(prefix)})


def paths(root):
    legacy = root / 'plugin_dependencies'
    return [str(legacy), site_path(legacy / '.managed')]


def activate(root):
    for path in paths(root):
        if path not in sys.path:
            sys.path.append(path)
    importlib.invalidate_caches()


def run_pip(args, env):
    try:
        return subprocess.run([sys.executable, '-m', 'pip', '--disable-pip-version-check',
                               '--no-input', '--retries', '1', '--timeout', '20', *args],
                              env=env, capture_output=True, timeout=240).returncode == 0
    except subprocess.TimeoutExpired:
        raise ValueError('安装插件依赖超时') from None


def resolve(target, specs, base, wheels, *, online, legacy=None, lock=None):
    """Use pip's solver, including extras and transitive constraints. Never mutate the interpreter."""
    target.mkdir()
    cache = target / 'wheels'
    cache.mkdir()
    if not specs:
        return
    constraints = target / 'base.txt'
    constraints.write_text(''.join(f'{name}=={version}\n' for name, version in base.items()))
    report = target / 'report.json'
    env = dict(os.environ)
    for key in ('PYTHONPATH', 'PIP_TARGET', 'PIP_PREFIX', 'PIP_USER', 'PIP_REQUIREMENT', 'PIP_CONSTRAINT'):
        env.pop(key, None)
    if legacy is not None:
        env['PYTHONPATH'] = str(legacy)
        env['PIP_NO_CACHE_DIR'] = '1'
    args = ['install', '--only-binary=:all:', '--prefix', str(target), '--no-build-isolation',
            '--no-compile', '-c', str(constraints), '--report', str(report), *specs]
    if lock is not None:
        args.extend(['-c', str(lock)])
    links = [item for path in wheels if path.is_dir() for item in ('--find-links', str(path))]
    if not run_pip([*args, '--dry-run', '--no-index', *links], env):
        # Adding one new package should not upgrade every unrelated plugin dependency.
        pins = target / 'installed.txt'
        active = metadata.distributions(path=[site_path(legacy / '.managed')]) if legacy else ()
        pins.write_text(''.join(f'{d.name}=={d.version}\n' for d in active))
        pinned = online and pins.stat().st_size and run_pip(
            [*args, '--dry-run', '-c', str(pins), *links], env)
        if not online or not (pinned or run_pip([*args, '--dry-run', *links], env)):
            raise ValueError('插件依赖尚未满足，请检查版本、网络或 wheel 可用性：' + '、'.join(specs))
    downloads = []
    for item in json.loads(report.read_text())['install']:
        info = item['download_info']
        url = urlsplit(info['url'])
        if canonicalize_name(item['metadata']['name']) in base:
            raise ValueError('不能替换已有 Python 依赖')
        if url.scheme == 'file':
            source = Path(unquote(url.path))
            if source.parent not in wheels or source.is_symlink():
                raise ValueError('插件依赖来源无效')
            shutil.copyfile(source, cache / source.name)
        elif online and url.scheme == 'https' and url.path.endswith('.whl'):
            digest = info['archive_info']['hashes']['sha256']
            downloads.append(url._replace(fragment='sha256=' + digest).geturl())
        else:
            raise ValueError('插件依赖仅支持 wheel')
    if downloads and not run_pip(['download', '--no-index', '--no-deps', '--only-binary=:all:',
                                  '-d', str(cache), *downloads], env):
        raise ValueError('下载插件依赖失败')
    if not run_pip([*args, '--no-index', '--find-links', str(cache)], env):
        raise ValueError('安装插件依赖失败')
    report.unlink()


def installed(legacy=None):
    # Protect both image distributions and older manually installed packages.
    base = {}
    search = [p for p in sys.path if '.managed' not in Path(p).parts]
    if legacy is not None and str(legacy) not in search:
        search.append(str(legacy))
    for dist in metadata.distributions(path=search):
        if dist.name:
            base.setdefault(canonicalize_name(dist.name), dist.version)
    return base


def replaced_modules(current, stage):
    # Inspect RECORD rather than reading loaded Python files and native binaries.
    versions = {d.name: d.version for d in metadata.distributions(path=[site_path(stage)])}
    return {file.parts[0].split('.')[0]
            for dist in metadata.distributions(path=[site_path(current)])
            if versions.get(dist.name) != dist.version
            for file in dist.files or () if file.parts}


def managed_modules(directory):
    return {key: module for key, module in sys.modules.copy().items()
            if str(getattr(module, '__file__', '')).startswith(str(directory) + os.sep)}


@contextmanager
def swap(current, stage, previous, replaced):
    """Keep unchanged imports shared. Drop stale module entries on upgrade and rollback."""
    loaded = managed_modules(current)
    if current.exists():
        current.rename(previous)
    try:
        if stage.exists():
            stage.rename(current)
        for key in loaded:
            if key.partition('.')[0] in replaced:
                sys.modules.pop(key, None)
        importlib.invalidate_caches()
        yield
    except BaseException:
        for key in managed_modules(current):
            sys.modules.pop(key, None)
        sys.modules.update(loaded)
        if current.exists():
            current.rename(stage)
        if previous.exists():
            previous.rename(current)
        importlib.invalidate_caches()
        raise


@asynccontextmanager
async def change(root, name='', replacement=None, *, online=True, before_swap=None, only=None, validate_only=False):
    """Caller holds the control lock. Revert the prefix before reloading an old plugin."""
    specs = collect(root / 'plugins', name, replacement, only=only)
    legacy = root / 'plugin_dependencies'
    current = legacy / '.managed'
    if current.is_symlink() or legacy.is_symlink():
        raise ValueError('插件依赖目录不能是符号链接')
    if current.exists() and not (current / 'signature').is_file():
        raise ValueError('插件依赖目录已被占用')
    if not specs and not current.exists():
        if before_swap:
            await before_swap()
        yield
        return
    base = await asyncio.to_thread(installed, legacy)
    signature = hashlib.sha256(json.dumps([sys.version, sysconfig.get_platform(), specs, base],
                                          sort_keys=True).encode()).hexdigest()
    marker = current / 'signature'
    if marker.is_file() and marker.read_text() == signature:
        if before_swap:
            await before_swap()
        activate(root)
        yield
        return
    legacy.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=legacy, prefix='.resolve-') as tmp:
        stage = Path(tmp) / 'next'
        previous = Path(tmp) / 'previous'
        if specs:
            job = asyncio.create_task(asyncio.to_thread(resolve, stage, specs, base,
                                      [current / 'wheels', BUNDLED], online=online, legacy=legacy))
            try:
                await asyncio.shield(job)
            except asyncio.CancelledError:
                await job
                raise
            (stage / 'signature').write_text(signature)
        if validate_only:
            yield
            return
        replaced = await asyncio.to_thread(replaced_modules, current, stage)
        if before_swap:
            await before_swap()
        activate(root)
        with swap(current, stage, previous, replaced):
            yield


async def restore(root, store, bundled):
    """Migrate older volumes too, including plugins no longer shipped in the image."""
    try:
        async with change(root):
            return
    except (ValueError, OSError) as exc:
        store.log('error', 'plugins', 'plugin.dependencies.failed', data={'error': str(exc)})
    # A broken third-party declaration must not prevent initial offline bundle setup.
    if not (root / 'plugin_dependencies' / '.managed').exists():
        try:
            async with change(root, online=False, only=bundled):
                pass
        except (ValueError, OSError) as exc:
            store.log('error', 'plugins', 'plugin.dependencies.bundled_failed', data={'error': str(exc)})


if __name__ == '__main__':
    # BuildKit supplies only committed plugin trees. Use the runtime parser and resolver.
    bundles, output, lock, *wheel_dirs = map(Path, sys.argv[1:])
    base = installed()
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / 'prefix'
        resolve(target, collect(bundles), base, wheel_dirs, online=True, lock=lock)
        shutil.copytree(target / 'wheels', output)
