"""Distinguish math and other inline literals from prose containing cited prices."""

import re
from typing import Iterator


AMOUNT = re.compile(r"(?:\d[\d.,]*|[.,]\d+)[kKmMbB]?")
# Require a complete amount, optionally a range, a rate or a prose description.
# Attached variables and operators (2xy, 2(x+y), 2 * beta) indicate a formula.
PRICE = (
    rf"{AMOUNT.pattern}(?:[^\S\r\n]*[-–—][^\S\r\n]*{AMOUNT.pattern})?"
    r"(?:[*_)]*"
    r"(?:[\u3400-\u9fff]+|(?:[;,]?[ \t]+|/)(?:[+][ \t]*|[aA] )?[^\W\d_]{2}[^$\n\[\ue002|=+*\\]*"
    r"|[ \t]*[(（](?:\d{4}|[\d.,% \t]*[^\W\d_]{2}[^()（）$\n\[\ue002|=+*\\]*)[)）]))?"
    r"[+*_)]*[ \t]*"
)
SOURCE = r"\[ *\d{1,3}(?:[ \t]*[,;][ \t]*\d{1,3})* *\]"
# A cited fee can have a description before the next amount or formula.
# Require a separator after the description so an operand ending in a
# variable or a prime still belongs to the current formula.
SEPARATOR = r"[—–,，、;:：。！？；…「/|.-]"
PRICE_BREAK = (
    rf"{PRICE}(?:(?:{SOURCE}|\ue002\d+\ue003)(?:[^$\n]*(?:[ \t]|{SEPARATOR}))?"
    rf"|\|[^$\n]*\||{SEPARATOR})?"
    r"[ \t]*(?:(?<=\s)'|[(（])?[~≈<>≥≤]?[*_]{0,3}"
)
SINGLE_CURRENCY = "ABCHJLNRS"
LITERAL = r"<(a|code|pre)\b[^>]*>.*?</\1>|\$\$.*?\$\$"
INLINE = re.compile(
    LITERAL
    # In compact tables the dollar in a currency cell (US$|...) ends
    # that cell even when there is no space before the next column.
    + r"|(?<![\\$])\$(?!\s)(?!(?<=[A-Za-z]\$)\|)(?=[^$\n]*\w)"
    # Do not consume the opening dollar of a following formula or amount.
    rf"(?!{PRICE_BREAK}(?:\$(?=[\w\\\[［({{|+−-]|[.,]\d)(?=[^$\n]*\w)[^$\n]+(?<!\s)\$"
    rf"|(?<![\]\ue003])(?-i:[{SINGLE_CURRENCY}])?\$(?:\d|[.,]\d)))"
    r"(?P<math>(?:(?!\[ *cite:|https?://)[^$\n])+)"
    r"""(?<![\\\s(\[{（“‘"])\$(?!\$)""", re.I | re.S
)
SOURCE_RUN = re.compile(rf"{SOURCE}(?:[ \t]*{SOURCE})*[*_)]*")
# Without prose, arbitrary upper-case words can be mathematical factors.
DOLLAR_PREFIXES = {"US", "CA", "Can", "AU", "NZ", "HK", "SG", "NT", "MX", "Mex", "BR", "USD", "CAD", "AUD", "NZD"}


TABLE_DIVIDER = re.compile(r"\|?[ \t]*:?-+:?[ \t]*(?:\|[ \t]*:?-+:?[ \t]*)+\|?")
CELL_BREAK = re.compile(r"(?<!\\)(?:\\\\)*\|")
# Inside a display, HTML literal, absolute value or conditional probability
# the bars are content. A second price in "$20|A|$30" starts another cell.
OPERATOR = r"[=<>≤≥≠≈±+−×÷*/^_\\-]"
BAR_LITERAL = re.compile(
    LITERAL + r"|(?<![\\$])\$(?:"
    rf"(?:[^$\n|]*{OPERATOR}[ \t]*)?[\d.]*\|[^$\n]+\|(?:[ \t]*{OPERATOR}[^$\n|]*)?"
    r"|\w*\([^$\n()|]*\|[^$\n()]*\)[^$\n]*)\$(?!\d|[.,]\d)",
    re.I | re.S,
)


def cell_breaks(text: str) -> Iterator[int]:
    """Yield offsets of unescaped cell separators before links split the row."""
    if "|" not in text:
        return
    # A follow-up can contain just a bordered row. For tables without
    # borders, use the separator row to distinguish pipes from math bars.
    lines = BAR_LITERAL.sub(lambda m: m[0].replace("|", " "), text).splitlines(keepends=True)
    offset = 0
    in_table = False
    for i, line in enumerate(lines):
        row = line.lstrip(" \t>").strip()
        if "|" not in row:
            in_table = False
        else:
            if i + 1 < len(lines) and TABLE_DIVIDER.fullmatch(lines[i + 1].lstrip(" \t>").strip()):
                in_table = True
            if in_table or (row.startswith("|") and row.endswith("|")):
                for boundary in CELL_BREAK.finditer(line):
                    yield offset + boundary.end() - 1
        offset += len(line)


def price_with_source(value: str) -> bool:
    """Require price context on both sides of the saved citation."""
    marker = SOURCE_RUN.search(value)
    if not marker or value[0].isalpha() or "\\" in value:
        return False
    before, note = value[:marker.start()], value[marker.end():]
    # A citation cell can be several columns away from the price. Validate
    # the whole amount cell so coefficients still count as math.
    amount = before.partition("|")[0] if "|" in note else before
    if not re.fullmatch(PRICE, amount) and not re.match(r"[.,;:!?)]\s|\|", before):
        return False
    label = re.search(r"(?<!\w)[A-Za-z]{1,3}$", note)
    if not label:
        return bool(re.search(r"[€£¥]/$", note))
    prefix = note[:label.start()].strip()
    if "|" in prefix:
        # Column delimiters enclose any intervening cells. A trailing bar
        # after an operator can instead belong to an absolute value.
        return prefix.startswith("|") and prefix.endswith("|")
    if label[0] in DOLLAR_PREFIXES:
        return True
    # A parenthetical currency note closes after the dollar. A half-open
    # interval in a formula ends in a bracket instead of a currency label.
    return bool(re.search(r"[(（][^()（）]*$", prefix)
                or (prefix in ("–", "—") and len(label[0]) == 1 and label[0] in SINGLE_CURRENCY)
                or re.search(r"(?:^|[\s*_])[^\W\d_]{2,}", prefix))
