"""Recognize source IDs in the writer’s Markdown before rendering can erase escapes.

The writer uses [cite:n]. Only validated markers receive temporary tags. History
and evaluation keep the existing [n] format, with numeric literals escaped.
"""

import re
from typing import Callable, Collection, List, Optional

from markdown.blockprocessors import ReferenceProcessor
from markdown.inlinepatterns import ReferenceInlineProcessor

from just_os.citation_code import code_spans, unused_mark
from just_os.citation_math import AMOUNT, INLINE, SOURCE_MARK, cell_breaks, price_with_source, read_marks


def nested(atom: str, delimiters: str) -> str:
    """Match a character or bounded, balanced groups in a label or destination."""
    left, right = map(re.escape, delimiters)
    part = atom
    for _ in range(4):
        part = rf"(?:{atom}|{left}{part}*{right})"
    return part


# Keep Unicode paths, but stop at sentence punctuation even without a following space.
# A dash may belong to a path, but after a trailing slash or between two
# addresses it separates the URL from the following prose. A following
# formula may already be hidden by edit_prose when the autolinker runs.
URL_CHAR = (
    r"""(?:[^\s\u2060()\[\]<>|"'`，。！？、；：…（）“”‘’《》「」『』【】〈〉〔〕［］—–]"""
    r"|(?<!/)[—–](?!https?://|mailto:|[(*_]*(?:\ue000+math|\$(?!\s)[^$\n]+(?<!\s)\$)))"
)
# Keep a literal unmatched '(' in a path, but leave '(see note)' outside it.
URL_BODY = rf"(?:{nested(URL_CHAR, '()')}|\((?![^()\s]*\s[^()\n]*\)))+"
URL_IN_TEXT = re.compile(rf"(?:(?<=<)https?://[^<>\s]+(?=>)|https?://{URL_BODY})", re.I)

DESTINATION = nested(r"(?:\\[^\s]|[^()\s\\])", "()")
LABEL_CHAR = nested(r"(?:\\.|[^\[\]\\])", "[]")
MD_LABEL = rf"\[({LABEL_CHAR}+)\]"
MD_LINK = re.compile(
    rf"{MD_LABEL}\(\s*"
    rf"(?:<([^<>\n]*)>|({DESTINATION}+))"
    r"""(?:\s+(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\([^()]*\)))?\s*\)"""
)
AUTOLINK = re.compile(r"<((?:https?://|mailto:)[^>\s]+)>", re.I)


def reference_id(key: str) -> str:
    return re.sub(r"\s+", " ", key.lower())


def literal_label(label: str) -> str:
    """Keep brackets in link labels literal even if the destination is removed."""
    return re.sub(r"\\?([\[\]])", lambda m: f"&#{ord(m[1])};", label)


def split_label(label: str) -> tuple[str, str]:
    """Take citations out of a link label: [Study [cite:1]](url) is a link and a citation."""
    code = [m.span() for m in code_spans(label)]
    cited = [m for m in MARKER.finditer(label) if m["cite"] and not any(a <= m.start() < b for a, b in code)]
    for m in reversed(cited):
        label = label[:m.start()] + label[m.end():]
    return label.strip() if cited else label, " " * bool(cited) + "".join(m[0] for m in cited)


def reference_links(prose, definitions):
    """Consume a second bracket only if it names a definition. In [1] [guide][2],
    [guide] can still start a link even though it follows another bracket."""
    start = 0
    for label in re.finditer(MD_LABEL, prose):
        if label.start() < start:
            continue
        suffix = ReferenceInlineProcessor.RE_LINK.match(prose, label.end())
        key = reference_id((suffix and suffix[1]) or label[1])
        if suffix and key not in definitions:
            suffix, key = None, reference_id(label[1])
        if key not in definitions:
            continue
        end = suffix.end() if suffix else label.end()
        yield label, suffix, key, end
        start = end


