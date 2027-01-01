"""Let a list interrupt an introductory paragraph in a chat answer."""

import re
from collections import Counter

from markdown.blockprocessors import BlockProcessor

_ITEM = re.compile(r" {0,3}([*+-]|[12]\.) +(?=\S)")
_WRAPPED_YEAR = re.compile(r"^ *\d{4}\.(?= +\S)")
_HEADING = re.compile(r"(\*\*|__|\*|_)(?:(?!\1).)+\1")
_OPERAND = re.compile(r"(?:\b(?:\d+(?:\.\d+)?|[a-zA-Z])|\([^()]+\))[,.;]?$")


def _code_lines(block, lines):
    # Only paired backtick runs open inline code. Backslashes escape an
    # opening delimiter in prose, but have no special meaning inside code.
    remaining = Counter(re.findall(r"`+", block))
    ticks = None
    for i in range(1, len(lines)):
        intro = lines[i - 1].strip()
        for escapes, delimiter in re.findall(r"(?<!\\)(\\*)(`+)", intro):
            remaining[delimiter] -= 1
            if ticks == delimiter:
                ticks = None
            elif not ticks and len(escapes) % 2 == 0 and remaining[delimiter]:
                ticks = delimiter
        if ticks:
            yield i


def _list_start(block, lines):
    code = set(_code_lines(block, lines))
    first = None
    for i in range(1, len(lines)):
        intro = lines[i - 1].strip()
        marker = _ITEM.match(lines[i])
        if i in code or not marker:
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
        if intro.endswith((":", "：")) or _HEADING.fullmatch(intro):
            return i
        # A wrapped calculation has operands on both sides of the operator.
        if marker[1] in "*+-" and _OPERAND.search(intro) and _OPERAND.fullmatch(lines[i][marker.end():].strip()):
            continue
        first = i, marker
    if first is not None:
        start, marker = first
        intro = lines[start - 1].strip()
        item = lines[start][marker.end():].strip()
        # A single bullet is enough after prose. Keep a wrapped operand
        # or a change of marker in an ambiguous paragraph as written.
        right = re.split(r"[,;]|\s+[+*/=-]", item, maxsplit=1)[0]
        if not intro.endswith(".") and _OPERAND.search(intro) and _OPERAND.fullmatch(right):
            return None
        if marker[1] in "*+-" and not _ITEM.match(intro) and not _OPERAND.fullmatch(item):
            return start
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


_MARKER = re.compile(r"^( *)(?:[*+-]|\d+\.) +(?=\S)")


class NestedListProcessor(BlockProcessor):
    """Adapt short child indents to Python-Markdown's four-space list levels."""

    def __init__(self, parser):
        super().__init__(parser)
        self.indents = {}

    def test(self, parent, block):
        return bool(_MARKER.match(block))

    def run(self, parent, blocks):
        lines = blocks[0].split("\n")
        base = len(_MARKER.match(lines[0])[1])
        # A loose sibling can itself have 1–3 leading spaces. Compare
        # indentation with the open list at this parent, not column zero.
        levels = self.indents.setdefault(parent, [])
        if not len(parent) or parent[-1].tag not in ("ol", "ul"):
            levels.clear()
        while levels and base < levels[-1]:
            levels.pop()
        if base >= 4 and (not levels or base - levels[-1] > 4):
            return False  # indented code
        if not levels or base - levels[-1] >= 2:
            levels.append(base)
        # Prevent the built-in list parser from treating markers inside
        # multiline code spans as either siblings or children.
        code = set(_code_lines(blocks[0], lines))
        stashed = set()
        # A wrapped year is prose, even in an already-spaced or nested list.
        # Stash the marker so Python-Markdown cannot renumber it.
        for i in range(1, len(lines)):
            pattern = _MARKER if i in code else _WRAPPED_YEAR
            if pattern.match(lines[i]):
                stashed.add(i)
                lines[i] = pattern.sub(lambda m: self.parser.md.htmlStash.store(m[0]), lines[i])
        # After a blank line the parent list is already in the document.
        if len(levels) > 1:
            for i, line in enumerate(lines[1:], 1):
                marker = _MARKER.match(line)
                if marker and len(marker[1]) < base:
                    blocks.insert(1, "\n".join(lines[i:]))
                    lines = lines[:i]
                    break
            padding = " " * (4 * (len(levels) - 1) - base)
            blocks[0] = "\n".join(line if i in stashed else padding + line for i, line in enumerate(lines))
            return False

        # Adjust only marker lines. The normal list processors handle the
        # resulting block, recursing for deeper children and continuations.
        child = None
        for i, line in enumerate(lines):
            marker = _MARKER.match(line)
            if not marker:
                continue
            indent = len(marker[1]) - base
            if indent < 2:
                child = None
            elif indent in (2, 3):
                child = indent
            if child:
                lines[i] = " " * (4 - child) + line
        blocks[0] = "\n".join(lines)
        return False
