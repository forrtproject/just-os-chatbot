"""Identify Markdown code spans without treating nested list items as code."""

import re
from typing import Iterable

from bs4 import BeautifulSoup

from just_os.sanitize import render_markdown


# Fences can contain multiple paragraphs. Inline code ends at a paragraph boundary.
FENCE = r"^ {0,3}(?P<fence>`{3,}|~{3,})(?P<body>[^\n]*\n(?s:.*?))^ {0,3}(?P=fence)[ \t]*(?=\r?$)"
PAGE_CODE = re.compile(
    FENCE + r"|(?<![\\`])(?:\\\\)*(?P<ticks>`+)(?!`)(?:[^\n]|\n(?!\s*\n))*?(?<!`)(?P=ticks)(?!`)",
    re.M,
)


def flush_left_fences(text: str) -> str:
    """Python-Markdown requires both fences at column zero. Leave the code itself unchanged."""
    return PAGE_CODE.sub(lambda m: m["fence"] + m["body"] + m["fence"] if m["fence"] else m[0], text)


INDENTED = re.compile(r"^(?: {0,3}> ?)*(?: {4}|\t)[^\r\n]+", re.M)


def render_answer(text: str) -> str:
    """Use the same block and list rules for identifying code and rendering citations."""
    return render_markdown(flush_left_fences(text), extensions=["tables", "fenced_code"])


def _inline_openings(text: str) -> set[int]:
    """Ask the renderer which backticks open code without changing any fences."""
    def mark(m):
        return m[0] if m["fence"] else f"{m[0]}\ue000{m.end()}\ue001"

    tagged = re.sub(FENCE + r"|`+", mark, text, flags=re.M)
    tree = BeautifulSoup(render_answer(tagged), "html.parser")
    return {int(n) for code in tree.select("code")
            for n in re.findall(r"^\ue000(\d+)\ue001", code.get_text())}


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
        tagged = INDENTED.sub(lambda m: f"{m[0]}\ue000{m.start()}", text)
        tree = BeautifulSoup(render_answer(tagged), "html.parser")
        offsets = {int(n) for code in tree.select("pre code")
                   for n in re.findall(r"\ue000(\d+)$", code.get_text(), re.M)}
        spans.extend(m for m in INDENTED.finditer(text) if m.start() in offsets)
        spans.sort(key=lambda m: m.start())
    return spans
