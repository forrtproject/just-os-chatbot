"""Identify Markdown code spans without treating nested list items as code."""

import re
from typing import Iterable

from bs4 import BeautifulSoup

from just_os.sanitize import render_markdown


# Fences can contain multiple paragraphs. Inline code ends at a paragraph boundary.
PAGE_CODE = re.compile(
    r"^ {0,3}(?P<fence>`{3,}|~{3,})(?P<body>[^\n]*\n(?s:.*?))^ {0,3}(?P=fence)[ \t]*(?=\r?$)"
    r"|(?<![\\`])(?:\\\\)*(?P<ticks>`+)(?!`)(?:[^\n]|\n(?!\s*\n))*?(?<!`)(?P=ticks)(?!`)",
    re.M,
)


def flush_left_fences(text: str) -> str:
    """Python-Markdown requires both fences at column zero. Leave the code itself unchanged."""
    return PAGE_CODE.sub(lambda m: m["fence"] + m["body"] + m["fence"] if m["fence"] else m[0], text)


INDENTED = re.compile(r"^(?: {0,3}> ?)*(?: {4}|\t)[^\r\n]+", re.M)


def render_answer(text: str) -> str:
    """Use the same block and list rules for identifying code and rendering citations."""
    return render_markdown(flush_left_fences(text), extensions=["tables", "fenced_code"])


def code_spans(text: str) -> Iterable[re.Match]:
    """Four spaces can introduce either a code block or a paragraph inside a list.
    Tag indented lines in a throwaway copy so the Markdown block parser can distinguish them.
    """
    spans = list(PAGE_CODE.finditer(text))
    if INDENTED.search(text):
        tagged = INDENTED.sub(lambda m: f"{m[0]}\ue000{m.start()}", text)
        tree = BeautifulSoup(render_answer(tagged), "html.parser")
        offsets = {int(n) for code in tree.select("pre code")
                   for n in re.findall(r"\ue000(\d+)$", code.get_text(), re.M)}
        spans.extend(m for m in INDENTED.finditer(text) if m.start() in offsets)
        spans.sort(key=lambda m: m.start())
    return spans
