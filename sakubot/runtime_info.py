"""Local runtime version metadata, preferring container-baked image info over source defaults."""
import json
import os
from pathlib import Path

from . import __min_runtime_version__, __runtime_version__, __version__

DEFAULT_RUNTIME_INFO_PATH = Path('/app/runtime-info.json')
ENV_RUNTIME_INFO_PATH = 'SAKUBOT_RUNTIME_INFO'


def _positive_int(value):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 1


def _resolve_path(path=None):
    if path is not None:
        return Path(path)
    env = os.environ.get(ENV_RUNTIME_INFO_PATH, '').strip()
    return Path(env) if env else DEFAULT_RUNTIME_INFO_PATH


def read_image_runtime_info(path=None):
    target = _resolve_path(path)
    try:
        raw = target.read_text(encoding='utf-8')
    except (OSError, UnicodeError):
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(data, dict) or data.get('schema_version') != 1:
        return None
    runtime_version = data.get('runtime_version')
    if not _positive_int(runtime_version):
        return None
    fingerprint = data.get('runtime_fingerprint')
    return {
        'runtime_version': runtime_version,
        'runtime_fingerprint': fingerprint if isinstance(fingerprint, str) else '',
        'path': str(target),
    }


def local_runtime_version(path=None):
    image = read_image_runtime_info(path)
    if image is not None:
        return image['runtime_version']
    return __runtime_version__


def runtime_metadata(path=None):
    image = read_image_runtime_info(path)
    return {
        'version': __version__,
        'runtime_version': image['runtime_version'] if image is not None else __runtime_version__,
        'min_runtime_version': __min_runtime_version__,
        'runtime_fingerprint': image['runtime_fingerprint'] if image is not None else '',
        'runtime_source': 'image' if image is not None else 'source',
    }
