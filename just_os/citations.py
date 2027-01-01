"""Recognize source IDs in the writer’s Markdown before rendering can erase escapes.

The writer uses [cite:n]. Only validated markers receive temporary tags. History
and evaluation keep the existing [n] format, with numeric literals escaped.
"""

import re
from typing import Callable, Collection, Iterable, List, Optional

from markdown import Markdown
from markdown.blockprocessors import ReferenceProcessor


def with_parentheses(atom: str) -> str:
    """Match URL characters and balanced groups without eating a surrounding ')'."""
    part = atom
    for _ in range(4):
        part = rf"(?:{atom}|\({part}*\))"
    return part


DESTINATION = with_parentheses(r"[^()\s]")
MD_LABEL = r"\[((?:[^\[\]]|\[[^\[\]]*\])+)\]"
LINK_LABEL = re.compile(rf"{MD_LABEL}(\(|\s?\[([^\]]*)\])")
MD_LINK = re.compile(
    rf"{MD_LABEL}\(\s*"
    rf"(?:<([^<>\n]*)>|({DESTINATION}+))"
    r"""(?:\s+(?:"[^"]*"|'[^']*'|\([^()]*\)))?\s*\)"""
)
AUTOLINK = re.compile(r"<((?:https?://|mailto:)[^>\s]+)>")

# Fences can contain multiple paragraphs. Inline code ends at a paragraph boundary.
PAGE_CODE = re.compile(
    r"^ {0,3}(?P<fence>`{3,}|~{3,})(?P<body>[^\n]*\n(?s:.*?))^ {0,3}(?P=fence)[ \t]*$"
    r"|(?<![\\`])(?P<ticks>`+)(?!`)(?:[^\n]|\n(?!\s*\n))*?(?<!`)(?P=ticks)(?!`)",
    re.M,
)


def flush_left_fences(text: str) -> str:
    """Python-Markdown requires both fences at column zero. Leave the code itself unchanged."""
    return PAGE_CODE.sub(lambda m: m["fence"] + m["body"] + m["fence"] if m["fence"] else m[0], text)


INDENTED = re.compile(r"^(?: {0,3}> ?)*(?: {4}|\t)[^\n]+", re.M)


def code_spans(text: str) -> Iterable[re.Match]:
    """Four spaces can introduce either a code block or a paragraph inside a list.
    Tag indented lines in a throwaway copy so the Markdown block parser can distinguish them.
    """
    spans = list(PAGE_CODE.finditer(text))
    if INDENTED.search(text):
        tagged = INDENTED.sub(lambda m: f"{m[0]}\ue000{m.start()}", text)
        tree = Markdown().parser.parseDocument(tagged.expandtabs(4).split("\n"))
        offsets = {int(n) for code in tree.findall(".//pre/code")
                   for n in re.findall(r"\ue000(\d+)$", code.text or "", re.M)}
        spans.extend(m for m in INDENTED.finditer(text) if m.start() in offsets)
        spans.sort(key=lambda m: m.start())
    return spans


def reference_id(key: str) -> str:
    return re.sub(r"\s+", " ", key.lower())


# Protect complete constructs before scanning for numbers or URLs. Keeping an inline
# code span in place lets Markdown labels and line anchors work across the span.
INLINE = re.compile(r"<(a|code|pre)\b[^>]*>.*?</\1>|(?<!\\)\$[^$\n]+\$", re.I | re.S)
REFERENCE = re.compile(rf"{MD_LABEL}(?:\s?\[([^\]]*)\])?")


