"""Render simple inline math in answer text without evaluating TeX."""

import html
import re
from html.entities import name2codepoint

from markdown.inlinepatterns import AUTOMAIL_RE, AUTOLINK_RE, HTML_RE, InlineProcessor

# Consider adjacent, unescaped single dollars on the same line. A price
# cannot close a formula, and neither half of a display delimiter counts.
# After a space, "$p" or "$\alpha" opens a new expression rather than
# closing a span that started with a price earlier in the sentence.
_INLINE = re.compile(r"(?<![\\$])\$(?=([^\n$]{1,512})(?<!\\)\$(?![\d$])(?!(?<=\s\$)[\w\\]))")
# URL labels, including the text of auto-links, are literal even when
# they contain a pair of dollars that would be valid math in prose.
_TEXT = re.compile(r"(?i:https?://|mailto:)[^\s<>]+|(?<!\S)[^@\s<>]+@[^@\s<>]+|" + _INLINE.pattern)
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
    # Keep the price unless the overlap is prose between two supported
    # formulas, as in "$ 95% $ and $+2.50% $".
    if source[-1].isspace() and re.match(r"\s*[.\d]", source):
        following = _INLINE.match(match.string, match.end(1))
        if following:
            after = _INLINE.match(match.string, following.end(1))
            if render(following[1]) is not None or not after or render(after[1]) is None:
                return None
    return render(source)


# Markdown accepts almost any non-space text as an attribute name.
# Check every name, including those after an assignment. Brackets in
# a URL or a quoted title are values and must stay inside the tag.
_TAG = re.compile(
    r"""[a-zA-Z][\w:.-]*(?:\s+[\w:.-]+(?:\s*=\s*(?:"[^"]*"|'[^']*'|[^\s"'=<>]+))?)*"""
)


def _comparison(match) -> bool:
    """Keep prose that Markdown would otherwise turn into HTML attributes."""
    start, end = match.span()
    data = match.string
    body = match[0][1:-1].rstrip()
    tag = re.match(r"([a-zA-Z][\w:.-]*)[,;]?\s+", body)
    if not tag or body.endswith("/"):
        return False
    if not _TAG.fullmatch(body):
        return True

    # A numeric equation between comparisons can look like an unquoted
    # attribute, even with an attached citation: x<var and p=.05[0] and z>0.
    if not start or len(body.split()) < 3:
        return False
    if "=" in body:
        # Look for an equation between the two operands, including paired
        # estimates such as M=2.5 and SD=1.2. Keep quoted attributes intact.
        if '"' in body or "'" in body or not re.search(r"\s\w+\s*=\s*[+−-]?[.,]?\d\S*\s+\S", body):
            return False
        # A numeric first attribute immediately after a word can be
        # ordinary markup, e.g. Intro<p x=1 hidden>Paragraph.
        if start > 1 and data[start - 2:start].isalpha() and re.match(r"\w+\s*=", body[tag.end():]):
            return False
    elif (not data[start - 1].isalnum() or (start > 1 and data[start - 2:start].isalpha())
          or (len(tag[1]) > 1 and not re.search(r"\s\w$", body))):
        return False

    # Markdown stops at '>' even for '>='. The operand can itself start
    # with Markdown or math, so don't require a letter or number here.
    tail = data[end:]
    if not re.match(r"=?\s*[^\s<>=]", tail):
        return False
    # Preserve paired tags even with nested markup.
    following = re.search(rf"<(/?){re.escape(tag[1])}(?=[\s>])", tail, re.I)
    return not (following and following[1])


class InlineMathProcessor(InlineProcessor):
    """Scan formulas, HTML tags and bare comparisons in source order."""

    def __init__(self):
        # A match for a whole tag skips its quoted attributes, including
        # any '<' or '$' inside them. A formula similarly protects its own
        # operators. Keep group 1 for the formula source in _render_match.
        # Protect unmatched tag openers too. Otherwise hiding a later
        # formula can turn a literal '<word' into a tag in the HTML pass.
        super().__init__("|".join((_INLINE.pattern, AUTOLINK_RE, AUTOMAIL_RE, HTML_RE, r"<(?=[a-zA-Z])")))

    def handleMatch(self, match, data):
        start = match.start()
        if match[1] is None:
            if match[0] == "<" or _comparison(match):
                return "<", start, start + 1
            return None, None, None
        if _render_match(match, decode=True) is None:
            return None, None, None
        # Markdown escapes the protected literal. The sanitizer decides
        # whether it is prose, code, or part of a link destination.
        end = match.end(1) + 1
        return data[start:end], start, end


def render_statistics(text: str) -> str:
    """Escape a decoded text node, allowing only generated sub/sup markup."""
    parts = []
    end = 0
    for match in _TEXT.finditer(text):
        # An unmatched price or malformed expression must not consume
        # the opening dollar of the next valid expression.
        if match[1] is None or match.start() < end:
            continue
        rendered = _render_match(match)
        if rendered is not None:
            parts.extend((html.escape(text[end:match.start()], quote=False), rendered))
            end = match.end(1) + 1
    return "".join(parts) + html.escape(text[end:], quote=False)
