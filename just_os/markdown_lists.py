"""Let a list interrupt an introductory paragraph in a chat answer."""

import re
from collections import Counter

from markdown.blockprocessors import BlockProcessor

_ITEM = re.compile(r" {0,3}([*+-]|[12]\.) +(?=\S)")
_WRAPPED_YEAR = re.compile(r"^( {0,3}\d{4})\.(?= +\S)", re.MULTILINE)
_BOLD = re.compile(r"(\*\*|__)(?:(?!\1).)+\1")
_OPERAND = re.compile(r"(?:\b(?:\d+(?:\.\d+)?|[a-zA-Z])|\([^()]+\))[,.;]?$")


def _list_start(block, lines):
    # Only paired backtick runs open inline code. Backslashes escape an
    # opening delimiter in prose, but have no special meaning inside code.
    remaining = Counter(re.findall(r"`+", block))
    ticks = None
    first = None
    for i in range(1, len(lines)):
        intro = lines[i - 1].strip()
        for escapes, delimiter in re.findall(r"(?<!\\)(\\*)(`+)", intro):
            remaining[delimiter] -= 1
            if ticks == delimiter:
                ticks = None
            elif not ticks and len(escapes) % 2 == 0 and remaining[delimiter]:
                ticks = delimiter
        marker = _ITEM.match(lines[i])
        if ticks or not marker:
            continue

        # Without an explicit introduction, wait for a second top-level
        # item. The first may include continuation lines or a nested list.
        if first is not None:
            start, previous = first
            if marker.start(1) > previous.start(1):
                continue
            if marker[1] == previous[1] or (previous[1] == "1." and marker[1] == "2."):
                return start
            first = None
        # Only 1. can start an ordered list inside a paragraph.
        if marker[1] == "2.":
            continue
        if intro.endswith((":", "：")) or _BOLD.fullmatch(intro):
            return i
        # A wrapped calculation has operands on both sides of the operator.
        if marker[1] in "*+-" and _OPERAND.search(intro) and _OPERAND.fullmatch(lines[i][marker.end():].strip()):
            continue
        first = i, marker
    return None


class AnswerListProcessor(BlockProcessor):
    """Split only the paragraph/list boundary. Markdown parses the list, including nesting."""

    def test(self, parent, block):
        return "\n" in block

    def run(self, parent, blocks):
        lines = blocks[0].split("\n")
        start = _list_start(blocks[0], lines)
        if start is None:
            return False
        # Hide the year marker until after Markdown parses the list. Unlike
        # a backslash escape, this also restores the exact text in code spans.
        items = _WRAPPED_YEAR.sub(lambda m: self.parser.md.htmlStash.store(m[0]), "\n".join(lines[start:]))
        blocks[:1] = ["\n".join(lines[:start]), items]
