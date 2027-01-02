"""Associate numbered citations with local claims in Markdown answers."""

import re
from typing import Iterable, Iterator

from just_os.citation_prose import rendered_prose
from just_os.inline_code import INLINE_CODE
from just_os.inline_math import mask_math_bars
from just_os.list_values import (
    BINARY, CALCULATION, NUMBERED_HEADING, OPEN_EXPRESSION, OPERAND, PUNCTUATION, SCALAR, SEPARATOR, TERM,
    parallel_values, source_group,
)
from just_os.markdown_fences import FENCE, normalize_fences


ABBREVIATION = re.compile(r"(?:\bet al|\be\.g|\bi\.e|\b[A-Z])\.$")
INLINE_ABBREVIATION = re.compile(r"\b(?:vs|cf|Dr|Prof|Mr|Mrs|Ms|Figs?|Eqs?|Refs?|Vols?|pp?|approx|ca)\.$", re.I)
NUMBER_LABEL = re.compile(r"\b(?:(?P<name>[^\W\d_][\w-]*)\s+)?(?P<label>nos?)\.$", re.I)
REPLY_PREFIX = re.compile(
    r"or|is|was|are|were|be|been|remain(?:s|ed)?|say|says|said|answered|replied|reported|respond(?:s|ed)?", re.I
)
CLOSING_MARK = r"""["'”’“‘»›«‹」』》】）)\]}]"""
LABEL_BOUNDARY = re.compile(rf"""\s*(?:$|[\[,.;:!?，。；：！？])| [»›]|(?!["'’“‘«‹]\w){CLOSING_MARK}""")
LABEL_CONNECTOR = re.compile(r"(?:in|on|at|of|for|to|by|from|with|as|under|during|before|after|and|or|is|was|has|had)\b")
IDENTIFIER = re.compile(r"(?P<code>[A-Za-z]+[-/]?\d\w*)|[A-Z]+\b")
# Allow "version A. [0]" and "No. A. [0]" but keep "Smith, A. B. [0]" and "U.S. [0]" with their prose.
CITED_LABEL = re.compile(r"(?:^|(?<![.,])\s|\b(?i:nos?)\.\s+)[A-Z]\.$")
REFERENCE_MARKER = re.compile(r"(?<!\\)\[(\d+)\](?!\()")
# Keep a complete marker list together, including within parentheses and quotes.
REFERENCE_GROUP = re.compile(source_group(REFERENCE_MARKER.pattern))
MARKER_PAIR = re.compile(rf"\s*\[\d+\](?P<gap>\s*(?P<sep>{SEPARATOR})\s*)\[\d+\]")
QUOTE = re.compile(r"^\s*>(?:\s*>)* ?")
COMPARISON = re.compile(r"\s*>\s*(?!\d{1,9}\.\s)(?:[+−-]?[.,]?\d|=)")
# A quotation, unlike a comparison, can follow a heading, a colon or a full stop.
INTRODUCTION = re.compile(rf".*[.!?:;。！？：；]{CLOSING_MARK}*(?:\s*\[[^\]]*\])*[\s*_]*$")
LIST_PREFIX = re.compile(r"^(?:[-*+]|\d{1,9}[.)])\s+")
HEADING = re.compile(r"#{1,6}\s+.+|(\*\*|__|\*|_)(?:(?!\1).)+\1")
EXPRESSION_END = re.compile(rf"(?<!\w){TERM}{BINARY}{TERM}\s*$")
CONTINUATION = re.compile(rf"(?:{BINARY}{TERM})+{PUNCTUATION}\s*")
COEFFICIENT = r"[+−-]?(?:\d+(?:[.,]\d+)?|[.,]\d+)"
COEFFICIENT_START = re.compile(rf"\s*{COEFFICIENT}")
VALUE = rf"{COEFFICIENT}\s*%?{PUNCTUATION}"
CITED_NUMBER = re.compile(
    rf"{VALUE}\s*{REFERENCE_GROUP.pattern}{PUNCTUATION}|{REFERENCE_GROUP.pattern}\s*{VALUE}", re.I
)
# Only a closing guillemet conventionally has a space before it. A space
# before an opening quote belongs to the next sentence.
CLOSERS = rf"(?:{CLOSING_MARK}| [»›])*"
CLAIM_END = re.compile(
    rf"(?:[。！？؟।]|[.!?](?={CLOSERS}(?:\s|\[|$))){CLOSERS}(?P<after>\s*{REFERENCE_GROUP.pattern})?", re.I
)
# A source can introduce a list, symbols or code that was removed, as in "[1]:".
# French puts a space before the closing mark in "« Claim [0]. [1] »".
LEADS_ON = re.compile(rf"\s+(?![»›]{CLOSING_MARK}*(?:\s|$|[.!?,;:]))\S|(?!{CLOSING_MARK})[^\s.!?。！？؟।]")
STOPS = r"[.!?。！？؟।]"
CLOSER = rf"(?:[)\]}}）」』》】]|(?:{CLOSING_MARK}|[ \u00a0\u202f][»›])(?={CLOSING_MARK}*(?:\s|$|{STOPS}|[,;:])))"
# Sources after the last sentence, as in "Claim [0]. [1]. [2].", have no other claim.
REMAINING_SOURCES = re.compile(
    rf"(?:{CLOSER}*{STOPS}?\s*{REFERENCE_GROUP.pattern})+{CLOSER}*{STOPS}?{CLOSER}*\s*", re.I
)
# A source followed by a closing mark, a full stop or nothing cannot introduce the
# next claim: "(Claim [0]. [1]) Next." or "Claim [0]. [1]. [2]. Next."
SENTENCE_TAIL = re.compile(
    rf"(?P<kept>{CLOSER}*(?:{STOPS}{CLOSER}*\s*{REFERENCE_GROUP.pattern}(?={CLOSER}|{STOPS}|$){CLOSER}*)*)"
    rf"(?:{STOPS}{CLOSER}*|(?<!\])[,;])?", re.I
)
TABLE_RULE = re.compile(r"\|?\s*:?-+:?\s*(?:\|\s*:?-+:?\s*)+\|?|\|\s*:?-+:?\s*\|")
# A line such as "```x[0]``` [1]." starts with inline code, not with a block.
FENCE_START = re.compile(r"^ {0,3}(`{3,}(?![^\n]*`)|~{3,})")
HTML_CODE = re.compile(r"<(?:code|pre)\b", re.I)
TABLE_CODE = re.compile(FENCE + "|" + INLINE_CODE.pattern, re.M)
CELL_BREAK = re.compile(r"(?<!\\)\|")
PAIRED_BARS = r"\|(?=[^\s|])[^|]+(?<!\s)\|"
ABSOLUTE_VALUE = re.compile(
    rf"""(?:^|[\s"'‘“„«‹「『=<>≤≥≠+−:–-]){PAIRED_BARS}(?!\w)"""
    rf"|(?<=\s){COEFFICIENT}{PAIRED_BARS}\s*[=<>≤≥≠]"
    # At line start, require an expression and a scalar comparison. A topic
    # or percentage can occupy a compact table cell (2024|Open data|> 5%).
    rf"|^{COEFFICIENT}\|{TERM}(?:{BINARY}{TERM})*\|\s*(?:[<>]=?|[=≤≥≠])\s*{SCALAR}(?![\w%]|\.\d)"
    rf"(?!.*{CELL_BREAK.pattern})"  # A further column, e.g. 100|p|< 0.05|Significant.
)
# Asterisks can touch CJK prose. Underscores inside Unicode identifiers
# are literal, just as they are in the Markdown renderer.
EMPHASIS = (
    re.compile(r"(?<![\\*\d])(\*{2,3})(?=[^\s*])(.+?)(?<=[^\s*])\1(?![\d*])"),
    re.compile(r"(?<![a-zA-Z0-9_\\*])(\*)(?=[^\s*])(.+?)(?<=[^\s*])\1(?![a-zA-Z0-9_*])"),
    re.compile(r"(?<![\w\\])(_{1,3})(?=[^\s_])(.+?)(?<=[^\s_])\1(?!\w)"),
)
WORD = re.compile(r"[^\W\d_]+")
CONTRAST = re.compile(r"[,，،]?\s*\b(?:whereas|while|but|although|yet|however|nevertheless|nonetheless|conversely|compared (?:with|to)|versus)\b", re.I)
# A verb after the conjunction starts a clause of its own. The list is short on
# purpose: an unrecognised verb keeps a statement joint, which is the safe side.
# Participles also describe nouns ("improved code", "studies published in journals"),
# so they need an object, or an author and no preposition after them.
PARTICIPLE = r"(?:found|reported|suggested|argued|increased|reduced|improved|described|explained|provided|used)"
OWN_VERB = re.compile(
    r"\b(?:is|are|was|were|be|has|have|had|do|does|did|can|could|may|might|must|will|would|should|cannot"
    r"|shows|showed|suggests|argues|increases(?= (?:the|an?)\b)|reduces|improves|describes|explains|provides)\b"
    r"|\b(?:they|we)\s+(?:\w+ed|found)\b"
    rf"|(?:\bal\.\s+\w+ed|(?:\bal\.|\b(?:authors|researchers|studies|[A-Z][\w’'-]+))\s+{PARTICIPLE})\b"
    r"(?!\s*(?:$|[.,;:()]|(?:in|on|at|by|for|from|with|to|as|under|across|during|through|via|and|or|here|there)\b))"
    rf"|\b{PARTICIPLE}\s+(?:that|the|an?|no|how|whether|this|these|their|its|it)\b"
)
# The verb in "code that is documented" or "tools to be shared" belongs to the noun.
SUBORDINATE = re.compile(
    r"\w\W+that\b|\b(?:which|who|whose|whom|what|where|when|why|how|whether|because|if)\b|\bto\s+$", re.I
)
COORDINATION = re.compile(r"(?:[,，،]|^)\s*(?:and|or)\b", re.I)
ATTRIBUTION = re.compile(r"\s*(?:according to|as cited in|in|by|from|per)(?:\s+[^,，،;；؛\s]+){0,4}\s*", re.I)


