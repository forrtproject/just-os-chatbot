"""Let a list interrupt an introductory paragraph in a chat answer."""

import re
from collections import Counter

from markdown.blockprocessors import BlockProcessor

_ITEM = re.compile(r" *([*+-]|[12]\.) +(?=\S)")
_WRAPPED_YEAR = re.compile(r"^ *\d{4}\.(?= +\S)")
_HEADING = re.compile(r"(\*\*|__|\*|_)(?:(?!\1).)+\1")
_NUMBERED_HEADING = re.compile(r"[^\W\d_]+\s+\d+")
_NUMBER = r"[+−-]?(?:\d+(?:\.\d+)?|\.\d+)"
_SCALAR = rf"(?:{_NUMBER}|[+−-]?[a-zA-Z])"
_BINARY = r"\s*[-+*/=−]\s*"
_TERM = rf"(?:{_SCALAR}|\({_SCALAR}(?:{_BINARY}{_SCALAR})*\))"
_OPERAND = re.compile(rf"(?<!\w){_TERM}[,.;]?$")
# Only classify the line here. Keep the writer's markers, saved numbers and
# temporary citation tags intact for the reference processor.
_SOURCE = r"(?:\[(?:cite: *)?\d+(?:[,;] *(?:cite: *)?\d+)*\]|\ue002\d+\ue003)"
_PUNCTUATION = r"[,.;:!?。！？：]?"
_CITATION = rf"(?:\s*{_SOURCE}{_PUNCTUATION})"
_CALCULATION = re.compile(rf"{_TERM}(?:{_BINARY}{_TERM})*{_PUNCTUATION}{_CITATION}*(?:[,;]\s.*)?")
_CITED_NUMBER = re.compile(rf"{_NUMBER}{_PUNCTUATION}{_CITATION}+")
_SOURCE_MARKER = re.compile(rf"(?<!\\){_SOURCE}(?!\()")
_VALUE = re.compile(r"[.,]?\d")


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


def _confirms_list(previous, marker):
    if not marker:
        return False
    extra = marker.start(1) - previous.start(1)
    if extra == 0:
        return marker[1] == previous[1] or (previous[1] == "1." and marker[1] == "2.")
    return 2 <= extra <= 4


def _following_marker(blocks, *, skip_code=True):
    # A new four-space block may be code. Only look past it for an
    # unindented sibling or a child with less than four leading spaces.
    # For a pair of cited values the next nonblank line must be adjacent.
    for i in range(1, len(blocks)):
        for line in blocks[i].splitlines():
            if line.strip() and not (skip_code and line.startswith("    ")):
                return _ITEM.match(line)
    return None


def _has_source(text):
    # A bracketed number in a code example is literal.
    return _SOURCE_MARKER.search(re.sub(r"(`+).*?\1", "code", text))


def _cited_pair(blocks, lines, i, marker, intro, item) -> bool:
    """Two independently cited items can distinguish a list from arithmetic."""
    if not _has_source(item):
        return False
    following = _ITEM.match(lines[i + 1]) if i + 1 < len(lines) else _following_marker(blocks, skip_code=False)
    if not following or following[1] != marker[1] or following.start(1) != marker.start(1):
        return False
    sibling = following.string[following.end():].strip()
    if not _has_source(sibling):
        return False
    # Under "Round 2" either item can be an equation. After prose such
    # as "The product is 2", keep arithmetic operators in the paragraph.
    if _NUMBERED_HEADING.fullmatch(intro):
        return True
    return bool(_CITED_NUMBER.fullmatch(item)
                and (_CITED_NUMBER.fullmatch(sibling) or not _CALCULATION.fullmatch(sibling)))


