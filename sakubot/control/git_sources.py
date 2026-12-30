"""Resolve plugin Git targets without changing the deployed program."""
import hashlib
import json
import tempfile
from pathlib import Path

from .. import plugin_git as git, preinstalled
from ..marketplace_package import release_key
from ..plugin_packages import program_path, tree_version


def location(record):
    return {key: record.get(key, default) for key, default in
            (('url', ''), ('ref', ''), ('ref_kind', 'branch'), ('subdir', ''))}


def marketplace_binding(record):
    return git.public_marketplace(record)


def sources(name, record):
    if marketplace_binding(record):
        active = 'dev' if record.get('active') == 'dev' else 'marketplace'
        dev = location(record) if active == 'dev' else record.get('dev')
        return active, {'url': '', 'ref': '', 'ref_kind': 'release', 'subdir': ''}, dev
    bundle = preinstalled.repository_manifest().get(name) if name in preinstalled.IDS else None
    if not preinstalled.git_source(bundle):
        return 'custom', None, None
    official = location(bundle)
    active = record.get('active') or ('official' if location(record) == official else 'dev')
    dev = location(record) if active == 'dev' else record.get('dev')
    return active, official, dev


def describe(name, record, runtime=None):
    active, official, dev = sources(name, record)
    def display(item):
        return {**location(item), 'url': git.public_url(item['url'])} if item else None
    public = git.public_source(record)
    if public and public.get('marketplace') and runtime is not None:
        marketplace = getattr(runtime, 'marketplace', None)
        if marketplace is not None:
            info = public['marketplace']
            info['source_name'] = marketplace.source_name(info['source_id'], info['source_name'])
    return {**public, 'active': active,
            'official': display(official), 'dev': display(dev)}


async def resolve(runtime, name, record, target):
    binding = marketplace_binding(record)
    if binding and (target == {'mode': 'official'} or (not target and record.get('active') != 'dev')):
        marketplace = getattr(runtime, 'marketplace', None)
        if marketplace is None:
            raise ValueError('插件市场服务不可用')
        if binding['package_id'] != name:
            raise ValueError('市场来源与已安装插件身份不一致')
        resolved = await marketplace.resolve_plugin_update(binding, refresh=True)
        return 'marketplace', {**location(resolved), 'commit': resolved['commit'], 'local_market': resolved.get('local_market', False)}, resolved['marketplace']

    active, official, dev = sources(name, record)
    mode = target.get('mode', active)
    if mode == 'official' and official and set(target) <= {'mode'}:
        return mode, official, None
    if mode == 'dev' and official and set(target) == {'mode'} and dev:
        return mode, dev, None
    if not target:
        return active, location(record), None
    if (mode != ('dev' if official else 'custom') or not target.get('url')
            or set(target) - {'mode', 'url', 'ref', 'subdir'}):
        raise ValueError('目标来源无效，预装插件只允许编辑开发源')
    url = git.validate_url(target['url'])
    # The console displays SSH locations without the transport user.
    previous = dev if official else record
    if previous and url == git.public_url(previous['url']):
        url = git.validate_url(previous['url'])
    info = await git.resolve_remote_ref(url, git.validate_ref(target.get('ref', '')))
    return mode, location({**info, 'url': url, 'subdir': git.validate_subdir(target.get('subdir', ''))}), None