def unquoted(lines: Iterable[str]) -> Iterator[str]:
    """Strip quotation marks, but keep a wrapped comparison such as "scores\\n> 10"."""
    previous = ""
    for line in lines:
        wrapped = COMPARISON.match(line) and previous.strip() and not (
            QUOTE.match(previous) or HEADING.fullmatch(previous.strip())
            # "1)" numbers a list unless it closes a bracket, as in "(scores\n> 10)".
            or (re.match(r"\s*>\s*\d{1,9}\)\s", line) and previous.count("(") <= previous.count(")")) or (
                INTRODUCTION.match(previous) and not ABBREVIATION.search(previous.rstrip())
                and not INLINE_ABBREVIATION.search(previous.rstrip())))
        yield line if wrapped else QUOTE.sub("", line)
        previous = line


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


def _table_width(line: str) -> int:
    """Count unescaped column separators, excluding optional outer pipes."""
    framed = line.startswith("|") and line.endswith("|")
    if not framed and not TABLE_RULE.fullmatch(line) and ABSOLUTE_VALUE.search(line):
        return 0  # absolute values such as |x - y|, including adjacent operators
    line = line.removeprefix("|")
    if not line.endswith(r"\|"):
        line = line.removesuffix("|")
    cells = CELL_BREAK.split(line)
    # A bar inside a parenthesised expression would cut across its delimiters.
    if not framed and any(cell.count("(") > cell.count(")") for cell in cells[:-1]):
        return 0
    return len(cells)


