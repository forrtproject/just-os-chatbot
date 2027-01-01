"""Rules every FORRT-page answer must follow, enforced in code (the answer model is not trusted to).

- links:     a link or email must appear in the pages the model read; others are removed (the words stay)
- citations: 【1】 -> [1]; numbers that point to no page are removed
- dates:     "upcoming" next to a date before today is flagged (ForrtPages then asks for one rewrite)
- language:  English answer to a non-English question (or the reverse) is flagged (same)
Measured on 226 simulated questions (docs/evaluation.md): without these rules Llama 3.1 8B answered
non-English questions in English, invented forrt.org links and called past events upcoming.
"""

import re
from datetime import date
from typing import Any, Callable, Collection, Dict, Iterable, List, Optional, Set, Tuple
from urllib.parse import urlparse

from just_os import messages as msg

URL_BODY = r"(?:\([^\s()\]<>\"'`]*\)|[^\s)\]<>\"'`])+"
URL_IN_TEXT = re.compile(rf"https?://{URL_BODY}")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# [label](url), [label](<url>), each optionally with a title: "t", 't' or (t), after a space or a line
# break. The URL may hold one level of brackets: [x](https://en.wikipedia.org/wiki/A_(b)), [x](javascript:f(1))
MD_LINK = re.compile(
    r"\[([^\]\n]+)\]\(\s*"
    r"(?:<([^<>\n]*)>|((?:[^()\s]|\([^()\s]*\))+))"
    r"""(?:\s+(?:"[^"]*"|'[^']*'|\([^()]*\)))?\s*\)"""
)
AUTOLINK = re.compile(r"<((?:https?://|mailto:)[^>\s]+)>")
# Match whole links before looking for bare URLs. A URL can be the label of a Markdown link.
# Keep ]( protected even when the label has nested brackets that MD_LINK cannot parse.
LINK_OR_BARE = re.compile(
    rf"{MD_LINK.pattern}|{AUTOLINK.pattern}|<a\b[^>]*>(?s:.*?)</a>|"
    rf"(?P<bare>(?<!\]\()(?<![<\w/]){URL_IN_TEXT.pattern})",
    re.I,
)
# Every URL left after the link passes, whatever precedes it: a Markdown link the patterns above do not
# parse ([a [b]](url), a quote inside the title...) must not keep a URL outside the allowlist, while
# preserving balanced parentheses and unmatched '(' in valid URLs.
ANY_URL = re.compile(rf"(?:https?://|mailto:){URL_BODY}", re.I)
UPCOMING = re.compile(r"upcoming|coming up|will (take place|be held|happen)|register now|save the date|"
                      r"is open for registration|bevorstehend|kommende|próxim|aankomend|em breve|即将", re.I)
MONTHS = {m: i for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july", "august",
                                       "september", "october", "november", "december"], 1)}


def question_language(text: str) -> Optional[str]:
    """ISO code of the question's language, or None when the detector is not sure (messages.confident_language)."""
    return msg.confident_language(text)


def language_name(code: Optional[str]) -> str:
    """'nl' -> 'Dutch'; unknown -> 'the language of the question'."""
    if not code:
        return "the language of the question (English if unsure)"
    try:
        from lingua import IsoCode639_1, Language
        return Language.from_iso_code_639_1(getattr(IsoCode639_1, code.upper())).name.title()
    except Exception:
        return "the language of the question"


def wrong_language(answer: str, question_code: Optional[str]) -> Optional[str]:
    """Name of the answer's language when it is English for a non-English question, or the reverse.
    Other mismatches (Dutch vs German...) are too noisy to detect on short answers."""
    text = URL_IN_TEXT.sub(" ", re.sub(r"\[[^\]]*\]\([^)]*\)", " ", answer))
    if len(text.split()) < 12:
        return None
    if not question_code:  # the question's language is not known: nothing to compare
        return None
    got = msg.detect_language(text)
    if got and got != question_code and "en" in (got, question_code):
        return language_name(got)
    return None


# ---------- links ----------

def clean_url(url: str) -> str:
    url = re.sub(r"\\([_*~#\[\]()])", r"\1", url.strip())
    return url.rstrip(".,;:!?*'\"")


def url_key(url: str) -> str:
    url = clean_url(url)
    if url.lower().startswith("mailto:"):
        return url.lower()
    p = urlparse(url if "://" in url else "https://" + url)
    host = p.netloc.lower()
    host = host[4:] if host.startswith("www.") else host
    return f"{host}{p.path.rstrip('/')}" + (f"?{p.query}" if p.query else "")


def allowed_keys(pages: Iterable[Dict[str, Any]], *, strict: bool = False) -> Set[str]:
    keys = set() if strict else {url_key("https://forrt.org/")}
    for p in pages:
        if p["url"]:
            keys.add(url_key(p["url"]))
        text = p.get("excerpt", "")
        keys |= {url_key(u) for u in URL_IN_TEXT.findall(text)}
        keys |= {f"mailto:{e.lower()}" for e in EMAIL.findall(text)}
    return keys if strict else keys | {k.split("?")[0] for k in keys}


def autolink(text: str) -> str:
    """Bare URLs as Markdown autolinks (<url>), so the page shows them as links: the answer models write
    "join here: https://join.slack.com/..." and Markdown leaves a bare URL as plain text. Links already
    in [label](url) or <url> are left as they are; a trailing full stop or bracket stays outside."""
    def wrap(match: re.Match) -> str:
        raw = match.group("bare")
        if not raw:
            return match.group(0)
        url = clean_url(raw)
        return f"<{url}>" + raw[len(url):]

    return LINK_OR_BARE.sub(wrap, text)


