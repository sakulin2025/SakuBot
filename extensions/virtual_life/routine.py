"""Local routine, daily rollover and energy-biased activity intervals."""

import random
import re
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

ZONE = ZoneInfo('Asia/Shanghai')
CLOCK = re.compile(r'(?:[01][0-9]|2[0-3]):[0-5][0-9]')


def routine(now, config):
    day = now.date()
    wake = datetime.combine(day, time.fromisoformat(config['sleep_end']), ZONE)
    if now < wake:
        wake -= timedelta(days=1)
    sleep = datetime.combine(wake.date(), time.fromisoformat(config['sleep_start']), ZONE)
    if sleep <= wake:
        sleep += timedelta(days=1)
    reflection = datetime.combine(wake.date(), time.fromisoformat(config['reflection_time']), ZONE)
    if reflection < wake:
        reflection += timedelta(days=1)
    return wake, reflection, sleep


def delay_seconds(minimum, maximum, energy):
    # At full energy sample the shorter of two intervals. At zero sample
    # the longer. Mixing at intermediate levels changes the odds smoothly.
    first, second = sorted((random.uniform(minimum, maximum), random.uniform(minimum, maximum)))
    return 60 * (first if random.random() < energy / 100 else second)