async def compare(root, record, dest, target, name, inspect_package):
    current = record.get('commit', '')
    same = current == target
    if same and not inspect_package:
        return 'same', 0, 0
    staging = root / 'temp'
    staging.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=staging, prefix='plugin-git-check-') as tmp:
        repo = Path(tmp)
        async def run(*args):
            return await git.run_git(['-C', tmp, *args])
        await run('init', '-q')
        if dest['ref_kind'] == 'commit':
            try:
                await run('fetch', '--quiet', '--no-tags', '--', git.validate_url(dest['url']), target)
            except RuntimeError:
                await run('fetch', '--quiet', '--no-tags', '--', git.validate_url(dest['url']))
            try:
                fetched = (await run('rev-parse', target + '^{commit}')).strip().lower()
            except RuntimeError:
                raise ValueError(f'插件仓库中未找到市场指定的提交：{target[:12]}') from None
            if fetched != target:
                raise ValueError('目标提交已变化，请重新检查')
        else:
            ref = ('refs/heads/' if dest['ref_kind'] == 'branch' else 'refs/tags/') + dest['ref']
            await run('fetch', '--quiet', '--no-tags', '--', git.validate_url(dest['url']), ref)
            if (await run('rev-parse', 'FETCH_HEAD^{commit}')).strip().lower() != target:
                raise ValueError('目标提交已变化，请重新检查')
        if inspect_package:
            await run('checkout', '-q', '--detach', target)
            package = git.find_package(repo, dest['subdir'])
            git.validate_package(package, expected_name=name)
            dest['subdir'] = '' if package == repo else package.relative_to(repo).as_posix()
        if same:
            return 'same', 0, 0
        if not git.HEX_REF.fullmatch(current):
            return 'unknown', None, None
        try:
            try:
                await run('cat-file', '-e', current + '^{commit}')
            except RuntimeError:
                try:
                    await run('fetch', '--quiet', '--no-tags', '--', git.validate_url(record['url']), current)
                except RuntimeError:
                    await run('fetch', '--quiet', '--no-tags', '--', git.validate_url(record['url']))
            if (await run('rev-parse', '--is-shallow-repository')).strip() != 'false':
                return 'unknown', None, None
            ahead, behind = map(int, (await run('rev-list', '--left-right', '--count',
                                               target + '...' + current)).split())
            if not behind:
                return 'ahead', ahead, 0
            if not ahead:
                return 'behind', 0, behind
            base = await git.run_git(['-C', tmp, 'merge-base', target, current], allowed_codes=(1,))
            return ('diverged' if base.strip() else 'unrelated'), ahead, behind
        except RuntimeError:
            return 'unknown', None, None


def fingerprint(root, name):
    return tree_version(program_path(root, name))


async def preview(runtime, name, record, target):
    mode, dest, mkt_meta = await resolve(runtime, name, record, target)
    commit = dest['commit'] if mode == 'marketplace' else await git.remote_commit(dest)
    root = runtime.config.root
    inspect_pkg = bool(target) or (
        mode == 'marketplace'
        and (dest['url'] != record.get('url') or dest['subdir'] != record.get('subdir', ''))
    )
    if mode == 'marketplace':
        ahead = behind = None
        previous = record['marketplace'].get('version')
        if record.get('active') == 'dev' or not previous:
            relation = 'unknown'
        else:
            old, new = release_key(record['marketplace']), release_key(mkt_meta)
            if old == new and record.get('ref_kind') == 'release' and record.get('commit') not in ('', commit):
                raise ValueError('市场同版本同修订安装包摘要已变化，拒绝覆盖')
            relation = 'same' if old == new else ('ahead' if new > old else 'behind')
    else:
        # A distribution archive has no Git ancestry. Never fetch its URL as a repository.
        previous = {} if record.get('ref_kind') == 'release' else record
        relation, ahead, behind = await compare(root, previous, dest, commit, name, inspect_pkg)
    digest = fingerprint(root, name)
    modified = digest != record.get('program_hash')
    warnings = []
    if relation in ('behind', 'diverged', 'unrelated', 'unknown'):
        warnings.append({'behind': '目标落后，将回退版本', 'diverged': '提交历史已分叉，将覆盖当前版本',
                         'unrelated': '没有共同历史，将替换为其他实现',
                         'unknown': '无法验证提交关系'}[relation])
    if mode == 'marketplace' and relation == 'unknown':
        warnings[-1] = '将使用市场发行包替换当前程序，无法比较原版本'
    if modified:
        warnings.append('本地程序已修改，更新将覆盖本地改动')
    if dest['subdir'] != record.get('subdir', '') and relation == 'same':
        warnings.append('同一提交的插件子目录发生变化，将替换程序')
    snapshot = [name, record, mode, dest, commit, digest, relation, warnings, mkt_meta]
    token = hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest()
    return mode, dest, digest, dict(remote_commit=commit, relation=relation, ahead=ahead, behind=behind,
        update_available=relation == 'ahead', local_modified=modified, warnings=warnings,
        check_token=token, target={**dest, 'mode': mode, 'url': git.public_url(dest['url'])},
        marketplace=mkt_meta)
