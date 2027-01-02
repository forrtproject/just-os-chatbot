"""Keep Markdown code fences consistent in answers and source excerpts."""

import re


# The closer may be longer, but must use the same character. Do not
# backtrack into a shorter opener when there is no matching closer.
FENCE = (
    r"^ {0,3}(?P<fence>(?P<mark>[`~])(?P=mark){2,})(?!(?P=mark))"
    r"(?!(?<=`)[^\n]*`)"  # An inline backtick span cannot introduce a block.
    r"(?P<body>[^\n]*\n(?s:.*?))^ {0,3}(?P=fence)(?P=mark)*[ \t]*(?=\r?$)"
)


def normalize_fences(text: str) -> str:
    """Python-Markdown needs identical delimiters at column zero."""
    return re.sub(FENCE, r"\g<fence>\g<body>\g<fence>", text, flags=re.M)
