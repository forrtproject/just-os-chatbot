"""Associate numbered citations with local claims in Markdown answers."""

import re
from typing import Iterator


ABBREVIATION = re.compile(r"(?:\bet al|\be\.g|\bi\.e|\b[A-Z])\.$")
# Allow "version A. [0]" but keep "Smith, A. B. [0]" and "U.S. [0]" with their prose.
CITED_LABEL = re.compile(r"(?:^|(?<![.,])\s)[A-Z]\.$")
REFERENCE_MARKER = re.compile(r"\[(\d+)\](?!\()")
# Keep a complete marker list together, including within parentheses and quotes.
SEPARATOR = r"[,，،;；؛]"
REFERENCE_GROUP = re.compile(
    rf"{REFERENCE_MARKER.pattern}(?:\s*(?:(?:{SEPARATOR}|[、–-])\s*)?(?:(?:and|or)\s+)?{REFERENCE_MARKER.pattern})*", re.I
)
MARKER_PAIR = re.compile(rf"\s*\[\d+\](?P<gap>\s*(?P<sep>{SEPARATOR})\s*)\[\d+\]")
LIST_PREFIX = re.compile(r"^(?:[-*+]|\d{1,9}[.)])\s+")
# Only a closing guillemet conventionally has a space before it. A space
# before an opening quote belongs to the next sentence.
CLOSERS = r"""(?:["'”’“‘»›」』》】）)]| [»›])*"""
CLAIM_END = re.compile(
    rf"(?:[。！？؟।]|[.!?](?={CLOSERS}(?:\s|\[|$))){CLOSERS}(?P<after>\s*{REFERENCE_GROUP.pattern})?", re.I
)
TABLE_RULE = re.compile(r"\|?\s*:?-+:?\s*(?:\|\s*:?-+:?\s*)+\|?")
CELL_BREAK = re.compile(r"(?<!\\)\|")
TRAILING_SOURCES = re.compile(rf"\s\|\s*({REFERENCE_GROUP.pattern})\s*\|?$", re.I)
EMPHASIS = re.compile(r"(?<![\w\\])(\*{1,3}|_{1,3})(?=\S)(.+?)(?<=\S)\1(?!\w)")
WORD = re.compile(r"[^\W\d_]+")
CONTRAST = re.compile(r"[,，،]?\s*\b(?:whereas|while|but|although|yet|compared (?:with|to)|versus)\b", re.I)
COORDINATION = re.compile(r"(?:[,，،]|^)\s*(?:and|or)\b", re.I)
ATTRIBUTION = re.compile(r"\s*(?:according to|as cited in|in|by|from|per)(?:\s+[^,，،;；؛\s]+){0,4}\s*", re.I)


def _table_cell(cell: str) -> str:
    """Allow punctuation around a source column without stripping it from prose."""
    markers = cell.strip(" \t().,;:!?（）。，；：！？؛،؟")
    return markers if REFERENCE_GROUP.fullmatch(markers) else cell.strip()


def _table_claims(line: str) -> Iterator[str]:
    cells = [_table_cell(cell.replace(r"\|", "|")) for cell in CELL_BREAK.split(line) if cell.strip()]
    # A single group can cite the whole row, including a subject or translated term.
    if len(REFERENCE_GROUP.findall(line)) == 1:
        yield " ".join(cells)
        return
    # A source column cites its neighbour. A leading source column supplies
    # markers for the cell to its right instead of the one to its left.
    leading = cells and REFERENCE_GROUP.fullmatch(cells[0])
    claims = []
    for cell in reversed(cells) if leading else cells:
        if claims and REFERENCE_GROUP.fullmatch(cell):
            claims[-1] += " " + cell
        else:
            claims.append(cell)
    yield from reversed(claims) if leading else claims


def _claim_blocks(answer: str) -> Iterator[str]:
    """Keep prose wraps together, but separate paragraphs, list items and table cells."""
    lines = answer.splitlines()
    prose = []
    in_table = False
    next_item = None
    for i, raw in enumerate(lines):
        # Treat inline code as literal content, including pipes inside cells.
        line = re.sub(r"(`+).*?\1", lambda m: m[0].replace("|", r"\|").replace("[", " "), raw)
        line = " ".join(line.split())
        # Rendered rows are framed with pipes. Unframed Markdown tables need
        # a header separator. A vertical bar alone can be part of ordinary prose.
        rule = TABLE_RULE.fullmatch(line)
        if not CELL_BREAK.search(line):
            in_table = False
        elif rule or (i + 1 < len(lines) and TABLE_RULE.fullmatch(lines[i + 1].strip())):
            in_table = True
        row = in_table or (line.startswith("|") and line.endswith("|") and not line.endswith(r"\|"))
        # Within unfinished prose a leading value can finish the preceding
        # sentence. Keep actual list sequences even if items omit punctuation.
        item = LIST_PREFIX.match(line)
        if item and prose and not prose[-1].endswith((".", "?", "!", ":", "。", "！", "？", "：", "]")):
            if not next_item or item[0].strip() not in {next_item, "1.", "1)"}:
                item = None
        if prose and (not line or row or item):
            yield " ".join(prose)
            prose = []
        if not line or row:
            next_item = None
        if item:
            marker = item[0].strip()
            next_item = str(int(marker[:-1]) + 1) + marker[-1] if marker[0].isdigit() else marker
            line = line[item.end():]
        line = EMPHASIS.sub(r"\2", line)
        if row:
            if not rule:
                yield from _table_claims(line)
        elif line:
            # Some bullets end with a dedicated source field ("claim. | [0]").
            prose.append(TRAILING_SOURCES.sub(r" \1", line).replace(r"\|", "|"))
    if prose:
        yield " ".join(prose)


