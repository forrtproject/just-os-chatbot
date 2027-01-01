"""Recognize source IDs in the writer’s Markdown before rendering can erase escapes.

The writer uses [cite:n]. Only validated markers receive temporary tags. History
and evaluation keep the existing [n] format, with numeric literals escaped.
"""

import re
from typing import Callable, Collection, Iterable, List, Optional

from bs4 import BeautifulSoup
from markdown.blockprocessors import ReferenceProcessor
from markdown.inlinepatterns import ReferenceInlineProcessor

from just_os.sanitize import render_markdown


def nested(atom: str, delimiters: str) -> str:
    """Match a character or bounded, balanced groups in a label or destination."""
    left, right = map(re.escape, delimiters)
    part = atom
    for _ in range(4):
        part = rf"(?:{atom}|{left}{part}*{right})"
    return part


DESTINATION = nested(r"(?:\\[^\s]|[^()\s\\])", "()")
LABEL_CHAR = nested(r"(?:\\.|[^\[\]\\])", "[]")
MD_LABEL = rf"\[({LABEL_CHAR}+)\]"
LINK_LABEL = re.compile(rf"{MD_LABEL}(\(|\s?\[([^\]]*)\])")
MD_LINK = re.compile(
    rf"{MD_LABEL}\(\s*"
    rf"(?:<([^<>\n]*)>|({DESTINATION}+))"
    r"""(?:\s+(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\([^()]*\)))?\s*\)"""
)
AUTOLINK = re.compile(r"<((?:https?://|mailto:)[^>\s]+)>")

# Fences can contain multiple paragraphs. Inline code ends at a paragraph boundary.
PAGE_CODE = re.compile(
    r"^ {0,3}(?P<fence>`{3,}|~{3,})(?P<body>[^\n]*\n(?s:.*?))^ {0,3}(?P=fence)[ \t]*$"
    r"|(?<![\\`])(?:\\\\)*(?P<ticks>`+)(?!`)(?:[^\n]|\n(?!\s*\n))*?(?<!`)(?P=ticks)(?!`)",
    re.M,
)


def flush_left_fences(text: str) -> str:
    """Python-Markdown requires both fences at column zero. Leave the code itself unchanged."""
    return PAGE_CODE.sub(lambda m: m["fence"] + m["body"] + m["fence"] if m["fence"] else m[0], text)


INDENTED = re.compile(r"^(?: {0,3}> ?)*(?: {4}|\t)[^\n]+", re.M)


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


def reference_id(key: str) -> str:
    return re.sub(r"\s+", " ", key.lower())


# URLs and explicit writer tokens are prose even between two dollar signs.
INLINE = re.compile(
    r"<(a|code|pre)\b[^>]*>.*?</\1>|\$\$.*?\$\$"
    r"|(?<![\\$])\$(?!\s)(?P<math>(?:(?!\[ *cite:|https?://)[^$\n])+)"
    r"(?<![\\\s(\[{])\$(?![\d$])", re.I | re.S
)
# An amount may carry a unit or rate, e.g. $500美元 or $20/year.
AMOUNT = re.compile(r"(?:\d[\d.,]*|[.,]\d+)(?:/\w+|\s*[^\W\d_]{2,})?[+*_)]*\s*")


def price_with_source(value: str) -> bool:
    """Keep dollar spans literal unless a saved citation leads into a price note.

    A second currency symbol can look like a math delimiter. Look for its
    surrounding prose without trying to recognize every math operator.
    """
    marker = re.search(r"\[[0-9]{1,3}\]", value)
    if not marker or value[0].isalpha() or value.startswith("\\"):
        return False
    note = value[marker.end():]
    # A quoted symbol or a parenthesis that closes outside the span, as in
    # "Fee $500 [1] (in US$)." The first dollar may itself end a label (US$).
    if re.search(r"""(?:\s["'“‘]|[(（][^()（）]*)$""", note):
        return True
    # A cited price can be followed by a whole sentence before the next
    # currency symbol. Its wording, number format and language are arbitrary.
    before = value[:marker.start()]
    amount = AMOUNT.fullmatch(before)
    if amount and re.match(r"\s*[.,;:!?。！？；，]", note) and re.search(r"[^\W\d_]{2,}", note):
        return True
    label = re.search(r"(?<!\w)[A-Z]{1,3}$", note)
    if not label or (not amount and not re.search(r"[.,;:!?)]\s|\|", before)):
        return False
    # Require prose or a dash between the source and the currency label.
    # Neither a TeX command nor a factor in x[1] y is a prose word.
    prefix = note[:label.start()]
    return bool((amount and re.fullmatch(r"\s*[-–—]\s*", prefix))
                or re.search(r"(?:^|[\s*_])[^\W\d_]{2,}", prefix))


def literal_label(label: str) -> str:
    """Keep brackets in link labels literal even if the destination is removed."""
    return re.sub(r"\\?([\[\]])", lambda m: f"&#{ord(m[1])};", label)


