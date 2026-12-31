"""Build versioned runtime ZIPs and the v2 catalog without network or plugin imports."""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

from packaging.version import Version
from validate_submission import inspect_package, _scan_package_tree, REPO_SLUG_RE


SDK = json.loads(Path(__file__).with_name('sdk.json').read_text())


def compile_page(source, output):
    # The container sees just one page and a disposable output directory.
    output.mkdir(parents=True)
    with tempfile.TemporaryDirectory() as tmp:
        web = Path(tmp) / 'web'
        shutil.copytree(source, web, ignore=lambda path, names: ['dist'] if Path(path) == source else [])
        (web / 'dist').mkdir()
        subprocess.run([
            'docker', 'run', '--rm', '--pull=never', '--network=none', '--read-only',
            '--cap-drop=ALL', '--security-opt=no-new-privileges', '--pids-limit=256',
            '--user', f'{os.getuid()}:{os.getgid()}', '--tmpfs', '/tmp',
            '-v', f'{web}:/web:ro', '-v', f'{output.resolve()}:/web/dist:rw',
            'sakubot-page-sdk:' + SDK['commit'],
        ], check=True, timeout=240)
    _scan_package_tree(output)
    if not (output / 'index.html').is_file():
        raise ValueError('SDK 未生成页面入口')


def runtime_tree(package, files, dest, release):
    mode = release['web']['build']
    for relative in files:
        if relative.parts[0] == 'web' and (mode != 'prebuilt' or relative.parts[:2] != ('web', 'dist')):
            continue
        target = dest / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(package / relative, target)
    if mode == 'sdk':
        compile_page(package / 'web', dest / 'web/dist')
    (dest / 'sakubot-release.json').write_text(json.dumps(release, sort_keys=True))
    return _scan_package_tree(dest)


def write_archive(package, files, output):
    with zipfile.ZipFile(output, 'w') as archive:
        for relative in sorted(files):
            info = zipfile.ZipInfo(relative.as_posix())
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            info.compress_type = zipfile.ZIP_STORED
            archive.writestr(info, (package / relative).read_bytes())
    with output.open("rb") as archive_file:
        return hashlib.file_digest(archive_file, "sha256").hexdigest()


def source_hash(package, files):
    digest = hashlib.sha256()
    for path in sorted(files):
        digest.update(path.as_posix().encode() + b'\0')
        digest.update(hashlib.sha256((package / path).read_bytes()).digest())
    return digest.hexdigest()


def check_pr(root, base, actor, *, admin=False):
    def git(*args):
        return subprocess.check_output(['git', *args], cwd=root)
    paths = git('diff', '--no-renames', '--name-only', '-z', base, 'HEAD').decode().strip('\0').split('\0')
    allowed = {actor.lower()} - {'root'}
    if admin:
        allowed.add('root')
    changes = set()
    for path in paths:
        parts = path.split('/')
        if len(parts) < 4 or parts[0] != 'plugins' or parts[1] not in allowed:
            raise ValueError(f'只能修改自己的插件目录：{path!r}')
        changes.add('/'.join(parts[:3]))
    for path in sorted(changes):
        package = root / path
        publisher = package.parent.name
        if not package.exists() and not package.is_symlink():
            print('下架', path)
            continue
        if (root / 'plugins').is_symlink():
            raise ValueError('插件根目录不能为符号链接')
        meta = inspect_package(package, publisher, package.name)
        Version(meta['version'])
        if meta['page_mode'] == 'sdk':
            with tempfile.TemporaryDirectory() as tmp:
                compile_page(package / 'web', Path(tmp) / 'dist')
        previous = git('ls-tree', base, '--', path + '/plugin.json')
        if previous:
            old = json.loads(git('show', f'{base}:{path}/plugin.json'))
            if Version(meta['version']) <= Version(old['version']):
                raise ValueError(f'{path} 修改后须递增版本号')
        print(path, meta['version'], 'dependencies:', json.dumps(meta['dependencies'], ensure_ascii=False))
        summary = os.environ.get('GITHUB_STEP_SUMMARY')
        if summary:
            with open(summary, 'a', encoding='utf-8') as report:
                report.write(f"### {package.name}@{publisher} · {meta['version']}\n")
                report.write(f"页面模式：{meta['page_mode']}\n\n")
                report.write(f"自定义图标：{'有' if meta.get('icon_data') else '无'}\n\n")
                report.write('Python 依赖：' + ', '.join(meta['dependencies']) + '\n')