def protect_references(prose, definitions, hide, valid_ids):
    parts, start = [], 0
    explicit = any(m["cite"] for m in MARKER.finditer(prose))
    for label, suffix, key, end in reference_links(prose, definitions):
        link, cited = prose[label.start():end], ""
        # Legacy writers may use [n] as both a source and a link ID. With
        # explicit tokens, a numeric shortcut can only refer to its definition.
        if not suffix and key.isdigit() and valid_ids is not None:
            if not explicit and int(key) in valid_ids:
                continue
            link = f"[{key}][{key}]"
        elif suffix and valid_ids is not None:
            text, cited = split_label(label[1])
            link = f"[{literal_label(text)}]{suffix[0]}" if text or not cited else ""
        parts.extend((prose[start:label.start()], hide(AUTOLINK.sub(r"\1", link)) + cited if link else cited.strip()))
        start = end
    return "".join(parts) + prose[start:]


def edit_cells(edit: Callable[[str], str], text: str) -> str:
    """A currency sign in one Markdown cell cannot close a span in another."""
    if "$" not in text:
        return edit(text)
    parts = []
    start = 0
    for end in cell_breaks(text):
        parts.append(edit(text[start:end]))
        parts.append("|")
        start = end + 1
    parts.append(edit(text[start:]))
    return "".join(parts)


def edit_prose(text: str, edit: Callable[[str], str], *, links: bool = False,
               valid_ids: Optional[Collection[int]] = None, mask_inline: bool = True) -> str:
    saved = []
    prefix = unused_mark(text)

    def hide(value: str, kind: str = "") -> str:
        token = f"{prefix}{kind}{len(saved)}\ue001"
        saved.append((token, value))
        return token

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
        return hide(m[0], "math" if m[0].startswith("$") else "")

    prose = "".join(parts)
    if links:
        def inline_link(m: re.Match) -> str:
            # An autolink or a shortcut reference inside a label must not
            # create a second anchor on routes without an allowlist check.
            label, cited = AUTOLINK.sub(r"\1", m[1]), ""
            if valid_ids is not None:
                label, cited = split_label(label)
                label = literal_label(label)
            if cited and not label:
                return cited.strip()
            return hide(f"[{label}]" + m[0][m.end(1) - m.start() + 1:]) + cited

        prose = MD_LINK.sub(inline_link, prose)
        definitions = {reference_id(m[1].strip()) for m in ReferenceProcessor.RE.finditer(prose)}
        if definitions:
            prose = ReferenceProcessor.RE.sub(lambda m: hide(m[0]), prose)

            prose = protect_references(prose, definitions, hide, valid_ids)
        prose = AUTOLINK.sub(lambda m: hide(m[0]), prose)
        if "$" in prose:
            # A bare URL must stay visible to the autolinker, but a dollar
            # in its path cannot start or end a formula in adjacent prose.
            dollar = hide("$")
            prose = URL_IN_TEXT.sub(lambda m: m[0].replace("$", dollar), prose)
    prose = edit(edit_cells(lambda cell: INLINE.sub(inline, cell), prose) if mask_inline else prose)
    # A link label can itself contain protected inline code.
    for token, value in reversed(saved):
        prose = prose.replace(token, value)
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
DOLLAR = re.compile("\\$|math[0-9]+\ue001")  # edit_prose may have paired a dollar already
SOURCE_CUE = re.compile(r"\b(?:see|cf\.?|sources?|references?|pages?)\s*:?\s*$", re.I)
EMPHASIS = re.compile(r"(?<![\w\\*_])(\*{1,3}|_{1,3})(?!\s)([^*\n]+?)(?<!\s)\1(?![\w*_])")


def legacy_group(m: re.Match, ids: List[int], valid_ids: Collection[int]) -> bool:
    """Accept complete groups only. Older writers put ascending pairs after
    claims or links, while the same digits in a formula or interval are data.
    """
    # The words that decide are close by. Reading a whole line for each group takes quadratic time.
    before = m.string[max(0, m.start() - 1000):m.start()].rpartition("\n")[2]
    before = EMPHASIS.sub(r"\2", before)
    if not all(i in valid_ids for i in ids) or VALUE_CUE.search(before) or before.rstrip().endswith("="):
        return False
    if len(ids) != 2 or ids[0] > ids[1] or ";" in m[0] or SOURCE_CUE.search(before):
        return True
    if "$" in before and AMOUNT.fullmatch(before.rsplit("$", 1)[1].rstrip("*_) \t")):
        return True
    # A protected link ends in the placeholder delimiter. A pair on its own
    # or following a value/operator has no evidence of being a citation.
    return bool(re.search(r"(?:[^\W\d_]|\))\s+$|[\ue001\u3040-\u30ff\u3400-\u9fff]\s*$", before))


