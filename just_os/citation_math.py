"""Distinguish math and other inline literals from prose containing cited prices."""

import re
from typing import Callable, Iterator

from just_os.inline_math import (
    CELL_BREAK, CURRENCY, CURRENCY_CODE, DISPLAY, DOLLAR_PREFIXES, SINGLE_CURRENCY, TABLE_DIVIDER, mask_math_bars,
)


# Dollar signs can be prices or math, so [1] beside them can be a source or an index.
# Saved answers settle this with an invisible word joiner before each source. No model
# sees or writes it: OpenAIClientManager removes it in both directions.
SOURCE_MARK = "\u2060"
MARKED = re.compile(rf"{SOURCE_MARK}(?P<source>\[\d+\])(?!\()|\[\d+(?:\s*,\s*\d+)*\](?!\()")


def read_marks(text: str, source: Callable[[str], str], literal: Callable[[str], str]) -> str:
    """Rewrite marked sources and all other numbers in an answer that was saved with marks."""
    return MARKED.sub(lambda m: source(m["source"]) if m["source"] else literal(m[0]), text)


AMOUNT = re.compile(r"[+−-]?(?:\d[\d.,]*|[.,]\d+)[kKmMbB]?")
# Require a complete amount, optionally a range, a rate or a prose description.
# Attached variables and operators (2xy, 2(x+y), 2 * beta) indicate a formula.
# Each space and closing mark has a single reading. With several, a padded table
# cell such as "$500 per year      |" takes cubic time.
PRICE = (
    rf"{AMOUNT.pattern}(?:[^\S\r\n]*[-–—][^\S\r\n]*{AMOUNT.pattern})?"
    r"(?:(?:/[A-Za-z]{1,2}\b|[ \t]*[(（][nN][ \t]*=[ \t]*[\d.,]+[)）])[.,;]?)?"  # $5/h, $500 (n = 20)
    r"(?:[*_)]*(?:[;,]?[ \t]+|/)(?:[+][ \t]*|[aA] )?[^\W\d_]{2}[^$\n\[\ue002|=+*\\]*(?:[+*][+*_)]*[ \t]*)?"
    r"|(?:[*_)]*(?:[\u3400-\u9fff]+|[ \t]*[(（](?:\d{4}|[\d.,% \t]*[^\W\d_]{2}[^()（）$\n\[\ue002|=+*\\]*)[)）]))?[+*_)]*[ \t]*)"
)
SOURCE = r"\[ *\d{1,3}(?:[ \t]*[,;][ \t]*\d{1,3})* *\]"
# A cited fee can have a description before the next amount or formula.
# Require a separator after the description so an operand ending in a
# variable or a prime still belongs to the current formula.
SEPARATOR = r"[—–,，、;:：。！？；…「/|.-]"
PRICE_BREAK = (
    rf"{PRICE}(?:[(（*_]{{0,3}}(?:{SOURCE}|\ue002\d+\ue003)(?:[^$\n]*(?:[ \t]|{SEPARATOR}))?"
    rf"|(?:\|[^$\n]*\||{SEPARATOR})[ \t]*)?"
    r"(?:(?<=\s)'|[(（])?"
)
SIGN = r"(?:[~≈<>≥≤]|(?<![\]\ue003])[+±−-])"
# The sign may be inside or outside the emphasis. Require a matching
# closer on the amount so an operator or subscript cannot open emphasis.
# It can also enclose the source and a note, as in **$600 [2] per year**.
# A sign after the dollar must not continue a formula, as in $2|x|$-1.
NEXT_SIGN = r"[~≈<>≥≤+±−-]"
NEXT_PRICE = (
    rf"(?<![\]\ue003]){NEXT_SIGN}?(?:(?P<em>\*{{1,3}}|_{{1,3}}){NEXT_SIGN}?)?"
    rf"(?-i:{CURRENCY_CODE})?\$(?:[ \t]*(?![+−-])|(?<=[\s*_(–—]\$)(?=[+−-]))"
    rf"(?(em){PRICE}(?:(?:{SOURCE}|\ue002\d+\ue003)[ \t]*)*[^$\n*_|=\\]*(?P=em)|{AMOUNT.pattern})"
)
# A source directly after a dollar closes its formula. A formula can also start with an index.
ATTACHED = (
    rf"[(（*_]{{0,3}}(?:{SOURCE}|\ue002\d+\ue003|\[ *cite:[^\]\n]*\])[)）*_]{{0,3}}(?!\$)(?![ \t]*[+*/=<>^−-](?!\$))"
)
# A dollar after a space or an opening mark, as in "with **$", opens a formula. It closes
# one only after "$ " or "$x", and only if what follows cannot start another.
BEFORE_MARK = r"[\s(（\[—–:/>~\u3000-\u9fff\uff00-\uffef]"
CLOSING = (
    r"""(?<![\\(\[{（“‘"])"""
    + "".join(rf"""(?<!{BEFORE_MARK}[*_'"]{{{n}}})""" for n in (1, 2, 3))
    # After an amount, the dollar must follow the end of a term.
    + r"(?(loose)|(?<=[A-Za-z0-9\u0370-\u03ff_)\]}|'′%!*.≤≥≈\ue003]))\$(?!\$)"
    rf"""(?!(?<=\s\$)(?!{ATTACHED}|\s|$|[*_'"”’»)）\]—]|</|[.,;:!?。，、；：！？](?!\d)|\|(?:\s|$)))"""
)
HTML_LITERAL = r"<(a|code|pre)\b[^>]*>.*?</\1>"
LITERAL = rf"{HTML_LITERAL}|{DISPLAY.pattern}"
INLINE = re.compile(
    LITERAL
    # In compact tables the dollar in a currency cell (US$|...) ends
    # that cell even when there is no space before the next column.
    + r"|(?<![\\$])\$(?!(?<=(?-i:[A-Z])\$)[| \t*_]|[)）]|[.,;:!?][*_)]*(?:\s|$)|[*_]{1,3}(?:[\s.,;:!?)|(\[\ue002*_]|$))(?=[^$\n]*\w)"
    # Do not consume the opening dollar of a following formula or amount.
    rf"(?![ \t]?{PRICE_BREAK}(?:{SIGN}?[*_]{{0,3}}\$(?:(?<=\s\$)[ \t]+)?(?!{ATTACHED})(?=_?[^\W_]|[\\\[［({{|]|[+−-](?![A-Za-z]{{2}})|[.,]\d)(?=[^$\n]*\w)[^$\n]+(?<!\\)\$"
    rf"|{NEXT_PRICE}))"
    # After "$500", a dollar that follows a space opens a formula and does not close one,
    # as in "$500 (2024), with $|r| > .3$".
    rf"(?P<loose>(?![+−-]?[.,]?\d)|(?=[+−-]?[\d.,]+(?:{SOURCE})?[ \t]*[=^\\]))?"  # "$2[1] = x$" is no amount
    r"(?P<math>(?:(?!\[ *cite:|https?://)[^$\n])+)"
    rf"{CLOSING}", re.I | re.S
)
SOURCE_RUN = re.compile(rf"{SOURCE}(?:[ \t]*{SOURCE})*[*_)]*")


