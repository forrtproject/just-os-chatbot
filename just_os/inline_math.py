"""Identify mathematical bars before counting Markdown table columns."""

import re
from bisect import bisect_left
from typing import Iterator


SINGLE_CURRENCY = "ABCHJLNRS"
DOLLAR_PREFIXES = {"US", "CA", "Can", "AU", "NZ", "HK", "SG", "NT", "MX", "Mex", "BR", "USD", "CAD", "AUD", "NZD"}
CURRENCY_CODE = rf"(?:[{SINGLE_CURRENCY}]|{'|'.join(sorted(DOLLAR_PREFIXES))})"
CURRENCY = re.compile(rf"(?<!\w){CURRENCY_CODE}$")
TABLE_DIVIDER = re.compile(
    r"\|?[ \t]*:?-+:?[ \t]*(?:\|[ \t]*:?-+:?[ \t]*)+\|?|\|[ \t]*:?-+:?[ \t]*\|"  # One column needs both outer bars.
)
CELL_BREAK = re.compile(r"(?<!\\)(?:\\\\)*\|")
# Two price tiers can enclose a source, as in "$$ is cheap [1], $$ is not". Without
# TeX commands, a source after a word, in brackets of its own, in bold or on its own
# is prose. An index (mean[1]) or an interval after an operator ([0, 1]) is not.
NUMBERS = r"\[\d+(?:, *\d+)*\]"
INTERVAL = "|".join(rf"(?<=\b{cue}\s{{{n}}})" for cue in ("in", "CI", "CI:") for n in (1, 2, 3))
PLAIN = r"(?:\\\$|[^$\\])"  # \$50 is a price in the prose, not the end of it
TIER_SOURCE = (
    rf"(?={PLAIN}*\$\$)(?:"
    rf"[ \t]+{NUMBERS}[\s,.;:]*\$\$"
    rf"|{PLAIN}*?(?:[^\W\d_]{{2}} [^\W\d_]{{2,}}|[\u3040-\u30ff\u3400-\u9fff]){NUMBERS}"
    rf"|{PLAIN}*?\*\*{NUMBERS}\*\*"
    rf"|(?={PLAIN}*(?<![A-Za-z{{])[^\W\d_]{{2}})"
    rf"{PLAIN}*(?<![\w)\[\]}}=+*/<>≤≥≈~∈⊂⊆,−-])(?<!\w\()(?<![=+*/<>≤≥≈~∈⊂⊆(,−-]\s)(?!(?:{INTERVAL})\[\d+,){NUMBERS})"
)
# Display math can span lines, but not paragraphs or rows of a table.
DISPLAY = re.compile(
    rf"(?<![\\$])\$\$(?!\$)(?!(?:\\.|[^$\\])*(?:\[ *cite:|\ue002|https?://))(?!{TIER_SOURCE})"
    r"(?:\\.|(?!\n[ \t]*\r?\n)[^$\\])*\$\$(?!\$)"
)
DOLLAR = re.compile(r"(?<!\\)(?:\\\\)*(?P<dollar>\$+)")
# A closing dollar does not precede an amount, as in $20|A|$.50, and a dollar
# between a space and a word opens the next formula.
NOT_CLOSING = re.compile(r"\d|[.,]\d|(?<=\s\$)(?:[^\W_]|\\)|(?<=\s\$\$)(?:[^\W_]|\\)")
PRICE = re.compile(r"[ \t]*[+−-]?(?:\d[\d.,]*|[.,]\d+)[kKmMbB]?(?![A-Za-z0-9_\u0370-\u03ff])")
SENTENCE = re.compile(r"[^\W\d_]+ [^\W\d_]+ .*[.!?]$")
UNIT_CODE = rf"(?:[A-Z]{{3}}|{'|'.join(sorted(DOLLAR_PREFIXES))})\b"
UNIT = re.compile(rf"{UNIT_CODE}|[^\w\\({{\[+−-]|$")
# A number before an operator starts an expression, as in $0 < |x|$, and a
# letter after one ends it, as in $|x| = N$.
TERM = re.compile(PRICE.pattern + r"[ \t]*(?:[<>=≤≥≠^*\\]|[+−-][ \t]*[^\W\d])")
RESULT = re.compile(r"[<>=≤≥≠^*/+−-][ \t]*[A-Z]$")
# Source numbers are tagged between validation and Markdown serialization.
# One in bold, or in brackets directly after a dollar, is not part of a formula: $$ ([1]) | $$.
SOURCE = r"(?:\[(?:cite: *)?\d+(?:[ \t]*[,;][ \t]*\d+)*\]|\ue002\d+\ue003)"
CITED = re.compile(rf"(?:^|[\s|]){SOURCE}|\*\*{SOURCE}\*\*|__{SOURCE}__|^\s*[(（*_]+{SOURCE}[)）*_]+")
TEXT = re.compile(r"\\(?:text|mathrm|operatorname)\{[^{}]*\}|\\[A-Za-z]+")
WORD = re.compile(r"[^\W\d_]{2,}")
OPERATOR = re.compile(r"[_^(\[{)\]}]|[ \t]*\|?[ \t]*[=<>≤≥≠+*/−]|[ \t]+-[ \t]")
AFTER_OPERATOR = re.compile(r"(?:[=<>≤≥≠+*/−^({]|[ \t]-)[ \t]*\|?$")
NEXT_WORD = re.compile(r"[ \t]+[^\W\d_]{2}")
PREVIOUS_WORD = re.compile(r"[^\W\d_]{2}[ \t]+$")
PRICED_CELL = re.compile(PRICE.pattern + rf"(?:[ \t]+\|[ \t]|[ \t]*\|[ \t]*$)|{UNIT_CODE}[ \t]*\|")


