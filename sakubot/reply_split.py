"""Keep paired punctuation intact when applying a configured reply regex."""

from bisect import bisect_right


PAIRS = {
    '《': '》', '〈': '〉', '「': '」', '『': '』', '｢': '｣',
    '“': '”', '‘': '’', '«': '»', '‹': '›',
    '【': '】', '〔': '〕', '〖': '〗', '〘': '〙', '〚': '〛',
    '（': '）', '［': '］', '｛': '｝', '＜': '＞',
    '(': ')', '[': ']', '{': '}', '"': '"', "'": "'",
}


def paired_ranges(text):
    stack, opens, matches = [], {}, []
    escaped = False
    for index, char in enumerate(text):
        if escaped:
            escaped = False
            continue
        if char == '\\':
            escaped = True
            continue
        if char == "'" and index:
            previous = text[index - 1]
            following = text[index + 1:index + 2]
            if previous.isascii() and previous.isalnum() and (
                char not in opens or following.isascii() and following.isalnum()
            ):
                continue  # Contractions and trailing English possessives.
        if char in opens:
            depth = opens[char][-1]
            matches.append((stack[depth][1], index + 1))
            # A literal, unmatched opener inside a closed pair stays part of its text.
            while len(stack) > depth:
                closer, _ = stack.pop()
                opens[closer].pop()
                if not opens[closer]:
                    del opens[closer]
        elif char in PAIRS:
            closer = PAIRS[char]
            opens.setdefault(closer, []).append(len(stack))
            stack.append((closer, index))

    merged = []
    for start, end in sorted(matches):
        if merged and start < merged[-1][1]:
            earlier, outer_end = merged[-1]
            merged[-1] = (earlier, max(outer_end, end))
        else:
            merged.append((start, end))
    return merged


class PairedText:
    def __init__(self, text):
        self.ranges = paired_ranges(text)
        self.ends = [end for _, end in self.ranges]

    def outside_matches(self, pattern, text, offset=0):
        """Run the original regex, filtering matches that touch a protected pair."""
        index = bisect_right(self.ends, offset)
        for match in pattern.finditer(text):
            index = bisect_right(self.ends, offset + match.start(), lo=index)
            if index == len(self.ranges) or self.ranges[index][0] >= offset + match.end():
                yield match

    def remove_outside(self, pattern, text, offset=0):
        if pattern is None:
            return text
        pieces, start = [], 0
        for match in self.outside_matches(pattern, text, offset):
            pieces.append(text[start:match.start()])
            start = match.end()
        pieces.append(text[start:])
        return ''.join(pieces)


def limit_reply(text, limit):
    """Keep a fitting pair together when a delivery cap forces another split."""
    if len(text) <= limit:
        yield text
        return
    paired = PairedText(text)
    offset = 0
    while offset < len(text):
        end = min(offset + limit, len(text))
        index = bisect_right(paired.ends, end)
        if index < len(paired.ranges):
            start, _ = paired.ranges[index]
            if offset < start < end:
                end = start
        yield text[offset:end]
        offset = end