def edit_prose(text: str, edit: Callable[[str], str], *, links: bool = False,
               valid_ids: Optional[Collection[int]] = None) -> str:
    saved = []
    prefix = "\ue000"
    while prefix in text:
        prefix += "\ue000"

    def hide(value: str) -> str:
        saved.append(value)
        return f"{prefix}{len(saved) - 1}\ue001"

    parts = []
    start = 0
    for code in code_spans(text):
        if code.start() >= start:
            parts.extend((text[start:code.start()], hide(code[0])))
            start = code.end()
    parts.append(text[start:])
    prose = INLINE.sub(lambda m: hide(m[0]), "".join(parts))
    if links:
        def inline_link(m: re.Match) -> str:
            # Prevent a shortcut reference from creating a nested anchor inside a label.
            label = m[1].replace("[", "&#91;").replace("]", "&#93;")
            return hide(f"[{label}]" + m[0][m.end(1) - m.start() + 1:])

        prose = MD_LINK.sub(inline_link, prose)
        definitions = {m[1].strip().lower() for m in ReferenceProcessor.RE.finditer(prose)}
        if definitions:
            prose = ReferenceProcessor.RE.sub(lambda m: hide(m[0]), prose)

            def reference(m: re.Match) -> str:
                key = reference_id(m[2] or m[1])
                # A standalone valid [n] wins over a same-number shortcut definition.
                if key not in definitions:
                    return m[0]
                if m[2] is None and key.isdigit() and valid_ids is not None:
                    if int(key) in valid_ids:
                        return m[0]
                    return hide(f"[{key}][{key}]")
                return hide(AUTOLINK.sub(r"\1", m[0]))

            prose = REFERENCE.sub(reference, prose)
        prose = AUTOLINK.sub(lambda m: hide(m[0]), prose)
    prose = edit(prose)
    # A link label can itself contain protected inline code.
    for i in reversed(range(len(saved))):
        prose = prose.replace(f"{prefix}{i}\ue001", saved[i])
    return prose


# Only this token is linkable after Markdown rendering. Literal brackets, including
# escaped brackets and character entities, never become citations in the HTML pass.
TAG = re.compile("\ue002([0-9]+)\ue003")
NUMBERS = r"[0-9]{1,3}(?:[ \t]*[,;][ \t]*[0-9]{1,3})*"
MARKER = re.compile(
    rf"(?<!\\)(?:\[ *(?P<cite>cite: *)?(?P<plain>{NUMBERS}) *\](?!\()|"
    rf"【 *(?P<wide>{NUMBERS}) *(?:†[^】]*)?】)", re.I
)
INTERVAL = re.compile(r"\b(?:C[RI]?I|HDI|interval|range|bounds|limits)\b[\s*:=]*(?:of\s+)?$", re.I)
SOURCE_CUE = re.compile(r"\b(?:see|cf\.?|sources?|references?|pages?)\s*:?\s*$", re.I)


def tag(text: str, valid_ids: Collection[int]) -> str:
    """Resolve explicit citations and conservatively read older writer output."""
    def resolve(prose: str) -> str:
        prose = re.sub(r" *\[(?:no|without|not)\b[^\]\n]{0,40}\b(?:page|citation|source|number)s?\b[^\]\n]{0,20}\]", "", prose, flags=re.I)
        explicit = any(m["cite"] for m in MARKER.finditer(prose))

        def marker(m: re.Match) -> str:
            key = m["plain"] or m["wide"]
            ids = [int(n) for n in re.split("[,;]", key)]
            if m["plain"] and not m["cite"]:
                # A bare ascending pair can be an interval even if both endpoints
                # happen to be source IDs. Never partially consume a numeric range.
                pair = len(ids) == 2 and ids[0] <= ids[1] and "," in key
                before = prose[max(0, m.start() - 40):m.start()]
                if explicit or (pair and not SOURCE_CUE.search(before)) or (
                        len(ids) > 1 and (INTERVAL.search(before) or not all(i in valid_ids for i in ids))):
                    return r"\[" + m[0][1:-1] + r"\]"
            return "".join(f"\ue002{i}\ue003" for i in ids if i in valid_ids)

        return MARKER.sub(marker, prose)

    return edit_prose(text.replace("\ue002", "").replace("\ue003", ""), resolve, links=True, valid_ids=valid_ids)


def markdown(tagged: str, remap: Optional[dict] = None) -> str:
    """Write stable source numbers, collapsing adjacent repeated page markers."""
    if remap is None:
        return TAG.sub(r"[\1]", tagged)
    return re.sub(r"(\ue002([0-9]+)\ue003)(?:\1)*",
                  lambda m: f"[{remap[int(m[2])]}]" if int(m[2]) in remap else "", tagged)


def citation_ids(text: str, valid_ids: Collection[int]) -> List[int]:
    return [int(n) for n in TAG.findall(tag(text, valid_ids))]


def for_editor(markdown: str) -> str:
    """Canonical [n] in history becomes an explicit marker in the editing prompt."""
    return TAG.sub(r"[cite:\1]", tag(markdown, range(1000)))


def preview(raw: str) -> str:
    """Hide incomplete markers while streaming. Final numbering needs the full answer."""
    cut = raw.rfind("[")
    if cut != -1 and "]" not in raw[cut:]:
        raw = raw[:cut]
    return re.sub(r"\[cite:(\d+)\]", r"[\1]", raw, flags=re.I)
