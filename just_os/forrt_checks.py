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
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple
from urllib.parse import urlparse

from markdown.blockprocessors import ReferenceProcessor

from just_os import citations, messages as msg
from just_os.citations import MD_LINK, AUTOLINK, LINK_LABEL, reference_id, edit_prose

# Keep Unicode paths, but stop at sentence punctuation even without a following space.
# A dash may belong to a path, but after a trailing slash or between two
# addresses it separates the URL from the following prose.
URL_CHAR = r"""(?:[^\s()\[\]<>|"'`，。！？、；：…（）“”‘’《》「」『』【】〈〉〔〕［］—–]|(?<!/)[—–](?!(?:https?://|mailto:)))"""
# Keep a literal unmatched '(' in a path, but leave '(see note)' outside it.
URL_BODY = rf"(?:{citations.nested(URL_CHAR, '()')}|\((?![^()\s]*\s[^()\n]*\)))+"
TRAILING = ".,;:!?*'\""
URL_IN_TEXT = re.compile(rf"(?:(?<=<)https?://[^<>\s]+(?=>)|https?://{URL_BODY})", re.I)
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
BARE = re.compile(rf"(?<!\]\()(?<![<a-z0-9_/])([_*]{{0,3}})(https?://{URL_BODY})", re.I)
OPEN_EMPHASIS = re.compile(r"(?<![\w\\_*])(_{1,3}|\*{1,3})(?![\s_*])(?:(?!\1(?!\w)).)*$")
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
    return url.rstrip(TRAILING)


def url_key(url: str) -> str:
    url = clean_url(url)
    if url.lower().startswith("mailto:"):
        return url.lower()
    p = urlparse(url if "://" in url else "https://" + url)
    host = p.netloc.lower()
    host = host[4:] if host.startswith("www.") else host
    return f"{host}{p.path.rstrip('/')}" + (f"?{p.query}" if p.query else "")


def source_urls(pages: Iterable[Dict[str, Any]], *, strict: bool = False) -> Set[str]:
    urls = set() if strict else {"https://forrt.org/"}
    for p in pages:
        if p["url"]:
            urls.add(clean_url(p["url"]))
        text = p.get("excerpt", "")
        urls.update(clean_url(u) for u in URL_IN_TEXT.findall(text))
        urls.update(f"mailto:{e.lower()}" for e in EMAIL.findall(text))
    return urls


def autolink(text: str) -> str:
    """Bare URLs as Markdown autolinks (<url>), so the page shows them as links: the answer models write
    "join here: https://join.slack.com/..." and Markdown leaves a bare URL as plain text. Links already
    in [label](url) or <url> are left as they are; a trailing full stop or bracket stays outside."""
    def wrap(match: re.Match) -> str:
        emphasis, raw = match.groups()
        # Handle prose after a host or a handbook HTML page. Other path
        # segments can contain both dots and dashes, e.g. /osf.io—guide.
        prefix = re.match(r"https?://(?:[^/—–?#]+|[^?#]*\.html)(?=[—–])", raw, re.I)
        address = prefix[0] if prefix else raw
        # The opener may precede the whole phrase ("_see URL_"). Only a
        # matching delimiter can shorten a path containing underscores.
        opener = emphasis
        if not opener and re.search(r"[_*](?=[—–]|[.,;:!?]*$)", address):
            phrase = OPEN_EMPHASIS.search(match.string, match.string.rfind("\n", 0, match.start()) + 1, match.start())
            opener = phrase[1] if phrase else ""
        if opener:
            closing = re.search(rf"{re.escape(opener[::-1])}(?=[—–]|[.,;:!?]*$)", address)
            if closing:
                address = address[:closing.start()]
        address = address.rstrip(TRAILING)
        return f"{emphasis}<{clean_url(address)}>{raw[len(address):]}"

    return edit_prose(text, lambda prose: BARE.sub(wrap, prose), links=True)