def strip_unsupported_links(text: str, pages: List[Dict[str, Any]], *, strict: bool = False) -> Tuple[str, List[str]]:
    keys = allowed_keys(pages, strict=strict)
    removed: List[str] = []
    kept: List[str] = []

    def ok(url: str) -> bool:
        k = url_key(url)
        return k in keys or (not strict and k.split("?")[0] in keys)

    def md(m: re.Match) -> str:
        # An autolink inside a link label would render a nested anchor, leaving an empty one in browsers.
        label = AUTOLINK.sub(r"\1", m.group(1))
        url = (m.group(2) if m.group(2) is not None else m.group(3)).strip()
        if not url.lower().startswith(("http://", "https://", "mailto:")):
            # javascript:, data:, relative links...: the page would not show them, keep the label
            return "" if label.lower().startswith(("http", "www.")) else label
        if not ok(url):
            removed.append(clean_url(url))
            return "" if label.lower().startswith(("http", "www.")) else label
        url = clean_url(url)
        kept.append(f"[{label}](<{url}>)" if re.search(r"\s", url) else f"[{label}]({url})")  # title dropped
        return f"\x00{len(kept) - 1}\x00"

    def auto(m: re.Match) -> str:
        if not ok(m.group(1)):
            removed.append(clean_url(m.group(1)))
            return ""
        kept.append(f"<{clean_url(m.group(1))}>")
        return f"\x00{len(kept) - 1}\x00"

    def remaining(m: re.Match) -> str:
        if not ok(m.group(0)):
            removed.append(clean_url(m.group(0)))
            return ""
        kept.append(m.group(0))
        return f"\x00{len(kept) - 1}\x00"

    text = MD_LINK.sub(md, text)
    text = AUTOLINK.sub(auto, text)
    text = ANY_URL.sub(remaining, text)
    text = re.sub(r"\(\s*\)|\[\s*\]", "", text)
    text = re.sub(r"\x00(\d+)\x00", lambda m: kept[int(m.group(1))], text)
    return autolink(text), removed


# ---------- citations ----------

PAGE_CODE = re.compile(r"(?<!`)(`+)(?!`).*?(?<!`)\1(?!`)|^~{3,}.*?^~{3,}[ \t]*$", re.S | re.M)


def page_prose(text: str, edit: Callable[[str], str]) -> str:
    """Apply a citation edit outside inline and fenced code, including in the saved Markdown."""
    parts = []
    start = 0
    for code in PAGE_CODE.finditer(text):
        parts.extend((edit(text[start:code.start()]), code[0]))
        start = code.end()
    parts.append(edit(text[start:]))
    return "".join(parts)


def page_markers(text: str, valid_ids: Collection[int]) -> str:
    return page_prose(text, lambda prose: _page_markers(prose, valid_ids))


def _page_markers(text: str, valid_ids: Collection[int]) -> str:
    """Keep only valid page markers, preserving indentation and Markdown links."""
    # Numeric Markdown reference IDs and bracketed numbers in a link label aren't citations.
    # Give them unambiguous Markdown so later edits and source-list requests can tell them apart.
    definitions = set(re.findall(r"^ {0,3}\[(\d+)\]:", text, re.M))
    if definitions:
        text = re.sub(
            r"(^ {0,3}|\])\[(\d+)\]",
            lambda m: f"{m[1]}[link-{m[2]}]" if m[2] in definitions else m[0],
            text, flags=re.M,
        )
    text = re.sub(
        r"\[((?:[^\[\]\n]|\[\d+\])+)\]\(",
        lambda m: "[" + m[1].replace("[", "&#91;").replace("]", "&#93;") + "](",
        text,
    )
    text = re.sub(r"【(\d+)(?:†[^】]*)?】", r"[\1]", text)
    text = re.sub(r"\s*\[(?:no|without|not)\b[^\]\n]{0,40}\b(?:page|citation|source|number)s?\b[^\]\n]{0,20}\]", "", text, flags=re.I)
    return re.sub(
        r"\[(\d+(?:\s*,\s*\d+)*)\](?!\()",
        lambda m: "".join(f"[{int(n)}]" for n in m[1].split(",") if int(n) in valid_ids),
        text,
    )


def clean_citations(text: str, n_pages: int) -> str:
    return page_markers(text, range(1, n_pages + 1))


# ---------- dates ----------

def dates_in(text: str) -> List[date]:
    found: List[date] = []
    month = "(" + "|".join(MONTHS) + r")"
    patterns = [
        (rf"(\d{{1,2}})(?:\s*[–-]\s*\d{{1,2}})?\s+{month},?\s+(\d{{4}})",
         lambda m: (int(m.group(3)), MONTHS[m.group(2).lower()], int(m.group(1)))),
        (rf"{month}\s+(\d{{1,2}})(?:\s*[–-]\s*\d{{1,2}})?,?\s+(\d{{4}})",
         lambda m: (int(m.group(3)), MONTHS[m.group(1).lower()], int(m.group(2)))),
        (r"(\d{4})-(\d{2})-(\d{2})", lambda m: (int(m.group(1)), int(m.group(2)), int(m.group(3)))),
    ]
    for pattern, parts in patterns:
        for m in re.finditer(pattern, text, re.I):
            try:
                found.append(date(*parts(m)))
            except ValueError:
                pass
    return found


def past_events_called_upcoming(text: str, today: date) -> List[str]:
    """Sentences that say 'upcoming' (or similar) next to a date before today."""
    return [s.strip()[:160] for s in re.split(r"(?<=[.!?])\s+|\n+", text)
            if UPCOMING.search(s) and any(d < today for d in dates_in(s))]