def tag(text: str, valid_ids: Collection[int], *, history: bool = False) -> str:
    """Resolve explicit citations and conservatively read older writer output."""
    def resolve(prose: str) -> str:
        prose = re.sub(r" *\[(?:no|without|not)\b[^\]\n]{0,40}\b(?:page|citation|source|number)s?\b[^\]\n]{0,20}\]", "", prose, flags=re.I)
        cited = [int(n) for m in MARKER.finditer(prose) for n in re.findall("[0-9]+", m["cite"] or "")]
        explicit, marked = bool(cited), any(n in valid_ids for n in cited)

        def marker(m: re.Match) -> str:
            key = m["cite"] or m["plain"] or m["wide"]
            ids = [int(n) for n in re.findall("[0-9]+", key)]
            if m["plain"]:
                if explicit or (history and not all(i in valid_ids for i in ids)) or (
                        len(ids) > 1 and not legacy_group(m, ids, valid_ids)):
                    # A possible formula stays as it is. The saved sources carry a mark.
                    line = prose.rfind("\n", 0, m.start()) + 1, (prose.find("\n", m.end()) + 1 or len(prose) + 1) - 1
                    if marked and DOLLAR.search(prose, line[0], m.start()) and DOLLAR.search(prose, m.end(), line[1]):
                        return m[0]
                    return r"\[" + m[0][1:-1] + r"\]"
            return "".join(f"\ue002{i}\ue003" for i in ids if i in valid_ids)

        return MARKER.sub(marker, prose)

    if "$" in text:
        text = read_marks(text, lambda source: f"[cite:{source[1:]}", str)
    return edit_prose(text.replace("\ue002", "").replace("\ue003", ""), resolve, links=True, valid_ids=valid_ids)


def markdown(tagged: str, remap: Optional[dict] = None) -> str:
    """Write stable source numbers, collapsing adjacent repeated page markers."""
    mark = SOURCE_MARK if "$" in tagged else ""

    def write(run: re.Match) -> str:
        ids = [int(n) for n in TAG.findall(run[0])]
        if remap is not None:
            ids = [remap[n] for i, n in enumerate(ids) if n in remap and (not i or ids[i - 1] != n)]
        return "".join(f"{mark}[{n}]" for n in ids)

    return re.sub(rf"(?:{TAG.pattern})+", write, tagged)


def without_marks(messages: List[dict]) -> List[dict]:
    """A model must not see the mark of a saved source, because it could copy it to another number."""
    return [{**m, "content": m["content"].replace(SOURCE_MARK, "")} if isinstance(m.get("content"), str) else m for m in messages]


def citation_ids(text: str, valid_ids: Collection[int]) -> List[int]:
    return [int(n) for n in TAG.findall(tag(text, valid_ids))]


def plain_markers(text: str, valid_ids: Collection[int]) -> str:
    """Write every citation as [n] and no other number, such as the index in $x[2]$."""
    return TAG.sub(r"[\1]", re.sub(r"\\?\[(?=\d+\\?\])", "［", tag(text, valid_ids)))


def for_editor(markdown: str, valid_ids: Collection[int]) -> str:
    """Only IDs from the saved snapshot may become explicit editing instructions."""
    return TAG.sub(r"[cite:\1]", tag(markdown, valid_ids, history=True))


HALF_OPEN = re.compile(r"\[[\s\d.,;+−∞-]+\)")  # [0, 1) has no closing bracket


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
        for token in re.finditer(r"(?<!\\)[`\[\]]|^ {0,3}~~~|\n[ \t]*\r?\n", prose, re.M):
            if token[0].startswith("\n"):
                depth = 0  # Markdown labels cannot span paragraphs
            elif token[0] == "]":
                depth = max(0, depth - 1)
            elif HALF_OPEN.match(prose, token.start()):
                continue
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