def strip_unsupported_links(text: str, pages: List[Dict[str, Any]], *, strict: bool = False) -> Tuple[str, List[str]]:
    urls = source_urls(pages, strict=strict)
    keys = {url_key(u) for u in urls}
    if not strict:
        keys |= {k.split("?")[0] for k in keys}
    removed: List[str] = []
    kept: List[str] = []

    def ok(url: str) -> bool:
        k = url_key(url)
        return k in keys or (not strict and k.split("?")[0] in keys)

    def md(m: re.Match) -> str:
        # An autolink inside a link label would render a nested anchor, leaving an empty one in browsers.
        label = AUTOLINK.sub(r"\1", m.group(1))
        url = (m.group(2) if m.group(2) is not None else m.group(3)).strip()
        supported = url.lower().startswith(("http://", "https://", "mailto:"))
        if not supported or not ok(url):
            if supported:
                removed.append(clean_url(url))
            return "" if label.lower().startswith(("http", "www.")) else edit_prose(label, citations.literal_label)
        url = clean_url(url)
        if re.search(r"[\s()]", url):
            url = f"<{url}>"
        kept.append(f"[{label}]({url})")  # title dropped
        return f"\x00{len(kept) - 1}\x00"

    def remaining(m: re.Match) -> str:
        # Prefer the whole destination, then the longest allowed path before
        # a prose dash. The paper route may have already wrapped a bare URL.
        url = m[1] if m.re is AUTOLINK else m[0]
        suffix = ""
        if re.search("[—–]", url) and clean_url(url) not in urls and not ANY_URL.search(url, 1):
            for dash in reversed(list(re.finditer("[—–]", url))):
                if ok(url[:dash.start()]):
                    url, suffix = url[:dash.start()], url[dash.start():]
                    break
        if not ok(url):
            removed.append(clean_url(url))
            return ""
        if m.re is AUTOLINK or suffix:
            kept.append(f"<{clean_url(url)}>{suffix}")
        else:
            kept.append(url)
        return f"\x00{len(kept) - 1}\x00"

    # Remove rejected definitions together with their reference IDs. Leaving [Guide][1]
    # after stripping the URL would turn the link into an unrelated page citation.
    rejected = set()

    def check_definition(m: re.Match) -> str:
        url = m[2].strip("<>")
        if not url.lower().startswith(("http://", "https://", "mailto:")) or ok(url):
            return m[0]
        rejected.add(m[1].strip().lower())
        removed.append(clean_url(url))
        return ""

    if "]:" in text:
        text = edit_prose(text, lambda prose: ReferenceProcessor.RE.sub(check_definition, prose))
        if rejected:
            def unwrap(m: re.Match) -> str:
                if m[3] is not None and reference_id(m[3] or m[1]) in rejected:
                    return citations.literal_label(m[1])
                return m[0]

            text = edit_prose(text, lambda prose: LINK_LABEL.sub(unwrap, prose))
            # Numeric shortcuts also lose their definition. Keep their visible
            # label literal even when the same number is an available source.
            def shortcut(m: re.Match) -> str:
                return citations.literal_label(m[0]) if m[1] in rejected else m[0]

            text = edit_prose(text, lambda prose: re.sub(r"(?<!\\)\[([0-9]+)\]", shortcut, prose), links=True)

    text = MD_LINK.sub(md, text)
    # Freeze bare destinations while separators still have their original
    # context. Removing a rejected neighbour must not extend the first href.
    text = autolink(text)
    text = AUTOLINK.sub(remaining, text)
    text = ANY_URL.sub(remaining, text)
    text = edit_prose(text, lambda prose: re.sub(r"\(\s*\)|\[\s*\]", "", prose), links=True)
    text = re.sub(r"\x00(\d+)\x00", lambda m: kept[int(m.group(1))], text)
    return text, removed


# ---------- citations ----------

def clean_citations(text: str, n_pages: int) -> str:
    return citations.markdown(citations.tag(text, range(1, n_pages + 1)))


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
