"""The service clock uses one IANA zone. Stored instants remain UTC timestamps."""
import os
import time
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def validate_zone(name):
    try:
        return ZoneInfo(name).key
    except (ValueError, TypeError, ZoneInfoNotFoundError):
        raise ValueError('时区须为有效 IANA 名称') from None


def detect_zone():
    candidates = [os.getenv('TZ', '').lstrip(':')]
    try:
        candidates.append(str(Path('/etc/localtime').resolve(strict=True)))
    except OSError:
        pass
    try:
        candidates.append(Path('/etc/timezone').read_text().strip())
    except (OSError, UnicodeError):
        pass
    for name in candidates:
        if name:
            try:
                return validate_zone(name.split('/zoneinfo/')[-1])
            except ValueError:
                continue
    return 'UTC'


_zone = ZoneInfo(detect_zone())


def set_zone(name):
    global _zone
    _zone = ZoneInfo(name)
    # Local subprocesses and plugins using the platform clock inherit the same zone.
    if os.environ.get('TZ') != name:
        os.environ['TZ'] = name
        if hasattr(time, 'tzset'):
            time.tzset()


def local_zone():
    return _zone
