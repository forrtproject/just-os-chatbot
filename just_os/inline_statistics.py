"""Readable plain text for a small subset of inline statistical notation."""

import re

# Match the whole expression between single, unescaped dollar signs. Keep the
# value as text so reported signs, leading zeros and precision cannot change.
_COMPARISON = re.compile(
    r"(?<![\\$])\$[ \t]*"
    r"(?:(M[ \t]+r|[pPrM]|SD)[ \t]*)?"
    r"(\\leq?|\\geq?|<=|>=|[<=>≤≥])[ \t]*"
    r"([+−-]?(?:[0-9]*\.[0-9]+|[0-9]+))[ \t]*\$(?!\$)"
)
_OPERATORS = {r"\le": "≤", r"\leq": "≤", "<=": "≤", r"\ge": "≥", r"\geq": "≥", ">=": "≥"}


def format_statistics(text: str) -> str:
    def comparison(match):
        label, operator, value = match.groups()
        return " ".join(part for part in (label, _OPERATORS.get(operator, operator), value) if part)

    return _COMPARISON.sub(comparison, text)
