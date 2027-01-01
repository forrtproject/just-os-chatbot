"""Render simple inline math in answer text without evaluating TeX."""

import html
import re
from html.entities import name2codepoint

# Consider adjacent, unescaped single dollars on the same line. A price
# cannot close a formula, and neither half of a display delimiter counts.
_INLINE = re.compile(r"(?<![\\$])\$(?=([ \t]?)(?!\s)([^\n$]{1,512})(?<![\\\s])\1\$(?![\d$]))")
_SYMBOLS = {name: chr(value) for name, value in name2codepoint.items() if 0x391 <= value <= 0x3FF}
_SYMBOLS.update({
    "le": "≤", "leq": "≤", "ge": "≥", "geq": "≥", "lt": "<", "gt": ">",
    "ne": "≠", "neq": "≠", "approx": "≈", "sim": "∼", "equiv": "≡",
    "times": "×", "cdot": "·", "div": "÷", "pm": "±", "mp": "∓",
    "infty": "∞", "to": "→", "rightarrow": "→", "in": "∈", "propto": "∝",
    "varepsilon": "ε", "varphi": "φ", "vartheta": "ϑ", "varrho": "ϱ",
    "%": "%", " ": " ", ",": " ", ";": " ", ":": " ", "!": "",
})
_COMMAND = re.compile(r"\\([A-Za-z]+|.)")
_SCRIPT = re.compile(r"(?<=\w|[)}])([_^])(?:\{([+\-−\w., ]+)\}|([^\W_])(?![^\W_]))")
_OPERATOR = re.compile(r"[<>=≤≥≠≈∼≡×·÷→∈∝]")
_NUMBER = re.compile(r"[+−-]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+−-]?\d+)?")
_ARITHMETIC = re.compile(r"(?:\b[^\W_]|[\d)])\s*[+−*/-]\s*(?:[^\W_]\b|[\d(])")


def _formula(source: str) -> str | None:
    # Recognize syntax rather than a vocabulary of statistic names. Reject
    # unsupported commands and groups as a whole. Never parse numbers as floats.
    value = re.sub(r"\\(?:text|mathrm)\{([\w ]+)\}", r"\1", source)
    value = _COMMAND.sub(lambda m: _SYMBOLS.get(m[1], m[0]), value)
    value = value.replace("<=", "≤").replace(">=", "≥").replace("!=", "≠")
    plain = _SCRIPT.sub("", value)
    if value.endswith(("<", ">", "=")) or "_" in plain:
        return None
    if not re.fullmatch(r"[\w\s.,%()\[\]|+−±∓*/∞<>=≤≥≠≈∼≡×·÷→∈∝-]+", plain):
        return None
    if not (len(value) == 1 and value.isalpha() or plain != value or _OPERATOR.search(value)
            or _NUMBER.fullmatch(value) or _ARITHMETIC.search(value) or re.search(r"[|%±∓∞α-ωΑ-Ω]", value)):
        return None

    def script(match):
        tag = "sup" if match[1] == "^" else "sub"
        return f"<{tag}>{match[2] or match[3]}</{tag}>"

    # Only insert fixed tags into escaped text.
    value = _OPERATOR.sub(r" \g<0> ", value)
    return _SCRIPT.sub(script, html.escape(" ".join(value.split()), quote=False))


def render_statistics(text: str) -> str:
    """Escape a decoded text node, allowing only generated sub/sup markup."""
    parts = []
    end = 0
    for match in _INLINE.finditer(text):
        # An unmatched price or malformed expression must not consume
        # the opening dollar of the next valid expression.
        if match.start() < end:
            continue
        rendered = _formula(match[2])
        if rendered is not None:
            parts.extend((html.escape(text[end:match.start()], quote=False), rendered))
            end = match.end(2) + len(match[1]) + 1
    return "".join(parts) + html.escape(text[end:], quote=False)
