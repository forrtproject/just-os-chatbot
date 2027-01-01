"""Distinguish math and other inline literals from prose containing cited prices."""

import re


AMOUNT = re.compile(r"(?:\d[\d.,]*|[.,]\d+)[kKmMbB]?")
# Require a complete amount, optionally a range, a rate or a prose description.
# Attached variables and operators (2xy, 2(x+y), 2 * beta) indicate a formula.
PRICE = (
    rf"{AMOUNT.pattern}(?:[^\S\r\n]*[-–—][^\S\r\n]*{AMOUNT.pattern})?"
    r"(?:[*_)]*"
    r"(?:[\u3400-\u9fff]+|(?:[;,]?[ \t]+|/)[^\W\d_]{2}[^$\n\[\ue002|=+*\\]*"
    r"|[ \t]+[(（][\d.,% \t]*[^\W\d_]{2}[^()（）$\n\[\ue002|=+*\\]*[)）]))?"
    r"[+*_)]*[ \t]*"
)
# Only a plausible price can make the second dollar the start of a new
# expression. A formula can be followed directly by text, digits or a note.
INLINE = re.compile(
    r"<(a|code|pre)\b[^>]*>.*?</\1>|\$\$.*?\$\$"
    # In compact tables the dollar in a currency cell (US$|...) ends
    # that cell even when there is no space before the next column.
    r"|(?<![\\$])\$(?!\s)(?!(?<=[A-Za-z]\$)\|)"
    rf"(?!{PRICE}(?:[\[\ue002|][^$\n]*|[-–—，、「]*)"
    r"(?<!\w)\$(?!\s)[^$\n]+(?<!\s)\$)"
    r"(?P<math>(?:(?!\[ *cite:|https?://)[^$\n])+)"
    r"""(?<![\\\s(\[{（“‘"])\$(?!\$)""", re.I | re.S
)
SOURCE = r"\[ *\d{1,3}(?:[ \t]*[,;][ \t]*\d{1,3})* *\]"
SOURCE_RUN = re.compile(rf"{SOURCE}(?:[ \t]*{SOURCE})*[*_)]*")
# Without prose, arbitrary upper-case words can be mathematical factors.
DOLLAR_PREFIXES = {"US", "CA", "Can", "AU", "NZ", "HK", "SG", "NT", "MX", "Mex", "BR", "USD", "CAD", "AUD", "NZD"}


def price_with_source(value: str) -> bool:
    """Require price context on both sides of the saved citation."""
    marker = SOURCE_RUN.search(value)
    if not marker or value[0].isalpha() or "\\" in value:
        return False
    before, note = value[:marker.start()], value[marker.end():]
    # A citation cell can be several columns away from the price. Validate
    # the whole amount cell so coefficients still count as math.
    amount = before.partition("|")[0] if before.endswith(("|", " ", "\t")) else before
    if not re.fullmatch(PRICE, amount) and not re.match(r"[.,;:!?)]\s|\|", before):
        return False
    label = re.search(r"(?<!\w)[A-Za-z]{1,3}$", note)
    if not label:
        return bool(re.search(r"[€£¥]/$", note))
    if label[0] in DOLLAR_PREFIXES:
        return True
    # A parenthetical currency note closes after the dollar. A half-open
    # interval in a formula ends in a bracket instead of a currency label.
    prefix = note[:label.start()].strip()
    return bool(re.search(r"[(（][^()（）]*$", prefix)
                or prefix.endswith("|") or prefix in ("–", "—")
                or re.search(r"(?:^|[\s*_])[^\W\d_]{2,}", prefix))