def _table_lines(markdown: str, *, mask_code: bool = True) -> Iterator[tuple[str, bool]]:
    """An unframed table needs a header rule and a consistent column count."""
    # Count columns on a copy with mathematical bars masked, including
    # multi-line displays. Return the original text, with any bar that
    # belongs to a formula inside a table cell escaped.
    lines = markdown.splitlines(keepends=True)
    if mask_code and "|" in markdown:
        # A literal dollar in an example cannot open a formula in a later
        # paragraph. Preserve line breaks so layout still indexes raw lines.
        markdown = TABLE_CODE.sub(lambda m: re.sub(r"[^\s]", "x", m[0]), markdown)
    layout = mask_math_bars(markdown).splitlines()
    width = 0
    fence = None
    for i, raw in enumerate(lines):
        line = QUOTE.sub("", layout[i]).strip()
        marker = FENCE_START.match(raw)
        if fence or marker:
            if not fence:
                if width:
                    yield "\n", False
                fence = marker[1]
            elif marker and raw.strip() == marker[1] and marker[1].startswith(fence):
                fence = None
            width = 0
            yield raw, False
            continue
        # Outer pipes mark a row even when a trailing cell was omitted.
        framed = line.startswith("|") and line.endswith("|") and not line.endswith(r"\|")
        # Every row of a table with one column needs its outer bars.
        if width and not framed and (width == 1 or _table_width(line) != width):
            if line:
                quote = QUOTE.match(raw)
                yield (quote[0].rstrip() if quote else "") + "\n", False
            width = 0
        if not width and "|" in line and i + 1 < len(lines):
            rule = QUOTE.sub("", layout[i + 1]).strip()
            if TABLE_RULE.fullmatch(rule):
                columns = _table_width(rule)
                if columns == _table_width(line):
                    width = columns
        if width and "|" in raw:
            # The renderer splits cells before it reads formulas. Escape the
            # bars that were masked above, leaving code (masked as x) alone.
            raw = CELL_BREAK.sub(lambda bar: r"\|" if layout[i][bar.start()] == " " else "|", raw)
        yield raw, bool(width) or framed