BAR_LITERAL = re.compile(HTML_LITERAL, re.I | re.S)


def cell_breaks(text: str) -> Iterator[int]:
    """Yield offsets of unescaped cell separators before links split the row."""
    if "|" not in text:
        return
    # A follow-up can contain just a bordered row. For tables without
    # borders, use the separator row to distinguish pipes from math bars.
    masked = BAR_LITERAL.sub(lambda m: m[0].replace("|", " "), text)
    lines = mask_math_bars(masked).splitlines(keepends=True)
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
    if not re.fullmatch(rf"{PRICE}[(（*_]*", amount) and not re.match(r"[.,;:!?)]\s|\|", before):
        return False
    label = re.search(r"(?<!\w)[A-Za-z]{1,3}$", note)
    if not label:
        return bool(re.search(r"[€£¥]/$", note))
    prefix = note[:label.start()].strip()
    if "|" in prefix:
        # Column delimiters enclose any intervening cells. A trailing bar
        # after an operator can instead belong to an absolute value.
        return prefix.startswith("|") and prefix.endswith("|") and bool(CURRENCY.fullmatch(label[0]))
    if label[0] in DOLLAR_PREFIXES:
        return True
    # A parenthetical currency note closes after the dollar. A half-open
    # interval in a formula ends in a bracket instead of a currency label.
    return bool(re.search(r"[(（][^()（）]*$", prefix)
                or (prefix in ("–", "—") and len(label[0]) == 1 and label[0] in SINGLE_CURRENCY)
                or re.search(r"(?:^|[\s*_])[^\W\d_]{2,}", prefix))
