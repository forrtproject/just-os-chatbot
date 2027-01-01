"""Let a list interrupt an introductory paragraph in a chat answer."""

import re
from collections import Counter

from markdown.blockprocessors import BlockProcessor

_ITEM = re.compile(r" {0,3}([*+-]|\d+\.) +(?=\S)")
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
            return first
        # Only 1. can interrupt a paragraph. Keep years such as "2024." intact.
        if marker[1].endswith(".") and marker[1] != "1.":
            continue
        if intro.endswith((":", "：")) or _BOLD.fullmatch(intro):
            return i
        # A wrapped calculation has operands on both sides of the operator.
        if marker[1] in "*+-" and _OPERAND.search(intro) and _OPERAND.fullmatch(lines[i][marker.end():].strip()):
            continue
        first = i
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
        blocks[:1] = ["\n".join(lines[:start]), "\n".join(lines[start:])]
