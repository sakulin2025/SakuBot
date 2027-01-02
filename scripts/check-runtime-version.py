#!/usr/bin/env python3
"""Validate runtime version metadata, compute runtime layer fingerprint, and emit manifests."""
import argparse
import datetime
import hashlib
import json
import re
import sys
from pathlib import Path

SEMVER_RE = re.compile(r'^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$')
VERSION_RE = re.compile(r'^__version__\s*=\s*"([^"]+)"\s*$', re.M)
RUNTIME_VERSION_RE = re.compile(r'^__runtime_version__\s*=\s*([0-9]+)\s*$', re.M)
MIN_RUNTIME_VERSION_RE = re.compile(r'^__min_runtime_version__\s*=\s*([0-9]+)\s*$', re.M)
FROM_STAGE_RE = re.compile(r'^FROM\s+.+?\s+AS\s+([A-Za-z0-9._-]+)\s*$', re.I)

RUNTIME_STAGES = {'dependencies', 'python-base', 'runtime_node', 'plugin-wheels'}
RUNTIME_BASE_APP_COPY_PREFIXES = (
    'COPY sakubot',
    'COPY --from=frontend ',
    'COPY frontend/build-page.mjs ',
    'COPY frontend/src/ ',
    'COPY docs/ ',
    'COPY runtime-fingerprint.json ',
)
PACKAGE_JSON_RUNTIME_KEYS = (
    'dependencies',
    'devDependencies',
    'optionalDependencies',
    'peerDependencies',
    'overrides',
    'engines',
)
BASELINE_FILENAME = 'runtime-fingerprint.json'
DEFAULT_IMAGE = 'ghcr.io/sakulin2025/sakubot:latest'


def _normalize_text(text: str) -> str:
    lines = text.replace('\r\n', '\n').replace('\r', '\n').split('\n')
    return '\n'.join(line.rstrip() for line in lines).strip() + '\n'


def read_source_versions(root: Path) -> dict:
    init_path = root / 'sakubot' / '__init__.py'
    text = init_path.read_text(encoding='utf-8')

    version_match = VERSION_RE.search(text)
    if not version_match:
        raise ValueError(f'{init_path}: __version__ not found')
    version = version_match.group(1)
    if not SEMVER_RE.fullmatch(version):
        raise ValueError(f'Invalid __version__: {version}')

    runtime_match = RUNTIME_VERSION_RE.search(text)
    if not runtime_match:
        raise ValueError(f'{init_path}: __runtime_version__ not found')
    runtime_version = int(runtime_match.group(1))

    min_match = MIN_RUNTIME_VERSION_RE.search(text)
    if not min_match:
        raise ValueError(f'{init_path}: __min_runtime_version__ not found')
    min_runtime_version = int(min_match.group(1))

    if runtime_version < 1 or min_runtime_version < 1:
        raise ValueError('__runtime_version__ and __min_runtime_version__ must be >= 1')
    if min_runtime_version > runtime_version:
        raise ValueError(
            f'__min_runtime_version__ ({min_runtime_version}) cannot exceed '
            f'__runtime_version__ ({runtime_version})'
        )
    return {
        'version': version,
        'runtime_version': runtime_version,
        'min_runtime_version': min_runtime_version,
    }


def extract_dockerfile_runtime_lines(dockerfile_text: str) -> str:
    lines = dockerfile_text.replace('\r\n', '\n').replace('\r', '\n').split('\n')
    kept = []
    stage = None
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith('#'):
            continue
        upper = line.upper()
        if upper.startswith('FROM '):
            match = FROM_STAGE_RE.match(line)
            stage = match.group(1) if match else ''
            if stage in RUNTIME_STAGES or stage == 'runtime-base':
                kept.append(line)
            continue
        if stage is None:
            if upper.startswith('ARG '):
                kept.append(line)
            continue
        if stage in RUNTIME_STAGES:
            kept.append(line)
            continue
        if stage == 'runtime-base':
            if any(line.startswith(prefix) for prefix in RUNTIME_BASE_APP_COPY_PREFIXES):
                continue
            if '/app/runtime-info.json' in line:
                continue
            kept.append(line)
    return '\n'.join(kept) + '\n'


def _canonical_package_json(path: Path) -> str:
    data = json.loads(path.read_text(encoding='utf-8'))
    filtered = {key: data[key] for key in PACKAGE_JSON_RUNTIME_KEYS if key in data}
    return json.dumps(filtered, sort_keys=True, separators=(',', ':'), ensure_ascii=False)


def _canonical_package_lock(path: Path) -> str:
    data = json.loads(path.read_text(encoding='utf-8'))
    data.pop('version', None)
    packages = data.get('packages')
    if isinstance(packages, dict) and isinstance(packages.get(''), dict):
        packages[''] = {k: v for k, v in packages[''].items() if k != 'version'}
    return json.dumps(data, sort_keys=True, separators=(',', ':'), ensure_ascii=False)


def compute_runtime_fingerprint(root: Path) -> tuple[str, list[str]]:
    hasher = hashlib.sha256()
    inputs = []

    def feed(label: str, content: str):
        inputs.append(label)
        hasher.update(label.encode('utf-8'))
        hasher.update(b'\0')
        hasher.update(content.encode('utf-8'))
        hasher.update(b'\0')

    dockerfile = root / 'Dockerfile'
    if dockerfile.is_file():
        feed('Dockerfile (runtime stages)', extract_dockerfile_runtime_lines(dockerfile.read_text(encoding='utf-8')))

    for rel in ('sakubot/update.pub', 'sakubot/supervisor.py', 'sakubot/boot_updates.py', 'requirements.txt', 'requirements.lock', 'extensions/requirements.lock'):
        file_path = root / rel
        if file_path.is_file():
            feed(rel, _normalize_text(file_path.read_text(encoding='utf-8')))

    pkg_json = root / 'frontend' / 'package.json'
    if pkg_json.is_file():
        feed('frontend/package.json (deps)', _canonical_package_json(pkg_json))

    pkg_lock = root / 'frontend' / 'package-lock.json'
    if pkg_lock.is_file():
        feed('frontend/package-lock.json (deps)', _canonical_package_lock(pkg_lock))

    return f'sha256:{hasher.hexdigest()}', inputs