def build(root, output, rebuild=False):
    registry = json.loads((root / 'registry.json').read_text())
    slug = registry['repository']
    if not REPO_SLUG_RE.fullmatch(slug):
        raise ValueError('市场仓库名称无效')
    index = root / 'index.json'
    if not index.exists() and (output / 'index.json').is_file():
        index = output / 'index.json'
    previous = json.loads(index.read_text()) if index.exists() else {}
    old = {row['package_id']: row for row in previous.get('plugins', [])} if previous.get('schema_version') == 2 else {}
    output.mkdir(parents=True, exist_ok=True)
    rows = []
    base = f'https://github.com/{slug}'
    directory = root / 'plugins'
    if directory.is_symlink():
        raise ValueError('插件根目录不能为符号链接')
    for owner in sorted(directory.iterdir()):
        if owner.name == '.gitkeep':
            continue
        if owner.is_symlink() or not owner.is_dir():
            raise ValueError(f'发布者路径无效：{owner}')
        for package in sorted(owner.iterdir()):
            if package.is_symlink() or not package.is_dir():
                raise ValueError(f'插件路径无效：{package}')
            key = package.name + '@' + owner.name
            files = _scan_package_tree(package)
            fingerprint = source_hash(package, files)
            prior = old.get(key)
            if prior and not prior.get('revision'):
                prior = None
            unchanged = prior and prior['source_hash'] == fingerprint
            sdk = {'build': 'sdk', 'sdk_version': SDK['version'], 'sdk_commit': SDK['commit'],
                   'generation': SDK['generation']}
            sdk_changed = unchanged and prior.get('web', {}).get('build') == 'sdk' and prior['web'] != sdk
            if unchanged and prior.get('revision') and not sdk_changed and not rebuild and registry == previous.get('registry'):
                rows.append(prior)
                continue
            meta = inspect_package(package, owner.name, package.name)
            version = Version(meta['version'])
            if prior and not unchanged and version <= Version(prior['version']):
                raise ValueError(f'{key} 必须递增版本号')
            if meta['page_mode'] == 'sdk':
                meta['web'] = sdk
            revision = prior.get('revision', 0) if unchanged else 0
            if not revision or sdk_changed:
                revision += 1
            tag = f"{owner.name}.{package.name}-v{meta['version']}-r{revision}"
            filename = tag + '.zip'
            release = dict(package_id=key, version=meta['version'], revision=revision, web=meta['web'])
            with tempfile.TemporaryDirectory() as tmp:
                dest = Path(tmp) / 'runtime'
                selected = runtime_tree(package, files, dest, release)
                sha = write_archive(dest, selected, Path(tmp) / filename)
                if unchanged and prior.get('revision') == revision and sha != prior['artifact']['sha256']:
                    raise ValueError(f'{key} 同一修订的产物发生变化，请检查工具链或递增 SDK generation')
                shutil.copyfile(Path(tmp) / filename, output / filename)
            meta['homepage'] = meta['homepage'] or f'{base}/tree/main/plugins/{owner.name}/{package.name}'
            if not meta.get('icon_data'):
                meta.pop('icon_data', None)
            rows.append(dict(meta, id=package.name, publisher=owner.name, package_id=key,
                             source_hash=fingerprint, revision=revision, artifact={
                                 'url': f'{base}/releases/download/{tag}/{filename}', 'sha256': sha}))
    result = {'schema_version': 2, 'registry': registry, 'plugins': rows}
    pending = output / '.index.tmp'
    pending.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
    pending.replace(output / 'index.json')
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--base')
    parser.add_argument('--actor')
    parser.add_argument('--admin', action='store_true')
    parser.add_argument('--rebuild', action='store_true')
    parser.add_argument('--output', type=Path, default=Path('dist'))
    args = parser.parse_args()
    if args.base:
        check_pr(Path.cwd(), args.base, args.actor, admin=args.admin)
    else:
        build(Path.cwd(), args.output, args.rebuild)