def _mixed_pair(markers: str, tail: str, *, after_period: bool = False) -> re.Match | None:
    """A semicolon or fresh capitalised clause can separate trailing and leading markers."""
    pair = MARKER_PAIR.fullmatch(markers)
    tail = tail.lstrip()
    if not pair or not tail[:1].isalpha() or CONTRAST.match(tail) or COORDINATION.match(tail):
        return None
    # Keep "The students [0], [1] took part" and "Claim. [0], [1] Next claim" joint.
    if pair["sep"] in ",，،" and (after_period or tail[0].islower()):
        return None
    return pair


def _claim_ends(block: str, start: int = 0) -> Iterator[re.Match]:
    """Skip abbreviations both when splitting a block and when looking ahead."""
    for end in CLAIM_END.finditer(block, start):
        period = end.start() + 1
        if ABBREVIATION.search(block, start, period) and not (end["after"] and CITED_LABEL.search(block, start, period)):
            continue
        yield end
        start = end.end()


def _answer_sentences(answer: str) -> Iterator[str]:
    """Keep trailing citation groups with their sentence, including after closing quotes."""
    for block in _claim_blocks(answer):
        start = 0
        for end in _claim_ends(block):
            stop = end.end()
            # If the first sentence is already cited, a group introducing more
            # prose belongs to the next sentence ("[0] A. [1] B.").
            if end["after"]:
                if REFERENCE_MARKER.search(block, start, end.start()) and WORD.search(block, stop):
                    stop = end.start("after")
                elif pair := _mixed_pair(end["after"], block[stop:], after_period=True):
                    # Keep the pair joint if the next sentence has its own source.
                    following = next(_claim_ends(block, stop), None)
                    limit = following.end() if following else len(block)
                    if not REFERENCE_MARKER.search(block, stop, limit):
                        yield block[start:end.start("after") + pair.start("gap")]
                        start = end.start("after") + pair.end("gap")
                        continue
            yield block[start:stop]
            start = stop
        if start < len(block):
            yield block[start:]


def _local_groups(sentence: str) -> Iterator[re.Match]:
    """Distinguish 'A [0], [1] B' from a leading, trailing or parenthesised list."""
    for group in REFERENCE_GROUP.finditer(sentence):
        if _mixed_pair(group[0], sentence[group.end():]) and WORD.search(sentence, 0, group.start()):
            yield from REFERENCE_MARKER.finditer(sentence, group.start(), group.end())
        else:
            yield group


def _clause_break(gap: str, prefix: str):
    """Prefer explicit separators over a comma following a source attribution."""
    boundary = (re.search(r"[;；؛]", gap) or CONTRAST.search(gap)
                or COORDINATION.search(gap) or re.search(r"\s[—–]\s", gap))
    if boundary:
        return boundary
    # A comma after an author name or introductory attribution can introduce
    # the finding. Word counts cannot distinguish names from short or CJK prose.
    if gap.strip() in {",", "，", "،"}:
        return re.search(SEPARATOR, gap)
    if not prefix.strip() or prefix.istitle() or prefix.rstrip().endswith("et al.") or ATTRIBUTION.fullmatch(prefix):
        return None
    return re.match(r"\s*[,，،]", gap)


def _cited_clauses(sentence: str) -> Iterator[str]:
    """Either side of a boundary can have a leading or a trailing reference."""
    start = 0
    groups = list(_local_groups(sentence))
    for previous, group in zip(groups, groups[1:]):
        gap = sentence[previous.end():group.start()]
        boundary = _clause_break(gap, sentence[start:previous.start()])
        if boundary:
            yield sentence[start:previous.end() + boundary.start()]
            start = previous.end() + boundary.end()
    if groups:
        yield sentence[start:]


def cited_clauses(answer: str) -> Iterator[str]:
    """Keep markers for downstream consumers, omitting ambiguous multi-claim spans."""
    for sentence in _answer_sentences(answer):
        for clause in _cited_clauses(sentence):
            # Repeating one source before and after its claim is unambiguous.
            if len(REFERENCE_GROUP.findall(clause)) > 1 and len(set(REFERENCE_MARKER.findall(clause))) > 1:
                continue
            if WORD.search(clause):
                yield clause.strip()


def cited_claims(answer: str) -> Iterator[tuple[str, list[int]]]:
    """Yield each locally cited claim and its reference numbers, excluding Markdown links."""
    for clause in cited_clauses(answer):
        refs = {int(n) for n in REFERENCE_MARKER.findall(clause)}
        claim = REFERENCE_GROUP.sub("", clause).strip()
        if claim:
            yield claim, sorted(refs)