def _literal_cost(line: str, left: int, right: int) -> float:
    """How unusual it is for this dollar to be a price or a unit."""
    if PRICE.match(line, right):
        return 1.5 if TERM.match(line, right) else 0
    if CURRENCY.search(line[max(0, left - 4):left]) and not RESULT.search(line[max(0, left - 4):left]):
        return 0
    if left and re.match(r"[\w)\]}|]", line[left - 1]) and not re.match(r"[\w|]", line[right:right + 1]):
        # The end of a formula, unless the dollar has a cell to itself.
        return 1 if line[left - 1] == "|" else 2
    return 1 if UNIT.match(line, right) else 3


def _formula_cost(line: str, left: int, body: str) -> float:
    """How unusual it is for the text between two dollars to be a formula."""
    cost = 0 if "|" in body else (body[0].isspace() + body[-1].isspace()) / 2
    if CURRENCY.search(line[max(0, left - 4):left]):
        cost += 3
    if CITED.search(body):
        cost += 3
    # Two letters can be a unit, as in 2|x| Hz. Longer words indicate prose
    # unless an operator, index or bracket marks them as the name of a variable.
    body = TEXT.sub(lambda m: "1" * len(m[0]), body)
    words = 0
    for word in WORD.finditer(body):
        name = (OPERATOR.match(body, word.end()) or AFTER_OPERATOR.search(body, 0, word.start())) and not (
            NEXT_WORD.match(body, word.end()) or PREVIOUS_WORD.search(body, 0, word.start()))
        words += 0.25 if name or len(word[0]) == 2 else 2
        if words >= 4:
            break
    cost += min(4, words)
    # A price, currency code or number that fills a cell.
    if PRICED_CELL.match(body) or "|" in body and not re.search(r"[^\s\d.,|]", body):
        cost += 2
    # Bars between formulas have spaces around them or cut across brackets.
    depth = 0
    bars = []
    for i, char in enumerate(body):
        if char in "([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
            if depth < 0:
                return cost + 3
        elif char == "|":
            bars.append(depth)
            if not depth:
                cost += body[i - 1:i].isspace() and body[i + 1:i + 2].isspace()
    return cost + 3 * bool(depth and bars) + (bars.count(0) % 2) / 2


