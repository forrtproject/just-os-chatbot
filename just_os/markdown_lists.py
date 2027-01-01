"""Let a list interrupt an introductory paragraph in a chat answer."""

import re

from markdown.blockprocessors import BlockProcessor

_ITEM = re.compile(r" {0,3}(?:[*+-]|\d+\.) +(?=\S)")
_BOLD = re.compile(r"(\*\*|__).+\1")
_OPERAND = re.compile(r"[*+-] +(?:\d+(?:\.\d+)?|[a-z])")


class AnswerListProcessor(BlockProcessor):
    """Split only the paragraph/list boundary. Markdown parses the list, including nesting."""

    def test(self, parent, block):
        return parent.tag != "li" and "\n" in block

    def run(self, parent, blocks):
        lines = blocks[0].split("\n")
        ticks = None
        for i in range(1, len(lines)):
            intro = lines[i - 1].strip()
            # Inline code may span lines. Fenced and indented blocks are handled before us.
            for delimiter in re.findall(r"(?<!\\)`+", intro):
                if ticks is None:
                    ticks = delimiter
                elif ticks == delimiter:
                    ticks = None
            if ticks or not _ITEM.match(lines[i]):
                continue

            # Without an explicit introduction, require consecutive items and
            # leave wrapped calculations such as "2\n* 3\n* 4" in the paragraph.
            introduced = intro.endswith((":", "：")) or _BOLD.fullmatch(intro)
            repeated = i + 1 < len(lines) and _ITEM.match(lines[i + 1])
            if introduced or (repeated and not _OPERAND.fullmatch(lines[i].strip())):
                blocks[:1] = ["\n".join(lines[:i]), "\n".join(lines[i:])]
                return
        return False
