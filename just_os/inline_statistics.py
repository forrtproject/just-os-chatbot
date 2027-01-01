"""Render simple inline math in answer text without evaluating TeX."""

import html
import re
from html.entities import name2codepoint

from markdown.inlinepatterns import HTML_RE, InlineProcessor

_HTML = re.compile(HTML_RE, re.DOTALL)

# Consider adjacent, unescaped single dollars on the same line. A price
# cannot close a formula, and neither half of a display delimiter counts.
# After a space, "$p" or "$\alpha" opens a new expression rather than
# closing a span that started with a price earlier in the sentence.
_INLINE = re.compile(r"(?<![\\$])\$(?=([^\n$]{1,512})(?<!\\)\$(?![\d$])(?!(?<=\s\$)[\w\\]))")
_SYMBOLS = {name: chr(value) for name, value in name2codepoint.items() if 0x391 <= value <= 0x3FF}
_SYMBOLS.update({
    "le": "≤", "leq": "≤", "ge": "≥", "geq": "≥", "lt": "<", "gt": ">",
    "ne": "≠", "neq": "≠", "approx": "≈", "sim": "∼", "equiv": "≡",
    "times": "×", "cdot": "·", "div": "÷", "pm": "±", "mp": "∓",
    "infty": "∞", "to": "→", "rightarrow": "→", "in": "∈", "propto": "∝",
    "varepsilon": "ε", "varphi": "φ", "vartheta": "ϑ", "varrho": "ϱ",
    " ": " ", ",": " ", ";": " ", ":": " ", "!": "",
})
_COMMAND = re.compile(r"\\([A-Za-z]+|.)")
_SCRIPT = re.compile(r"(?<=\w|[)}])([_^])(?:\{([+\-−\w.,% ]+)\}|([^\W_])(?![^\W_]))")
_OPERATOR = re.compile(r"[<>=≤≥≠≈∼≡×·÷→∈∝]")
_NUMBER = re.compile(r"[+−-]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+−-]?\d+)?(?:\s*%)?")
_ARITHMETIC = re.compile(r"(?:\b[^\W_]|[\d)])\s*[+−*/-]\s*(?:[^\W_]\b|[\d(])")


def _formula(source: str) -> str | None:
    # Recognize syntax rather than a vocabulary of statistic names. Reject
    # unsupported commands and groups as a whole. Never parse numbers as floats.
    value = re.sub(r"\\(?:text|mathrm)\{([\w %\-]+)\}", r"\1", source.replace(r"\%", "%"))
    value = _COMMAND.sub(lambda m: _SYMBOLS.get(m[1], m[0]), value)
    value = value.replace("<=", "≤").replace(">=", "≥").replace("!=", "≠")
    plain = _SCRIPT.sub("", value)
    # An operator may stand alone between two terms in prose.
    if _OPERATOR.fullmatch(value) or value in ("±", "∓"):
        return html.escape(value, quote=False)
    if not value or _OPERATOR.fullmatch(value[-1]) or value[-1] in "+-−/±∓":
        return None
    # Asterisks after a number can denote significance.
    if value.endswith("*") and not re.search(r"\d\*+$", value):
        return None
    if value.count("(") != value.count(")") or value.count("[") != value.count("]"):
        return None
    if "_" in plain:
        return None
    if not re.fullmatch(r"[\w\s.,;%()\[\]|+−±∓*/∞<>=≤≥≠≈∼≡×·÷→∈∝-]+", plain):
        return None
    # Prose about a price can itself contain an operator, e.g. a sample
    # size or a price range. Require numeric-leading spans to be math.
    if value[0].isdigit() and (value.endswith((",", ";")) or re.search(r"\b[a-z]{2,}\b", plain)):
        return None
    # A range inside prose (e.g. "from 5-10") does not make the span math.
    arithmetic = _ARITHMETIC.search(value) and not re.search(r"\b[a-zA-Z]{2,}\b", plain)
    if not (len(value) == 1 and value.isalpha() or plain != value or _OPERATOR.search(value)
            or _NUMBER.fullmatch(value) or arithmetic or re.search(r"[|±∓∞α-ωΑ-Ω]", value)):
        return None

    def script(match):
        tag = "sup" if match[1] == "^" else "sub"
        return f"<{tag}>{match[2] or match[3]}</{tag}>"

    # Only insert fixed tags into escaped text.
    value = _OPERATOR.sub(r" \g<0> ", value)
    return _SCRIPT.sub(script, html.escape(" ".join(value.split()), quote=False))


def _render_match(match, *, decode=False) -> str | None:
    def render(source):
        return _formula((html.unescape(source) if decode else source).strip())

    source = match[1]
    # A price and the following math can share a candidate delimiter.
    # Prefer the complete formula after the space, regardless of its first
    # symbol. Both Markdown and the HTML pass must choose the same pair.
    if source[-1].isspace() and re.match(r"\s*[.\d]", source):
        following = _INLINE.match(match.string, match.end(1))
        if following and (not following[1][-1].isspace() or render(following[1]) is not None):
            return None
    return render(source)


class ComparisonProcessor(InlineProcessor):
    """Protect the '<' in x<b [1] and z>0 before Markdown consumes a 'b' tag."""

    def __init__(self):
        # Match whole tags so a comparison inside a quoted attribute is skipped.
        super().__init__(HTML_RE)

    def handleMatch(self, match, data):
        start, end = match.span()
        body = match[0][1:-1].rstrip()
        # Only reinterpret a single-letter variable followed by prose and
        # another operand (or an inline formula). Prefer real HTML when
        # there are quoted attributes, assignments or a matching end tag.
        if (not start or not data[start - 1].isalnum()
                or not re.match(r"[a-zA-Z][,;:]?\s+", body)
                or not (body.endswith("$") or (len(body.split()) >= 3 and re.search(r"\s\w$", body)))
                or re.search(r"""["']|\s[\w:-]+\s*=""", body)):
            return None, None, None
        tail = data[end:]
        if not re.match(r"\s*[+−-]?(?:\w|\.\d)", tail) or re.match(rf"[^<]*</{body[0]}\s*>", tail, re.I):
            return None, None, None
        return "<", start, start + 1


class InlineMathProcessor(InlineProcessor):
    """Protect math from HTML, emphasis and escapes until the sanitizer sees it."""

    def __init__(self):
        super().__init__(_INLINE.pattern)

    def handleMatch(self, match, data):
        start, end = match.start(), match.end(1) + 1
        # Let Markdown handle attributes inside a complete HTML tag.
        # A preceding inequality such as x<y does not open a tag.
        opening = data.rfind("<", 0, start)
        tag = _HTML.match(data, opening) if opening >= 0 else None
        if tag and tag.end() >= end:
            return None, None, None
        if _render_match(match, decode=True) is None:
            return None, None, None
        # Return literal text. Markdown still escapes it and the sanitizer
        # decides whether this is prose, code, or part of a link destination.
        return data[start:end], start, end


def render_statistics(text: str) -> str:
    """Escape a decoded text node, allowing only generated sub/sup markup."""
    parts = []
    end = 0
    for match in _INLINE.finditer(text):
        # An unmatched price or malformed expression must not consume
        # the opening dollar of the next valid expression.
        if match.start() < end:
            continue
        rendered = _render_match(match)
        if rendered is not None:
            parts.extend((html.escape(text[end:match.start()], quote=False), rendered))
            end = match.end(1) + 1
    return "".join(parts) + html.escape(text[end:], quote=False)
