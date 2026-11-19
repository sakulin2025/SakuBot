"""Deterministic projections for independently configured affect dimensions."""

from math import exp, expm1, isfinite, log, sin, tau


DEFAULT_EMOTION = {
    'mood': {
        'enabled': True, 'baseline': 68, 'rate_per_hour': 0,
        'half_life_hours': 18, 'amplitude': 4, 'period_hours': 24,
    },
    'energy': {
        'enabled': True, 'baseline': 80, 'recovery_per_hour': 4,
        'activity_drain_per_hour': 12,
    },
    'loneliness': {
        'enabled': True, 'baseline': 10, 'rate_per_hour': 2,
        'half_life_hours': 0, 'amplitude': 0, 'period_hours': 24,
        'contact_relief': 15,
    },
}

LIMITS = {
    'baseline': (0, 100),
    'rate_per_hour': (-100, 100),
    'half_life_hours': (0, 8760),
    'amplitude': (0, 100),
    'period_hours': (0, 8760),
    'contact_relief': (0, 100),
    'recovery_per_hour': (0, 100),
    'activity_drain_per_hour': (0, 100),
}
LABELS = {'mood': '心情', 'energy': '精力', 'loneliness': '孤独感'}
LN2 = log(2)
LEGACY_ENERGY_KEYS = {'rate_per_hour', 'half_life_hours', 'amplitude', 'period_hours'}


def validate_emotion(value):
    """Fill omitted fields and validate exact JSON setting types."""
    if value is None:
        value = {}
    if not isinstance(value, dict) or value.keys() - DEFAULT_EMOTION.keys():
        raise ValueError('情绪节律只支持心情、精力和孤独感')

    result = {}
    for factor, defaults in DEFAULT_EMOTION.items():
        supplied = value.get(factor, {})
        if not isinstance(supplied, dict) or supplied.keys() - defaults.keys():
            raise ValueError(f'{LABELS[factor]}的情绪节律设置无效')
        settings = {**defaults, **supplied}
        if type(settings['enabled']) is not bool:
            raise ValueError(f'{LABELS[factor]}的启用状态应为布尔值')
        for name in settings:
            if name == 'enabled':
                continue
            lower, upper = LIMITS[name]
            number = settings[name]
            if type(number) not in (int, float) or not lower <= number <= upper:
                raise ValueError(f'{LABELS[factor]}的 {name} 应为 {lower} 至 {upper} 的有限数值')
        result[factor] = settings
    return result


def _finite(value, default):
    if type(value) in (int, float):
        try:
            if isfinite(value):
                return value
        except OverflowError:
            pass
    return default


def migrate_emotion(value):
    """Translate the former single-rate energy settings and validate the resulting config."""
    energy = value.get('energy') if isinstance(value, dict) else None
    if not isinstance(energy, dict) or not LEGACY_ENERGY_KEYS.intersection(energy):
        return validate_emotion(value)
    migrated = {key: item for key, item in energy.items() if key not in LEGACY_ENERGY_KEYS}
    rate = _finite(energy.get('rate_per_hour'), 0)
    if rate > 0:
        migrated.setdefault('recovery_per_hour', rate)
    elif rate < 0 and rate != -4:
        migrated.setdefault('activity_drain_per_hour', -rate)
    return validate_emotion({**value, 'energy': migrated})


def _bound(value):
    return round(max(0, min(100, value)), 2)


def _projection_anchor(settings, anchor, now):
    anchor = anchor or {}
    initial = max(0, min(100, _finite(anchor.get('value'), settings['baseline'])))
    timestamp = _finite(now, None)
    if not settings['enabled'] or timestamp is None:
        return initial, 0, 0
    end = timestamp / 3600
    start = min(end, _finite(anchor.get('at'), timestamp) / 3600)
    return initial, start, end


def project_energy(settings, anchor, now, *, working=False):
    """Recover while idle, or consume energy while in an activity."""
    initial, start, end = _projection_anchor(settings, anchor, now)
    rate = -settings['activity_drain_per_hour'] if working else settings['recovery_per_hour']
    return _bound(initial + rate * (end - start))


def project(factor_settings, anchor, now):
    """Compute a bounded value from the anchor, with drift, baseline pull and a Unix-time cycle."""
    initial, start, end = _projection_anchor(factor_settings, anchor, now)
    elapsed = end - start
    if elapsed <= 0:
        return _bound(initial)

    baseline = factor_settings['baseline']
    period = factor_settings['period_hours']
    amplitude = factor_settings['amplitude']
    at_anchor = at_end = 0
    if amplitude and period:
        at_anchor = amplitude * sin(tau * ((start % period) / period))
        at_end = amplitude * sin(tau * ((end % period) / period))

    # The anchor includes the cycle's value at that instant. Project the
    # underlying level, then add back the cycle at the requested time.
    level = initial - at_anchor
    rate = factor_settings['rate_per_hour']
    half_life = factor_settings['half_life_hours']
    if half_life:
        exponent = -LN2 * (elapsed / half_life)
        elapsed_integral = (-expm1(exponent)) * half_life / LN2
        level = baseline + (level - baseline) * exp(exponent) + rate * elapsed_integral
    else:
        level += rate * elapsed
    return _bound(level + at_end)
