"""Identify Markdown code spans without treating nested list items as code."""

import re
from typing import Iterable

from bs4 import BeautifulSoup

from just_os.inline_math import CELL_BREAK, mask_math_bars
from just_os.markdown_fences import FENCE, normalize_fences
from just_os.sanitize import render_markdown


# Fences can contain multiple paragraphs. Inline code ends at a paragraph boundary.
PAGE_CODE = re.compile(
    FENCE + r"|(?<![\\`])(?:\\\\)*(?P<ticks>`+)(?!`)(?:[^\n]|\n(?!\s*\n))*?(?<!`)(?P=ticks)(?!`)",
    re.M,
)
# A space after ">" has a single reading here. With two, deeply nested quotes take exponential time.
INDENTED = re.compile(r"^(?: {0,3}>(?: {0,4}>)* ?)?(?: {4}|\t)[^\r\n]+", re.M)


# Dollars in code or a URL cannot delimit a formula, nor can bars in code separate cells.
NOT_MATH = re.compile(
    FENCE + r"|(?<![\\`])(?P<ticks>`+)(?!`)[^\n]*?(?<!`)(?P=ticks)(?!`)|(?i:https?)://[^\s|<>]+", re.M
)


def unused_mark(text: str) -> str:
    """A private-use marker that the text does not already contain."""
    mark = "\ue000"
    while mark in text:
        mark += "\ue000"
    return mark


def _render(text: str) -> str:
    return render_markdown(normalize_fences(text), extensions=["tables", "fenced_code"])


def render_answer(text: str) -> str:
    """Use the same block and list rules for identifying code and rendering citations.

    The Markdown table parser splits cells at every bar, including those in $2|x|$.
    Hide bars inside formulas until the table has been built.
    """
    if "|" not in text or "$" not in text:
        return _render(text)
    visible = NOT_MATH.sub(lambda m: re.sub(r"[$|]", "x", m[0]), text)
    bar = unused_mark(text)
    masked = mask_math_bars(visible)
    chars = list(text)
    # Markdown already keeps an escaped bar in its cell and drops the backslash.
    for match in CELL_BREAK.finditer(visible):
        if masked[match.end() - 1] == " ":
            chars[match.end() - 1] = bar
    return _render("".join(chars)).replace(bar, "|")


def _inline_openings(text: str) -> set[int]:
    """Ask the renderer which backticks open code without changing any fences."""
    tag = unused_mark(text)

    def mark(m):
        return m[0] if m["fence"] else f"{m[0]}{tag}{m.end()}\ue001"

    tree = BeautifulSoup(_render(re.sub(FENCE + r"|`+", mark, text, flags=re.M)), "html.parser")
    return {int(n) for code in tree.select("code")
            for n in re.findall(rf"^{tag}(\d+)\ue001", code.get_text())}


def code_spans(text: str) -> Iterable[re.Match]:
    """Four spaces can introduce either a code block or a paragraph inside a list.
    Tag indented lines in a throwaway copy so the Markdown block parser can distinguish them.
    """
    spans = []
    openings = None
    start = 0
    while match := PAGE_CODE.search(text, start):
        if match["ticks"] and "\n" in match[0]:
            # A heading, quote or separate list item can interrupt a span.
            if openings is None:
                openings = _inline_openings(text)
            if match.end("ticks") not in openings:
                # The apparent closer may itself open a real code span.
                start = match.end("ticks")
                continue
        spans.append(match)
        start = match.end()
    if INDENTED.search(text):
        tag = unused_mark(text)
        tagged = INDENTED.sub(lambda m: f"{m[0]}{tag}{m.start()}", text)
        tree = BeautifulSoup(_render(tagged), "html.parser")
        offsets = {int(n) for code in tree.select("pre code")
                   for n in re.findall(rf"{tag}(\d+)$", code.get_text(), re.M)}
        spans.extend(m for m in INDENTED.finditer(text) if m.start() in offsets)
        spans.sort(key=lambda m: m.start())
    return spans