def _formulas(line: str, width: int | None, header: bool, style: tuple[bool, bool] | None) -> Iterator[tuple[int, int]]:
    """Choose which dollars in one line delimit formulas.

    Every dollar either stands alone, as in a price, or pairs with the next one.
    Among the readings that give a row the number of cells set by the divider,
    take the most plausible. Without a divider plausibility alone decides.
    The costs are relative: 1 is a dollar sign in a cell of its own, 3 a clear
    misfit. Some rows without spaces fit two readings equally well, for example
    |$2|x|$-1|Paid in $|2025|$ per year|, and can be split in the wrong place.
    """
    dollars = list(DOLLAR.finditer(line))
    row = line.strip(" \t>\r\n")
    separators = [m.end() - 1 for m in CELL_BREAK.finditer(line)]
    if len(dollars) > 200 or len(dollars) * len(separators) > 100_000:
        width = None  # No real row needs this many. Counting cells takes quadratic time.
    framed = row.startswith("|")
    closed = len(row) > 1 and bool(separators) and line[separators[-1]:].strip() == "|"
    cells = len(separators) + 1 - framed - closed
    # Cheapest reading of the dollars so far, by number of hidden separators.
    # The formulas in a reading form a linked list, from last to first.
    readings = [{0: (0.0, None)}] + [{} for _ in dollars]

    def add(i, hidden, cost, spans):
        if width is None:
            hidden = 0
        if hidden not in readings[i] or cost < readings[i][hidden][0]:
            readings[i][hidden] = cost, spans

    for i, opening in enumerate(dollars):
        left, start = opening.span("dollar")
        closing = dollars[i + 1] if i + 1 < len(dollars) else None
        formula = None
        if closing and len(closing["dollar"]) == start - left <= 2:
            body = line[start:closing.start("dollar")]
            right = closing.end("dollar")
            if body.strip() and not NOT_CLOSING.match(line, right):
                formula = _formula_cost(line, left, body), bisect_left(separators, right) - bisect_left(separators, left)
        for hidden, (cost, spans) in readings[i].items():
            add(i + 1, hidden, cost + _literal_cost(line, left, start), spans)
            if formula:
                add(i + 2, hidden + formula[1], cost + formula[0], ((left, right), spans))

    def length_cost(hidden):
        if width is None or cells - hidden == width:
            return 0
        if cells - hidden > width:
            return 20
        # A sentence can directly follow a table. Its bars rarely look like those above.
        if cells - hidden == 1 and not framed and not header:
            return -2 if style != _style(line) or SENTENCE.match(row) else 0.5
        return 20 if header else 4

    _, (_, spans) = min(readings[-1].items(), key=lambda r: (r[1][0] + length_cost(r[0]), r[0]))
    while spans:
        span, spans = spans
        yield span


def _style(line: str) -> tuple[bool, bool]:
    """Whether a row has outer bars and spaces around the bars between its cells."""
    row = line.strip(" \t>\r\n")
    return row.startswith("|"), " | " in row


def _lines(text: str) -> Iterator[tuple[int, str, int | None, bool, tuple[bool, bool] | None]]:
    """Yield each line with its offset, the width of its table, whether it is the header, and the header's style."""
    lines = text.splitlines(keepends=True)
    offset = 0
    width = style = None
    for i, line in enumerate(lines):
        header = False
        if "|" not in line:
            width = style = None
        elif i + 1 < len(lines) and TABLE_DIVIDER.fullmatch(divider := lines[i + 1].strip(" \t>\r\n")):
            header = True
            width = len(divider.strip("|").split("|"))
            style = _style(line)
        yield offset, line, width, header, style
        offset += len(line)


def mask_math_bars(text: str) -> str:
    """Replace bars inside formulas with spaces, preserving source offsets."""
    if "|" not in text or "$" not in text:
        return text
    lines = list(_lines(text))
    rows = {offset for offset, _, width, _, _ in lines if width}
    displays = [m.span() for m in DISPLAY.finditer(text)
                if "\n" in m[0] and rows.isdisjoint(range(text.rfind("\n", 0, m.start()) + 1, m.end()))]
    parts = []
    for offset, line, width, header, style in lines:
        inside = [(max(a, offset) - offset, min(b, offset + len(line)) - offset)
                  for a, b in displays if a < offset + len(line) and b > offset]
        for left, right in inside:
            line = line[:left] + re.sub(r"[|$]", " ", line[left:right]) + line[right:]
        if "|" in line and "$" in line:
            for left, right in list(_formulas(line, width, header, style)):
                line = line[:left] + line[left:right].replace("|", " ") + line[right:]
        parts.append(line)
    return "".join(" " if old == "|" and new == " " else old for old, new in zip(text, "".join(parts)))
