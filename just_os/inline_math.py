"""Identify mathematical bars before counting Markdown table columns."""

import re


# Look ahead so a price cannot consume the opening dollar of the next formula.
# A dollar immediately before another amount starts a new price, as in $20|A|$.50.
DOLLARS = re.compile(
    r"(?<![\\$])\$\$(?s:.*?)\$\$"
    r"|(?<![\\$])\$(?=([^$\n]+)(?<!\\)\$(?![\d$]|[.,]\d)(?!(?<=\s\$)[\w\\]))"
)
SINGLE_CURRENCY = "ABCHJLNRS"
DOLLAR_PREFIXES = {"US", "CA", "Can", "AU", "NZ", "HK", "SG", "NT", "MX", "Mex", "BR", "USD", "CAD", "AUD", "NZD"}
CURRENCY_CODE = rf"(?:[{SINGLE_CURRENCY}]|{'|'.join(sorted(DOLLAR_PREFIXES))})"
CURRENCY = re.compile(rf"(?<!\w){CURRENCY_CODE}$")
AMOUNT = re.compile(r"(?:\d[\d.,]*|[.,]\d+)[kKmMbB]?(?![\w.,])")


def mask_math_bars(text: str) -> str:
    """Replace bars inside formulas with spaces, preserving source offsets."""
    if "|" not in text or "$" not in text:
        return text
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
            body = body.strip()
            before, after = text[max(0, left - 4):left], text[right:right + 1]
            # Currency suffixes and stand-alone dollar cells can surround
            # a complete column: US$|Plan|CA$ and |$|Plan [1]|$|.
            if CURRENCY.search(before):
                continue
            if body.startswith("|") and body.endswith("|") and (before.endswith("|") or after == "|"):
                continue
            if AMOUNT.match(body):
                if "|" not in body:
                    # The next dollar can open a formula after a fee.
                    continue
                # A result such as 2|x| = Y ends in a variable, not a unit.
                last = body.rpartition("|")[2].strip()
                if CURRENCY.search(last) and not re.search(r"[=+<>≤≥≠≈±−×÷*/^_\\-]", last):
                    continue
                if body.endswith("|") and after.isalnum():
                    continue
        parts.extend((text[start:left], text[left:right].replace("|", " ")))
        start = right
    return "".join(parts) + text[start:]
