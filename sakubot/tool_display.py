"""Optional, console-only presentation declared with a tool."""
from copy import deepcopy
from dataclasses import dataclass
from typing import Callable


def _text(value, limit):
    return ' '.join(value.split())[:limit] if isinstance(value, str) else ''


@dataclass(frozen=True)
class ToolDisplay:
    label: str = ''
    matched: str | Callable[[dict, dict], str | None] = ''
    icon: str = ''

    def initial(self):
        return {key: value for key, value in (
            ('label', _text(self.label, 160)), ('icon', _text(self.icon, 40))) if value}

    def on_match(self, arguments, target=None):
        try:
            label = self.matched(deepcopy(arguments), deepcopy(target or {})) if callable(self.matched) else self.matched
        except Exception:
            # Presentation is optional and must never affect tool execution.
            return {}
        label = _text(label, 160)
        return {'label': label} if label else {}
