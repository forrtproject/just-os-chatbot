"""Identify mathematical bars before counting Markdown table columns."""

import re


# Look ahead so a price cannot consume the opening dollar of the next formula.
# A dollar immediately before another amount starts a new price, as in $20|A|$.50.
DOLLARS = re.compile(
    r"(?<![\\$])\$\$(?s:.*?)\$\$"
    r"|(?<![\\$])\$(?=([^$\n]+)(?<!\\)\$(?![\d$]|[.,]\d)(?!(?<=\s\$)[\w\\]))"
)
# The same span with its closing dollar consumed, for counting columns in a row.
DOLLAR_PAIR = re.compile(DOLLARS.pattern + r"\1\$")
SINGLE_CURRENCY = "ABCHJLNRS"
DOLLAR_PREFIXES = {"US", "CA", "Can", "AU", "NZ", "HK", "SG", "NT", "MX", "Mex", "BR", "USD", "CAD", "AUD", "NZD"}
CURRENCY_CODE = rf"(?:[{SINGLE_CURRENCY}]|{'|'.join(sorted(DOLLAR_PREFIXES))})"
CURRENCY = re.compile(rf"(?<!\w){CURRENCY_CODE}$")
AMOUNT = re.compile(r"(?:\d[\d.,]*|[.,]\d+)[kKmMbB]?(?![\w.,])")
NEXT_AMOUNT = re.compile(r"[ \t]*[+−-]?(?:\d|[.,]\d)")
TABLE_DIVIDER = re.compile(r"\|?[ \t]*:?-+:?[ \t]*(?:\|[ \t]*:?-+:?[ \t]*)+\|?")
CELL_BREAK = re.compile(r"(?<!\\)(?:\\\\)*\|")
# Source numbers are tagged between validation and Markdown serialization.
CITED_CELL = re.compile(r"(?:\s|\|)(?:\[(?:cite: *)?\d+\]|\ue002\d+\ue003)[ \t]*\|")
CELL_START = re.compile(r"(?:^|\|)[ \t>*_(\[~≈<≥≤+−-]*$")
CELL_END = re.compile(r"[ \t]*(?:\||\r?$)", re.M)


def _blank_bars(match: re.Match) -> str:
    return match[0].replace("|", " ")


def _columns(row: str) -> int:
    row = row.strip(" \t>\r\n")
    return len(CELL_BREAK.findall(row)) + 1 - row.startswith("|") - (len(row) > 1 and row.endswith("|"))


def _table_rows(text: str) -> dict[int, tuple[bool, bool]]:
    """Map each row start to whether its dollar pairs are formulas rather than
    separate cells, and whether it is the header. Rows that fit neither column
    count are left out.
    """
    lines = text.splitlines(keepends=True)
    rows = {}
    offset = width = 0
    for i, line in enumerate(lines):
        header = False
        if "|" not in line:
            width = 0
        elif i + 1 < len(lines) and TABLE_DIVIDER.fullmatch(lines[i + 1].strip(" \t>\r\n")):
            header = True
            width = _columns(lines[i + 1])
        if width and "$" in line:
            if _columns(line) == width:
                rows[offset] = False, header
            elif _columns(DOLLAR_PAIR.sub(_blank_bars, line)) == width:
                rows[offset] = True, header
        offset += len(line)
    return rows


def mask_math_bars(text: str) -> str:
    """Replace bars inside formulas with spaces, preserving source offsets."""
    if "|" not in text or "$" not in text:
        return text
    rows = _table_rows(text)
    parts = []
    start = 0
    for match in DOLLARS.finditer(text):
        left = match.start()
        if left < start:
            continue
        body = match[1]
        if body is None:
            right = match.end()  # display math may span multiple rows
        else:
            right = left + len(body) + 2
            before = text[max(0, left - 4):left]
            body = body.strip()
            if "|" not in body or CURRENCY.search(before):
                continue
            # Currency suffixes and stand-alone dollar cells can surround
            # a complete column: US$|Plan|CA$ and |$|Plan [1]|$|.
            first = body.partition("|")[0].strip()
            last = body.rpartition("|")[2].strip()
            # A span starting or ending inside a price unit would run
            # across cells in "Cost ($) | Fee ($)" or "Cost [$] | Fee [$]".
            if any(first.count(b) > first.count(a) or last.count(a) > last.count(b)
                   for a, b in ("()", "[]")):
                continue
            # An amount or an empty cell could start either a price or a formula.
            # The table's column count settles it. Without one, as in a lone
            # row or a row of the wrong length, fall back on the cell contents.
            line = text.rfind("\n", 0, left) + 1
            formula, header = rows.get(line, (None, False))
            if (not first or AMOUNT.match(first)) and not formula:
                # A sentence directly below a table can have as many bars as
                # the table has columns, but its dollar is not at a cell start.
                if formula is False and (header or CELL_START.search(text[line:left])):
                    continue
                following = DOLLARS.match(text, right - 1)
                if CITED_CELL.search(body) and (following or (not last and (first or CELL_END.match(text, right)))):
                    continue
                if NEXT_AMOUNT.match(text, right):
                    continue
                # A lone separator between price cells cannot form paired
                # absolute-value bars. Preserve conditionals such as 2 P(A|B).
                if body.count("|") == 1 and not any(first.count(a) > first.count(b) for a, b in ("()", "[]")):
                    continue
                # A result such as 2|x| = Y ends in a variable, not a unit.
                if CURRENCY.search(last) and not re.search(r"[=+<>≤≥≠≈±−×÷*/^_\\-]", last):
                    continue
                # In a compact row like $500|Plan [1]|$x[2]$, the
                # second dollar opens a formula in the next cell.
                if not last and following and (text[right].strip() or CELL_END.match(text, following.end(1) + 1)):
                    continue
                if not last and CELL_END.match(text, right) and before.rstrip().endswith("|"):
                    continue
        parts.extend((text[start:left], text[left:right].replace("|", " ")))
        start = right
    return "".join(parts) + text[start:]
