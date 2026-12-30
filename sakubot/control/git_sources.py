"""Resolve plugin Git targets without changing the deployed program."""
import hashlib
import json
import tempfile
from pathlib import Path

from .. import plugin_git as git, preinstalled
from ..plugin_packages import program_path, tree_version


def location(record):
    return {key: record.get(key, default) for key, default in
            (('url', ''), ('ref', ''), ('ref_kind', 'branch'), ('subdir', ''))}


def sources(name, record):
    bundle = preinstalled.repository_manifest().get(name) if name in preinstalled.IDS else None
    if not preinstalled.git_source(bundle):
        return 'custom', None, None
    official = location(bundle)
    active = record.get('active') or ('official' if location(record) == official else 'dev')
    dev = location(record) if active == 'dev' else record.get('dev')
    return active, official, dev


def describe(name, record):
    active, official, dev = sources(name, record)
    def display(item):
        return {**location(item), 'url': git.public_url(item['url'])} if item else None
    return {**git.public_source(record), 'active': active,
            'official': display(official), 'dev': display(dev)}


async def resolve(name, record, target):
    active, official, dev = sources(name, record)
    mode = target.get('mode', active)
    if mode == 'official' and official and set(target) <= {'mode'}:
        return mode, official
    if mode == 'dev' and official and set(target) == {'mode'} and dev:
        return mode, dev
    if not target:
        return active, location(record)
    if (mode != ('dev' if official else 'custom') or not target.get('url')
            or set(target) - {'mode', 'url', 'ref', 'subdir'}):
        raise ValueError('目标来源无效，预装插件只允许编辑开发源')
    url = git.validate_url(target['url'])
    # The console displays SSH locations without the transport user.
    previous = dev if official else record
    if previous and url == git.public_url(previous['url']):
        url = git.validate_url(previous['url'])
    info = await git.resolve_remote_ref(url, git.validate_ref(target.get('ref', '')))
    return mode, location({**info, 'url': url, 'subdir': git.validate_subdir(target.get('subdir', ''))})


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
        ref = dest['ref']
        if dest['ref_kind'] != 'commit':
            ref = ('refs/heads/' if dest['ref_kind'] == 'branch' else 'refs/tags/') + ref
        await run('fetch', '--quiet', '--no-tags', '--', git.validate_url(dest['url']), ref)
        if (await run('rev-parse', 'FETCH_HEAD^{commit}')).strip() != target:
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
                await run('fetch', '--quiet', '--no-tags', '--', git.validate_url(record['url']), current)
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
    mode, dest = await resolve(name, record, target)
    commit = await git.remote_commit(dest)
    root = runtime.config.root
    relation, ahead, behind = await compare(root, record, dest, commit, name, bool(target))
    digest = fingerprint(root, name)
    modified = digest != record.get('program_hash')
    warnings = []
    if relation in ('behind', 'diverged', 'unrelated', 'unknown'):
        warnings.append({'behind': '目标落后，将回退版本', 'diverged': '提交历史已分叉，将覆盖当前版本',
                         'unrelated': '没有共同历史，将替换为其他实现',
                         'unknown': '无法验证提交关系'}[relation])
    if modified:
        warnings.append('本地程序已修改，更新将覆盖本地改动')
    if dest['subdir'] != record.get('subdir', '') and relation == 'same':
        warnings.append('同一提交的插件子目录发生变化，将替换程序')
    snapshot = [name, record, mode, dest, commit, digest, relation, warnings]
    token = hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest()
    return mode, dest, digest, dict(remote_commit=commit, relation=relation, ahead=ahead, behind=behind,
        update_available=relation == 'ahead', local_modified=modified, warnings=warnings,
        check_token=token, target={**dest, 'mode': mode, 'url': git.public_url(dest['url'])})
