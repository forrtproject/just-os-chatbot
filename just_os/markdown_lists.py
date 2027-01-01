"""Let a list interrupt an introductory paragraph in a chat answer."""

import re

from markdown.blockprocessors import BlockProcessor

_ITEM = re.compile(r" {0,3}(?:[*+-]|\d+\.) +(?=\S)")
_BOLD = re.compile(r"(\*\*|__).+\1")
_OPERAND = re.compile(r"\b(?:\d+(?:\.\d+)?|[a-zA-Z])$")


class AnswerListProcessor(BlockProcessor):
    """Split only the paragraph/list boundary. Markdown parses the list, including nesting."""

    def test(self, parent, block):
        return parent.tag != "li" and "\n" in block

    def run(self, parent, blocks):
        lines = blocks[0].split("\n")
        ticks = None
        first_item = None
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

            # Without an explicit introduction, wait for a second top-level
            # item. The first may include continuation lines or a nested list.
            if first_item is not None:
                break
            if intro.endswith((":", "：")) or _BOLD.fullmatch(intro):
                first_item = i
                break
            # A wrapped calculation has operands on both sides of the operator.
            item = lines[i].strip()
            if item[0] in "*+-" and _OPERAND.search(intro) and _OPERAND.fullmatch(item[1:].strip()):
                continue
            first_item = i
        else:
            return False

        blocks[:1] = ["\n".join(lines[:first_item]), "\n".join(lines[first_item:])]