def separate_tables(markdown: str) -> str:
    """Keep tables from swallowing following prose or splitting formulas during rendering."""
    return "".join(line for line, _ in _table_lines(markdown))


def _next_marker(marker: str) -> str:
    return str(int(marker[:-1]) + 1) + marker[-1] if marker[0].isdigit() else marker


def _cited_sibling(lines, i: int, indent: int, marker: str, first: str, prose: list[str]) -> bool:
    """A second cited bullet confirms a list after an intro such as 'Round 2'."""
    if not REFERENCE_MARKER.search(first):
        return False
    for j in range(i + 1, len(lines)):
        raw, row = lines[j]
        if not raw.strip():
            continue
        line = raw.lstrip()
        item = LIST_PREFIX.match(line)
        if row or len(raw) - len(line) != indent or not item or item[0].strip() != marker:
            return False
        tail = line[item.end():].strip()
        if not REFERENCE_MARKER.search(tail):
            return False
        # A numbered heading can introduce equations in either order. After
        # prose such as "The product is 2", a further factor can extend it.
        if len(prose) == 1 and NUMBERED_HEADING.fullmatch(prose[0]):
            return True
        return parallel_values(first, tail)
    return False


def _numeric_bullet(lines, i: int, indent: int, marker: str) -> bool:
    """A heading, sibling or child distinguishes a bullet from a wrapped sign."""
    intro = lines[i - 1][0].strip()
    if HEADING.fullmatch(intro.rstrip(":：")) or re.search(r"\b\d{4}$", intro):
        return True
    if marker == "*" and intro.endswith((":", "：")):
        return True
    for j in range(i + 1, len(lines)):
        raw, row = lines[j]
        if row:
            break
        if not raw.strip():
            continue
        extra = len(raw) - len(raw.lstrip()) - indent
        following = LIST_PREFIX.match(raw.lstrip())
        if following:
            return 2 <= extra <= 4 or (extra == 0 and following[0].strip() == marker)
        # Only indented text can continue the candidate item. A new
        # sentence can introduce another independently signed measurement.
        if extra <= 0 or not lines[j - 1][0].strip():
            break
    return False


