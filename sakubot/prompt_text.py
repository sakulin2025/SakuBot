"""Readable text for model-facing records, separate from transport serialization."""

from collections.abc import Mapping


def line(value):
    return ' '.join(str(value).split())


def fields(items):
    """Keep multiline values inside the same list item."""
    output = []
    for label, value in items:
        if value is None or value == '':
            continue
        content = str(value).splitlines()
        output.append(f'- {line(label)}：{content[0] if content else ""}')
        output.extend('  ' + part for part in content[1:])
    return '\n'.join(output)


def records(value, depth=0):
    """Format legacy plugin/event metadata without embedding JSON in the prompt."""
    if isinstance(value, Mapping):
        output = []
        for key, child in value.items():
            if child is None or child == '' or child == [] or child == {}:
                continue
            label = line(key)
            if isinstance(child, (Mapping, list, tuple)):
                block = records(child, depth + 1)
                if block:
                    output.append('  ' * depth + f'- {label}：')
                    output.append(block)
            else:
                output.append('  ' * depth + f'- {label}：{line(child)}')
        return '\n'.join(output)
    if isinstance(value, (list, tuple)):
        output = []
        for child in value:
            if isinstance(child, (Mapping, list, tuple)):
                block = records(child, depth + 1)
                if block:
                    output += ['  ' * depth + '-', block]
            else:
                output.append('  ' * depth + '- ' + line(child))
        return '\n'.join(output)
    return '  ' * depth + line(value)
