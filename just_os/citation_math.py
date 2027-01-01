"""Distinguish math and other inline literals from prose containing cited prices."""

import re


# A closing dollar cannot start another operand or TeX command. Test what
# follows the delimiter so a prime or punctuation inside a formula is safe.
INLINE = re.compile(
    r"<(a|code|pre)\b[^>]*>.*?</\1>|\$\$.*?\$\$"
    r"|(?<![\\$])\$(?!\s)(?P<math>(?:(?!\[ *cite:|https?://)[^$\n])+)"
    r"""(?<![\\\s(\[{（“‘"])\$(?![a-z0-9$\\({])""", re.I | re.S
)
SOURCE = r"\[ *\d{1,3}(?:[ \t]*[,;][ \t]*\d{1,3})* *\]"
SOURCE_RUN = re.compile(rf"{SOURCE}(?:[ \t]*{SOURCE})*[*_)]*")
AMOUNT = re.compile(r"(?:\d[\d.,]*|[.,]\d+)[kKmMbB]?(?=$|\W|_|[^\W\d_]{2})")
# Without prose, arbitrary upper-case words can be mathematical factors.
DOLLAR_PREFIXES = {"US", "CA", "Can", "AU", "NZ", "HK", "SG", "NT", "MX", "Mex", "BR", "USD", "CAD", "AUD", "NZD"}


def price_with_source(value: str) -> bool:
    """Require price context on both sides of the saved citation."""
    marker = SOURCE_RUN.search(value)
    if not marker or value[0].isalpha() or "\\" in value:
        return False
    before, note = value[:marker.start()], value[marker.end():]
    # The first dollar can introduce a fee or end a currency label, as in
    # "US$. Waivers ... [1] in US$". Don't match a numeric term in an equation.
    amount = AMOUNT.match(before)
    if not amount and not re.search(r"[.,;:!?)]\s|\|", before):
        return False
    if re.search(r"\s[+*/=−-]\s", before):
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
                or prefix in ("–", "—", "|")
                or re.search(r"(?:^|[\s*_])[^\W\d_]{2,}", prefix))
