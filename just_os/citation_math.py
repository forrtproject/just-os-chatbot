"""Distinguish math and other inline literals from prose containing cited prices."""

import re


# Do not use the opening dollar of a quoted or parenthesized formula as the
# closing delimiter of an earlier price. Explicit writer tokens are prose.
INLINE = re.compile(
    r"<(a|code|pre)\b[^>]*>.*?</\1>|\$\$.*?\$\$"
    r"|(?<![\\$])\$(?!\s)(?P<math>(?:(?!\[ *cite:|https?://)[^$\n])+)"
    r"""(?<![\\\s(\[{（“‘—–])(?<!["'](?=\$[^\s.,;:!?]))\$(?![\d$])""", re.I | re.S
)
SOURCE = r"\[ *\d{1,3}(?:[ \t]*[,;][ \t]*\d{1,3})* *\]"
SOURCE_RUN = re.compile(rf"{SOURCE}(?:[ \t]*{SOURCE})*[*_)]*")
# A price may include a range, units or several words before its source.
# Match the start of the amount rather than parsing the description.
AMOUNT = re.compile(r"(?:\d[\d.,]*|[.,]\d+)[kKmMbB]?(?=$|\W|_|[^\W\d_]{2})")
# Without any prose, only conventional dollar prefixes disambiguate the
# trailing symbol. Arbitrary upper-case words can be mathematical factors.
DOLLAR_PREFIXES = {"US", "CA", "Can", "AU", "NZ", "HK", "SG", "NT", "MX", "Mex", "BR", "USD", "CAD", "AUD"}


def price_with_source(value: str) -> bool:
    """Require evidence of a cited price before exposing indices in a dollar span."""
    marker = SOURCE_RUN.search(value)
    if not marker or value[0].isalpha() or value.startswith("\\"):
        return False
    before, note = value[:marker.start()], value[marker.end():]
    # A parenthesis that closes outside the span, e.g. "Fee $500 [1] (in US$)."
    if re.search(r"[(（][^()（）]*$", note):
        return True
    amount = AMOUNT.match(before)
    if amount and re.match(r"\s*[.,;:!?。！？；，]", note) and re.search(r"[^\W\d_]{2,}", note):
        return True
    # The first dollar may itself end a label ("US$. Waivers ... [1] in US$").
    label = re.search(r"(?<!\w)[A-Z][A-Za-z]{0,2}$", note)
    if not label or (not amount and not re.search(r"[.,;:!?)]\s|\|", before)):
        return False
    prefix = note[:label.start()].strip()
    if not prefix:
        return bool(AMOUNT.fullmatch(before.rstrip("*_) \t")) and label[0] in DOLLAR_PREFIXES)
    if prefix == "-":  # could also be subtraction
        return bool(amount and label[0] in DOLLAR_PREFIXES)
    if prefix in ("–", "—", "|"):
        return bool(amount)
    return bool(re.match(r"[\w\s(*_,.（—–-]", prefix) and re.search(r"(?:^|[\s*_])[^\W\d_]{2,}", prefix))