def _claim_blocks(answer: str, *, rendered: bool = False) -> Iterator[str]:
    """Keep prose wraps together, but separate paragraphs, list items and table cells."""
    prose = []
    # Nested lists have independent counters. Returning to the parent must
    # not attach its marker to the final child.
    next_items = {}
    wrapped = None
    # In rendered answers any remaining backticks are literal.
    lines = list(_table_lines(answer, mask_code=not rendered))
    lines = list(zip(unquoted(raw for raw, _ in lines), (row for _, row in lines)))
    for i, (raw, row) in enumerate(lines):
        line = " ".join(raw.split())
        for emphasis in EMPHASIS:
            line = emphasis.sub(r"\2", line)
        indent = len(raw) - len(raw.lstrip())
        item = None if row else LIST_PREFIX.match(line)
        # The next operator may change even when a calculation continues.
        # An equals sign or terminal punctuation finishes the expression.
        continuation = (item and wrapped == indent and item[0].strip() in {"*", "+", "-"}
                        and CALCULATION.fullmatch(line[item.end():]))
        if continuation:
            item = None
        wrapped = None
        # Rendered list text can consist solely of a value and its source.
        expected = next_items.get(indent)
        if item and item[0].strip() != expected and CITED_NUMBER.fullmatch(line):
            item = None
        if item and prose and not prose[-1].endswith((".", "?", "!", "。", "！", "？", "]")):
            # A bullet can start after an unpunctuated introduction. A wrapped
            # number or arithmetic operator can also finish the preceding line.
            marker = item[0].strip()
            if marker[0].isdigit():
                following = LIST_PREFIX.match(lines[i + 1][0].strip()) if i + 1 < len(lines) else None
                sequence = (following and following[0].strip() == _next_marker(marker)
                            and WORD.search(following.string, following.end()))
                starts_list = marker in {"1.", "1)"} and WORD.search(line, item.end())
                if not sequence and not starts_list and marker != expected:
                    item = None
            elif marker != expected:
                tail = line[item.end():]
                if (OPERAND.search(prose[-1]) and CALCULATION.fullmatch(tail)
                        and not HEADING.fullmatch(lines[i - 1][0].strip().rstrip(":："))
                        and not _cited_sibling(lines, i, indent, marker, tail, prose)):
                    continuation = True
                    item = None
                elif re.match(r"[.,]?\d", tail) and not _numeric_bullet(lines, i, indent, marker):
                    item = None
        if continuation and "=" not in line and OPEN_EXPRESSION.fullmatch(line.partition(" ")[2]):
            wrapped = indent
        # Plain-text lists can lose their bullets when rendered. Separate
        # independently cited lines, but keep a wrapped marker with its claim.
        cited_line = (prose and re.search(r"\[\d+\]$", prose[-1]) and WORD.match(line)
                      and not line[0].islower() and REFERENCE_MARKER.search(line))
        numeric_pair = prose and CITED_NUMBER.fullmatch(prose[-1]) and CITED_NUMBER.fullmatch(line)
        if prose and (not line or row or item or cited_line or numeric_pair):
            yield " ".join(prose)
            prose = []
        if row:
            next_items.clear()
        elif item or (line and not prose):
            # A fresh paragraph ends the list at this level. A sibling can
            # still follow a blank line, and a child keeps its parent counter.
            next_items = {level: value for level, value in next_items.items() if level < indent}
        if item:
            next_items[indent] = _next_marker(item[0].strip())
            line = line[item.end():]
        if row:
            if not TABLE_RULE.fullmatch(line):
                yield from _table_claims(line)
        elif line:
            # Some bullets end with a dedicated source field ("claim. | [0]").
            claim, delimiter, field = line.removesuffix("|").rpartition(" |")
            if delimiter and REFERENCE_GROUP.fullmatch(markers := _table_cell(field)):
                line = f"{claim} {markers}"
            prose.append(line.replace(r"\|", "|"))
    if prose:
        yield " ".join(prose)


def _mixed_pair(markers: str, tail: str, *, after_period: bool = False) -> re.Match | None:
    """A semicolon or fresh capitalised clause can separate trailing and leading markers."""
    pair = MARKER_PAIR.fullmatch(markers)
    tail = tail.lstrip()
    if not pair or not tail[:1].isalpha() or CONTRAST.match(tail) or COORDINATION.match(tail):
        return None
    # Keep "The students [0], [1] took part" and "Claim. [0], [1] Next claim" joint.
    if pair["sep"] in ",，،" and (after_period or not tail[0].isupper()):
        return None
    return pair


def continues_label(label: re.Match, value: str) -> bool:
    """Distinguish study identifiers from a negative reply ending in 'no.'."""
    if value[:1].isdigit():
        return True
    identifier = IDENTIFIER.match(value)
    if not identifier:
        return False
    # An explicit code can follow a verb ("the grant was No. ERC-42").
    number = label["label"]
    if number.lower() == "nos" or (number[0].isupper() and identifier["code"]):
        return True
    # Keep spaces before opening quotes: in 'No. A "replication" failed'
    # the quote introduces the next word rather than closing a label.
    tail = value[identifier.end():]
    name = label["name"]
    if number == "no" and not name and label.string[:label.start()].rstrip().endswith((":", "：")):
        return False  # An explicit reply, as in "reported: no. ML [1] failed."
    # Preserve standalone letters and Roman numerals as identifiers.
    if len(identifier[0]) > 1 and not identifier["code"] and not re.fullmatch(r"[IVXLCDM]+", identifier[0]):
        cited = REFERENCE_GROUP.match(tail.lstrip())
        if cited and WORD.match(cited.string[cited.end():].lstrip()):
            return False
    boundary = bool(LABEL_BOUNDARY.match(tail))
    if name and REPLY_PREFIX.fullmatch(name):
        # "The answer is no. OSF [1] ..." starts a separately cited sentence.
        return number[0].isupper() and boundary
    if not name or boundary:
        return boundary  # "No. IV [0]" versus "No. IV estimates changed".
    # A capitalised first word alone also occurs in "Probably no. A replication ...".
    return number[0].isupper() or bool(LABEL_CONNECTOR.match(tail.lstrip()))