def protect_references(prose, definitions, hide, valid_ids):
    """Consume a second bracket only if it names a definition. In [1] [guide][2],
    [guide] can still start a link even though it follows another bracket."""
    parts, start = [], 0
    for label in re.finditer(MD_LABEL, prose):
        if label.start() < start:
            continue
        suffix = ReferenceInlineProcessor.RE_LINK.match(prose, label.end())
        key = reference_id((suffix and suffix[1]) or label[1])
        if key not in definitions:
            continue
        end = suffix.end() if suffix else label.end()
        link = prose[label.start():end]
        # A standalone valid [n] wins over a same-number shortcut definition.
        if not suffix and key.isdigit() and valid_ids is not None:
            if int(key) in valid_ids:
                continue
            link = f"[{key}][{key}]"
        parts.extend((prose[start:label.start()], hide(AUTOLINK.sub(r"\1", link))))
        start = end
    return "".join(parts) + prose[start:]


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

    def inline(m: re.Match) -> str:
        if m["math"] and price_with_source(m["math"]):
            return m[0]
        return hide(m[0])

    prose = INLINE.sub(inline, "".join(parts))
    if links:
        def inline_link(m: re.Match) -> str:
            if valid_ids is None:
                return hide(m[0])
            # Prevent a shortcut reference from creating a nested anchor inside a label.
            label = literal_label(m[1])
            return hide(f"[{label}]" + m[0][m.end(1) - m.start() + 1:])

        prose = MD_LINK.sub(inline_link, prose)
        definitions = {m[1].strip().lower() for m in ReferenceProcessor.RE.finditer(prose)}
        if definitions:
            prose = ReferenceProcessor.RE.sub(lambda m: hide(m[0]), prose)

            prose = protect_references(prose, definitions, hide, valid_ids)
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
EXPLICIT = r"cite: *[0-9]{1,3}(?:[ \t]*[,;][ \t]*(?:cite: *)?[0-9]{1,3})*"
MARKER = re.compile(
    rf"(?<!\\)(?:\[ *(?:(?P<cite>{EXPLICIT})|(?P<plain>{NUMBERS})) *\](?!\()|"
    rf"【 *(?P<wide>{NUMBERS}) *(?:†[^】]*)?】)", re.I
)
# A label or unfinished predicate introduces a value or sequence of values.
# A mention of a scale earlier in a claim does not govern the citation after it.
VALUE_CUE = re.compile(
    r"\b(?:(?:CIs?|CrIs?|HDIs?|intervals?|ranges?|bounds?|limits?|scale|vector|array)"
    r"(?:\s+(?:of|from))?|is|are|was|were|equals?|approximately|about)\b[\s*:=]*"
    r"(?:\[[^]\n]*\]\s*(?:,|and|or|to|vs\.?)\s*)*$", re.I
)
SOURCE_CUE = re.compile(r"\b(?:see|cf\.?|sources?|references?|pages?)\s*:?\s*$", re.I)


def legacy_group(m: re.Match, ids: List[int], valid_ids: Collection[int]) -> bool:
    """Accept complete groups only. Older writers put ascending pairs after
    claims or links, while the same digits in a formula or interval are data.
    """
    before = m.string[m.string.rfind("\n", 0, m.start()) + 1:m.start()]
    if not all(i in valid_ids for i in ids) or VALUE_CUE.search(before) or before.rstrip().endswith("="):
        return False
    if len(ids) != 2 or ids[0] > ids[1] or ";" in m[0] or SOURCE_CUE.search(before):
        return True
    # A protected link ends in the placeholder delimiter. A pair on its own
    # or following a value/operator has no evidence of being a citation.
    return bool(re.search(r"(?:[^\W\d_]|\*\*|\))\s+$|[\ue001\u3040-\u30ff\u3400-\u9fff]\s*$", before))


def tag(text: str, valid_ids: Collection[int], *, history: bool = False) -> str:
    """Resolve explicit citations and conservatively read older writer output."""
    def resolve(prose: str) -> str:
        prose = re.sub(r" *\[(?:no|without|not)\b[^\]\n]{0,40}\b(?:page|citation|source|number)s?\b[^\]\n]{0,20}\]", "", prose, flags=re.I)
        explicit = any(m["cite"] for m in MARKER.finditer(prose))

        def marker(m: re.Match) -> str:
            key = m["cite"] or m["plain"] or m["wide"]
            ids = [int(n) for n in re.findall("[0-9]+", key)]
            if m["plain"]:
                if explicit or (history and not all(i in valid_ids for i in ids)) or (
                        len(ids) > 1 and not legacy_group(m, ids, valid_ids)):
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


def for_editor(markdown: str, valid_ids: Collection[int]) -> str:
    """Only IDs from the saved snapshot may become explicit editing instructions."""
    return TAG.sub(r"[cite:\1]", tag(markdown, valid_ids, history=True))


def preview(raw: str) -> str:
    """Hide incomplete markers while streaming. Final numbering needs the full answer."""
    cut = raw.rfind("[")
    if cut != -1 and "]" not in raw[cut:] and "\n" not in raw[cut:]:
        raw = raw[:cut]

    if "cite:" not in raw.lower():
        return raw

    def display(prose: str) -> str:
        # Complete links and code have been masked. An unfinished label or code
        # span can still close in the next chunk, after the client has appended it.
        parts, start, depth = [], 0, 0
        for token in re.finditer(r"(?<!\\)[`\[\]]|^ {0,3}~~~|\n[ \t]*\n", prose, re.M):
            if token[0].startswith("\n"):
                depth = 0  # Markdown labels cannot span paragraphs
            elif token[0] == "]":
                depth = max(0, depth - 1)
            elif token[0] == "[":
                marker = MARKER.match(prose, token.start()) if not depth else None
                if marker and marker["cite"]:
                    parts.append(prose[start:token.start()])
                    if marker.end() == len(prose):
                        return "".join(parts)  # a following '(' would make this a link label
                    parts.extend(f"[{n}]" for n in re.findall("[0-9]+", marker["cite"]))
                    start = marker.end()
                depth += 1
            else:
                break
        return "".join(parts) + prose[start:]

    return edit_prose(raw, display, links=True)
