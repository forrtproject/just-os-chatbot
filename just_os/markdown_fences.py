"""Keep Markdown code fences consistent in answers and source excerpts."""

import re


# The closer may be longer, but must use the same character. Do not
# backtrack into a shorter opener when there is no matching closer.
# A fence inside a quotation must stay inside it, but its lines can space
# their markers differently. A marker can be followed by one extra space.
QUOTE = r"(?: {0,3}>)+"
INDENT = r"(?(quote) {0,4}| {0,3})"
FENCE = (
    rf"^(?P<quote>{QUOTE})?{INDENT}"
    r"(?P<fence>(?P<mark>[`~])(?P=mark){2,})(?!(?P=mark))"
    r"(?!(?<=`)[^\n]*`)"  # An inline backtick span cannot introduce a block.
    rf"(?P<body>[^\n]*\n(?:(?(quote){QUOTE})[^\n]*\n)*?)(?(quote){QUOTE}){INDENT}"
    r"(?P=fence)(?P=mark)*[ \t]*(?=\r?$)"
)


def _normalize(m: re.Match) -> str:
    quote = m["quote"]
    if not quote:
        return f"{m['fence']}{m['body']}{m['fence']}"
    # Python-Markdown reads fences only at the top level. Within a
    # quotation, show the same code as an indented block.
    marker = re.compile(rf"(?: {{0,3}}>){{1,{quote.count('>')}}} ?")
    lines = [marker.sub("", line, count=1) for line in m["body"].splitlines()[1:]]
    return "\n".join([quote, *(f"{quote}     {line}" for line in lines), quote])


def normalize_fences(text: str) -> str:
    """Python-Markdown needs identical delimiters at column zero."""
    return re.sub(FENCE, _normalize, text, flags=re.M)