def _claim_ends(block: str, start: int = 0) -> Iterator[re.Match]:
    """Skip abbreviations both when splitting a block and when looking ahead."""
    for end in CLAIM_END.finditer(block, start):
        period = end.start() + 1
        if not end["after"] and INLINE_ABBREVIATION.search(block, start, period):
            continue
        label = NUMBER_LABEL.search(block, start, period)
        if label and continues_label(label, block[period:].lstrip()):
            continue
        if ABBREVIATION.search(block, start, period) and not (end["after"] and CITED_LABEL.search(block, start, period)):
            continue
        yield end
        start = end.end()


def _answer_sentences(answer: str, *, rendered: bool = False) -> Iterator[str]:
    """Keep trailing citation groups with their sentence, including after closing quotes."""
    for block in _claim_blocks(answer, rendered=rendered):
        start = 0
        for end in _claim_ends(block):
            if end.start() < start:
                continue  # Already read as the tail of the previous sentence.
            stop = resume = end.end()
            # If the first sentence is already cited, a group introducing more
            # prose belongs to the next sentence ("[0] A. [1] B.").
            if end["after"]:
                if REFERENCE_MARKER.search(block, start, end.start()) and (
                        COEFFICIENT_START.match(block, stop) or LEADS_ON.match(block, stop)):
                    stop = resume = end.start("after")
                elif pair := _mixed_pair(end["after"], block[stop:], after_period=True):
                    # Keep the pair joint if the next sentence has its own source.
                    following = next(_claim_ends(block, stop), None)
                    limit = following.end() if following else len(block)
                    if not REFERENCE_MARKER.search(block, stop, limit):
                        yield block[start:end.start("after") + pair.start("gap")]
                        start = end.start("after") + pair.end("gap")
                        continue
                else:
                    tail = SENTENCE_TAIL.match(block, stop)
                    stop, resume = tail.end("kept"), tail.end()
            if REMAINING_SOURCES.fullmatch(block, stop):
                stop = resume = len(block)
            yield block[start:stop]
            start = resume
            if start == len(block):
                break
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


def _own_clause(text: str) -> bool:
    return any(not SUBORDINATE.search(text[:verb.start()]) for verb in OWN_VERB.finditer(text))


def _joint_gaps(sentence: str, groups: list[re.Match], *, strict: bool) -> set[int]:
    """Find sources that share a verb, as in "open data [0] and open code [1] are required".

    Splitting there would attribute the whole statement to the last source. In a
    list ("A [0], B [1], and C [2] reduce bias") the same applies to every item.
    The verb can also come first ("requires both data [0] and code [1]"). Without
    "both" that looks like two short clauses, so only strict mode keeps it joint.
    """
    gaps = [sentence[a.end():b.start()] for a, b in zip(groups, groups[1:])]
    joint = set()
    for i, gap in reversed(list(enumerate(gaps))):
        tail = re.sub(r"^\s*(?:\([^()]*\)|,[^,;.]{1,40},)", "", sentence[groups[i + 1].end():].lstrip("*_)"))
        # A comma can close an insertion, as in "code, which is open [1], are required".
        tail = re.sub(r"^\s*,\s*(?=(?:is|are|was|were|has|have|can|could|may|might|must|will|would|should|do|does)\b)", "", tail)
        phrase = re.fullmatch(r"\s*[,，،]?\s*(?:(?:and|or)\b)?([^;；؛—–]*)", gap, re.I)
        if phrase and WORD.search(phrase[1]) and not CONTRAST.search(gap) and not _own_clause(phrase[1]):
            paired = re.search(r"\b(?:both|either|neither)\b[^.;,]*$", sentence[:groups[i].start()], re.I)
            if strict or (paired and re.match(r"\s*(?:and|or|nor)\b", gap, re.I)):
                joint.add(i)
                continue
        if phrase and _own_clause(phrase[1]):
            continue
        # "A [0] and B [1] and C [2] are required" continues a joint subject.
        chained = i + 1 in joint and re.match(r"\s*(?:and|or)\b", gap, re.I)
        if not chained and (not WORD.match(tail.lstrip()) or CONTRAST.match(tail) or COORDINATION.match(tail)):
            continue
        first = i
        while first and re.match(r"\s*[,，،]", gaps[first - 1]) and not (
                CONTRAST.search(gaps[first - 1]) or COORDINATION.search(gaps[first - 1])):
            first -= 1
        if re.match(r"\s*(?:and|or)\b", gap, re.I) or (first < i and re.match(r"\s*[,，،]\s*(?:and|or)\b", gap, re.I)):
            joint.update(range(first, i + 1))
    return joint


