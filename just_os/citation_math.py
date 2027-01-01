"""Distinguish math and other inline literals from prose containing cited prices."""

import re


# URLs and explicit writer tokens are prose even between two dollar signs.
INLINE = re.compile(
    r"<(a|code|pre)\b[^>]*>.*?</\1>|\$\$.*?\$\$"
    r"|(?<![\\$])\$(?!\s)(?P<math>(?:(?!\[ *cite:|https?://)[^$\n])+)"
    r"(?<![\\\s(\[{])\$(?![\d$])", re.I | re.S
)
# An amount may carry a unit or rate, e.g. $500美元 or $20/year.
AMOUNT = re.compile(r"(?:\d[\d.,]*|[.,]\d+)(?:/\w+|\s*[^\W\d_]{2,})?[+*_)]*\s*")


def price_with_source(value: str) -> bool:
    """Keep dollar spans literal unless a saved citation leads into a price note.

    A second currency symbol can look like a math delimiter. Look for its
    surrounding prose without trying to recognize every math operator.
    """
    marker = re.search(r"\[[0-9]{1,3}\]", value)
    if not marker or value[0].isalpha() or value.startswith("\\"):
        return False
    note = value[marker.end():]
    # A quoted symbol or a parenthesis that closes outside the span, as in
    # "Fee $500 [1] (in US$)." The first dollar may itself end a label (US$).
    if re.search(r"""(?:\s["'“‘]|[(（][^()（）]*)$""", note):
        return True
    # A cited price can be followed by a whole sentence before the next
    # currency symbol. Its wording, number format and language are arbitrary.
    before = value[:marker.start()]
    amount = AMOUNT.fullmatch(before)
    if amount and re.match(r"\s*[.,;:!?。！？；，]", note) and re.search(r"[^\W\d_]{2,}", note):
        return True
    label = re.search(r"(?<!\w)[A-Z]{1,3}$", note)
    if not label or (not amount and not re.search(r"[.,;:!?)]\s|\|", before)):
        return False
    # Require prose or a dash between the source and the currency label.
    # Neither a TeX command nor a factor in x[1] y is a prose word.
    prefix = note[:label.start()]
    return bool((amount and re.fullmatch(r"\s*[-–—]\s*", prefix))
                or re.search(r"(?:^|[\s*_])[^\W\d_]{2,}", prefix))
