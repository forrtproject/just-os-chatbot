"""Markdown code spans shared by answer rendering and citation parsing."""

import re

# An even number of backslashes leaves the opening delimiter unescaped.
# Inside code only an exact run of backticks closes the span. Inline code
# can wrap within a paragraph but cannot cross a blank line.
INLINE_CODE = re.compile(
    r"(?<![\\`])(?:\\\\)*(?P<ticks>`+)(?!`)(?:[^\n]|\n(?!\s*\n))*?(?<!`)(?P=ticks)(?!`)"
)