def build_baseline(root: Path) -> dict:
    versions = read_source_versions(root)
    fingerprint, inputs = compute_runtime_fingerprint(root)
    return {
        'runtime_version': versions['runtime_version'],
        'min_runtime_version': versions['min_runtime_version'],
        'fingerprint': fingerprint,
        'inputs': inputs,
    }


def check_baseline(root: Path) -> dict:
    versions = read_source_versions(root)
    fingerprint, _ = compute_runtime_fingerprint(root)
    baseline_path = root / BASELINE_FILENAME
    if not baseline_path.is_file():
        raise ValueError(
            f'{BASELINE_FILENAME} 不存在；请先运行 `python scripts/check-runtime-version.py --update` 生成基线。'
        )
    baseline = json.loads(baseline_path.read_text(encoding='utf-8'))
    if baseline.get('runtime_version') != versions['runtime_version']:
        raise ValueError(
            f'{BASELINE_FILENAME} 中的 runtime_version ({baseline.get("runtime_version")}) '
            f'与 sakubot/__init__.py ({versions["runtime_version"]}) 不一致；'
            '请运行 `python scripts/check-runtime-version.py --update` 同步。'
        )
    if baseline.get('min_runtime_version') != versions['min_runtime_version']:
        raise ValueError(
            f'{BASELINE_FILENAME} 中的 min_runtime_version ({baseline.get("min_runtime_version")}) '
            f'与 sakubot/__init__.py ({versions["min_runtime_version"]}) 不一致；'
            '请运行 `python scripts/check-runtime-version.py --update` 同步。'
        )
    if baseline.get('fingerprint') != fingerprint:
        raise ValueError(
            '检测到容器底层依赖指纹已变化，但 runtime-fingerprint.json 尚未更新。\n'
            f'  基线指纹: {baseline.get("fingerprint")}\n'
            f'  当前指纹: {fingerprint}\n'
            '若本次改动了底层依赖：\n'
            '  1) 如需升级底层代次，请先在 sakubot/__init__.py 递增 __runtime_version__（不兼容旧底层时同步递增 __min_runtime_version__）；\n'
            '  2) 如确认仅做向后兼容的底层微调，可直接运行 `python scripts/check-runtime-version.py --update` 确认并提交更新后的基线文件。'
        )
    return {**versions, 'fingerprint': fingerprint}


def emit_json(data: dict, destination: str):
    payload = json.dumps(data, indent=2, ensure_ascii=False) + '\n'
    if destination == '-':
        sys.stdout.write(payload)
    else:
        target = Path(destination)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(payload, encoding='utf-8')


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='SakuBot runtime version & fingerprint utility')
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parent.parent)
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--check', action='store_true', help='Validate versions and runtime fingerprint baseline')
    group.add_argument('--update', action='store_true', help='Update runtime-fingerprint.json baseline')
    group.add_argument('--emit-runtime-info', metavar='PATH', help='Emit container runtime-info.json (or - for stdout)')
    group.add_argument('--emit-release-manifest', metavar='PATH', help='Emit GitHub Release manifest JSON (or - for stdout)')
    parser.add_argument('--from-baseline', type=Path, help='Read runtime_version and fingerprint from an existing baseline file')
    parser.add_argument('--published-at', default='', help='ISO8601 published_at timestamp for release manifest')
    parser.add_argument('--image', default=DEFAULT_IMAGE, help='Container image reference for release manifest')
    args = parser.parse_args(argv)

    root = args.root.resolve()
    try:
        if args.update:
            baseline = build_baseline(root)
            emit_json(baseline, str(root / BASELINE_FILENAME))
            print(
                f'Updated {BASELINE_FILENAME}: runtime_version={baseline["runtime_version"]}, '
                f'min_runtime_version={baseline["min_runtime_version"]}, '
                f'fingerprint={baseline["fingerprint"]}'
            )
            return 0

        if args.emit_runtime_info:
            if args.from_baseline:
                baseline = json.loads(args.from_baseline.read_text(encoding='utf-8'))
                runtime_version = baseline['runtime_version']
                fingerprint = baseline['fingerprint']
            else:
                checked = check_baseline(root)
                runtime_version = checked['runtime_version']
                fingerprint = checked['fingerprint']
            emit_json({
                'schema_version': 1,
                'runtime_version': runtime_version,
                'runtime_fingerprint': fingerprint,
            }, args.emit_runtime_info)
            return 0

        if args.emit_release_manifest:
            checked = check_baseline(root)
            published_at = args.published_at or datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
            emit_json({
                'schema_version': 1,
                'version': checked['version'],
                'tag': f'v{checked["version"]}',
                'runtime_version': checked['runtime_version'],
                'min_runtime_version': checked['min_runtime_version'],
                'runtime_fingerprint': checked['fingerprint'],
                'published_at': published_at,
                'image': args.image,
                'overlay': None,
            }, args.emit_release_manifest)
            return 0

        checked = check_baseline(root)
        print(
            f'OK: version={checked["version"]}, runtime_version={checked["runtime_version"]}, '
            f'min_runtime_version={checked["min_runtime_version"]}, fingerprint={checked["fingerprint"]}'
        )
        return 0
    except Exception as exc:
        print(f'ERROR: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
