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
NEXT_AMOUNT = re.compile(r"[ \t]*[+−-]?(?:\d|[.,]\d)")
CELL_END = re.compile(r"[ \t]*(?:\||\r?$)", re.M)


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
            if not first or AMOUNT.match(first):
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
                following = DOLLARS.match(text, right - 1) if body.endswith("|") else None
                if following and (text[right].strip() or CELL_END.match(text, following.end(1) + 1)):
                    continue
                if body.endswith("|") and CELL_END.match(text, right) and (
                    before.rstrip().endswith("|") or re.search(r"\s\[\d+\]", body)
                ):
                    continue
        parts.extend((text[start:left], text[left:right].replace("|", " ")))
        start = right
    return "".join(parts) + text[start:]