def _cited_clauses(sentence: str, *, strict: bool = False) -> Iterator[str]:
    """Either side of a boundary can have a leading or a trailing reference."""
    start = 0
    groups = list(_local_groups(sentence))
    joint = _joint_gaps(sentence, groups, strict=strict)
    for i, (previous, group) in enumerate(zip(groups, groups[1:])):
        gap = sentence[previous.end():group.start()]
        boundary = None if i in joint else _clause_break(gap, sentence[start:previous.start()])
        if boundary:
            yield sentence[start:previous.end() + boundary.start()]
            start = previous.end() + boundary.end()
    if groups:
        yield sentence[start:]


def _mask_code(answer: str) -> tuple[str, bool]:
    """Return the protected answer and whether it was rendered."""
    # A tick on a later line may close a span or belong to a different
    # heading or list item. Only the Markdown renderer knows which.
    # An unclosed fence or one in a quotation is a block too.
    if HTML_CODE.search(answer) or any(FENCE_START.match(line.lstrip(" >")) for line in answer.splitlines()) or any(
        "\n" in span[0] for span in INLINE_CODE.finditer(answer)
    ):
        from just_os.sanitize import render_markdown

        protected = separate_tables(normalize_fences(answer.replace(r"\[", "［")))
        return rendered_prose(render_markdown(protected, extensions=["tables", "fenced_code"])), True
    return INLINE_CODE.sub(lambda m: m[0].replace("|", r"\|").replace("[", " "), answer), False


def cited_clauses(answer: str, *, rendered: bool = False, joint: bool = False) -> Iterator[str]:
    """Keep markers for downstream consumers, omitting ambiguous multi-claim spans.

    With joint set, keep those spans whole, including any that only might be joint.
    """
    # Mask literal indices before splitting lines, since code spans can wrap.
    # In rendered prose actual code is already gone and remaining ticks are literal.
    if not rendered and ("`" in answer or "~~~" in answer or HTML_CODE.search(answer)):
        answer, rendered = _mask_code(answer)
    for sentence in _answer_sentences(answer, rendered=rendered):
        for clause in _cited_clauses(sentence, strict=joint):
            # Repeating one source before and after its claim is unambiguous.
            groups = list(REFERENCE_GROUP.finditer(clause))
            if not joint and len(groups) > 1 and len(set(REFERENCE_MARKER.findall(clause))) > 1:
                # An operator and its operands between markers can belong to
                # one calculation. Never present the final factor on its own.
                calculation = EXPRESSION_END.search(clause, 0, groups[0].start()) and all(
                    CONTINUATION.fullmatch(clause, a.end(), b.start()) for a, b in zip(groups, groups[1:])
                )
                # "Claim [0]. [1]" has no other text that either source could cite.
                trailing = not re.search(r"[^\W_]", REFERENCE_GROUP.sub("", clause[groups[0].start():]))
                if not calculation and not trailing:
                    continue
            clause = clause.strip()
            # Numeric evidence can precede or follow the citations. Digits
            # belonging only to the markers do not constitute a claim.
            if re.search(r"[^\W_]", REFERENCE_GROUP.sub("", clause)):
                yield clause


def cited_claims(answer: str) -> Iterator[tuple[str, list[int]]]:
    """Yield each locally cited claim and its reference numbers, excluding Markdown links."""
    for clause in cited_clauses(answer):
        refs = {int(n) for n in REFERENCE_MARKER.findall(clause)}
        claim = REFERENCE_GROUP.sub("", clause).strip()
        if claim:
            yield claim, sorted(refs)