def _list_start(blocks, lines):
    code = set(_code_lines(blocks[0], lines))
    first = None
    for i in range(1, len(lines)):
        intro = lines[i - 1].strip()
        marker = _ITEM.match(lines[i])
        if i in code:
            continue
        if not marker:
            # A new sentence or heading between two signed measurements
            # ends the first one. Only indented text can continue its item.
            if first is not None:
                _, previous, signed = first
                if signed and not lines[i].startswith(" " * previous.end(1)):
                    first = None
            continue

        # A sibling or a nested item can confirm that a wrapped number
        # starts a list, even when there is no introductory colon.
        if first is not None:
            start, previous, _ = first
            if _confirms_list(previous, marker):
                return start
            if marker.start(1) > previous.start(1):
                continue
            first = None
        # Only 1. can start an ordered list inside a paragraph.
        if marker.start(1) > 3 or marker[1] == "2.":
            continue
        # After unfinished prose a lone + or - can be the sign of a
        # measurement, even after a colon. Wait for a sibling or child.
        item = lines[i][marker.end():].strip()
        signed = (marker[1] in "+-" and _VALUE.match(item)
                  and not intro.endswith((".", "?", "!", "。", "？", "！", "]"))
                  and not re.search(r"\b\d{4}$", intro))
        if _HEADING.fullmatch(intro.rstrip(":：")) or (not signed and intro.endswith((":", "："))):
            return i
        # Exclude wrapped calculations before a later bullet can confirm
        # the operator as a list marker. Allow a prose aside after a comma
        # or semicolon, but keep the comma in a number like 1,000.
        if marker[1] in "*+-" and not intro.endswith(".") and _OPERAND.search(intro) and _CALCULATION.fullmatch(item):
            if _cited_pair(blocks, lines, i, marker, intro, item):
                return i
            continue
        first = i, marker, signed
    if first is not None:
        start, marker, signed = first
        # A blank line ends the block, but the list may continue in the next.
        if (signed or marker[1] == "1.") and _confirms_list(marker, _following_marker(blocks)):
            return start
        if signed:
            return None
        intro = lines[start - 1].strip()
        item = lines[start][marker.end():].strip()
        # A single bullet is enough after prose. Keep a wrapped operand
        # or a change of marker in an ambiguous paragraph as written.
        if marker[1] in "*+-" and not _ITEM.match(intro) and not _OPERAND.fullmatch(item):
            return start
    return None


class AnswerListProcessor(BlockProcessor):
    """Split only the paragraph/list boundary. Markdown parses the list, including nesting."""

    def test(self, parent, block):
        return "\n" in block

    def run(self, parent, blocks):
        lines = blocks[0].split("\n")
        start = _list_start(blocks, lines)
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
        if base >= 4 and (not levels or base - levels[-1] > 4):
            return False  # indented code

        # Record every marker in source columns, including the last child
        # before a blank line. Normalize only the input to Python-Markdown.
        code = set(_code_lines(blocks[0], lines))
        padding = ""
        loose_child = False
        for i, line in enumerate(lines):
            if i:
                # Keep literal code markers and wrapped years out of the list parser.
                literal = _MARKER if i in code else _WRAPPED_YEAR
                if literal.match(line):
                    lines[i] = literal.sub(lambda m: self.parser.md.htmlStash.store(m[0]), line)
                    continue

            marker = _MARKER.match(line)
            if not marker:
                lines[i] = padding + line
                continue
            indent = len(marker[1])
            if loose_child and indent < base:
                # A loose child block ends when the parent list resumes.
                blocks.insert(1, "\n".join(lines[i:]))
                lines = lines[:i]
                break
            while levels and indent < levels[-1]:
                levels.pop()
            if levels and indent - levels[-1] > 4:
                continue  # preserve a deeply indented continuation
            if not levels or indent - levels[-1] >= 2:
                levels.append(indent)
            depth = len(levels) - 1
            if not i and depth:
                loose_child = True
                padding = " " * (4 * depth - base)
            lines[i] = " " * (4 * depth) + line[indent:]
        blocks[0] = "\n".join(lines)
        return False
