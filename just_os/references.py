"""Small pure helpers for references: DOIs, links, licences, publication years.

No heavy imports, so ingestion scripts can use them too.
"""

import csv
import re
import unicodedata
import urllib.parse
from pathlib import Path
from typing import Dict, Iterator, Optional, Union

from just_os.claims import ABBREVIATION, NUMBER_LABEL, abbreviated, cited_claims as cited_claims, continues_label, last_words, unquoted

# A DOI is "10.<registrant>/<suffix>"; the suffix may contain almost anything
DOI_PATTERN = re.compile(r"10\.\d{4,9}/[^\s\"'<>]+", re.IGNORECASE)
TRAILING = ".,;:'\"!?"
PAIRS = {")": "(", "]": "["}

# CC BY (and SA), CC0 and public domain allow showing a passage (F4). Matched on licence_words(): lower case,
# separators as spaces, so "cc-by", "CC BY" and "Creative Commons Attribution" read alike
OPEN_LICENCE = re.compile(
    r"\bcc ?0\b|\bcc zero\b|\bpublic domain\b|\bcc by\b|\bccby\b|creative commons (attribution|zero|public domain)"
)
# Any of these in any licence field vetoes the quote: NC/ND variants, negations ("Not licensed under CC BY", "not open
# access", "I don't see any of these"), closed access and reserved rights
RESTRICTED = re.compile(
    r"\bnc\b|\bnd\b|non ?commercial|no ?deriv|\bnot\b|n['\u2019]t\b|\bclosed\b|\brights reserved\b|copyright|\u00a9"
)
# Free to read is not free to quote: the label of a FORRT cluster PDF never makes a passage quotable, and neither does
# the OpenAlex licence recorded next to it (scripts/convert_cluster_pdfs.py), which belongs to one open-access copy
# (best_oa_location), not necessarily to the PDF in FORRT's cluster folder
CLUSTER_PDF = re.compile(r"forrt cluster pdf")
GLOSSARY_TYPE = "FORRT Glossary"  # material_type of the glossary documents (scripts/build_glossary.py)

# Reference-list chunk: many "(2013)", "2013.", "et al.", "12(3)" or "123-130." per 100 words (eval/topic_map,
# SKIP_REFERENCE_CHUNKS); 14% of the index's chunks are reference lists or near-empty (docs/evaluation.md 3.27)
CITATION = re.compile(r"\(\d{4}[a-z]?\)|\b(19|20)\d{2}[a-z]?\.|et al\.|\b\d+\(\d+\)|\b\d{1,4}[–-]\d{1,4}\.")
CITATIONS_PER_100_WORDS = 4
MIN_WORDS = 25


def citation_density(text: str) -> float:
    """Citation patterns per 100 words."""
    return len(CITATION.findall(text)) / max(len(text.split()), 1) * 100


def is_reference_chunk(text: str) -> bool:
    """A reference list, author block or near-empty chunk."""
    return citation_density(text) > CITATIONS_PER_100_WORDS or len(text.split()) < MIN_WORDS


def plain_metadata(metadata: Dict) -> Dict:
    """Unwrap {"<doi_hash>": value} values: 10 documents of the current index were stored
    that way (issue #24, fixed in scripts/embed.py for new builds)."""
    return {
        key: next(iter(value.values()), None) if isinstance(value, dict) else value
        for key, value in metadata.items()
    }


def short_authors(creators: Optional[str]) -> str:
    """'A, B, C' → 'A et al.'; one or two authors stay as they are."""
    creators = " ".join(str(creators or "").split())
    if creators.count(",") + creators.count("&") + creators.count(" and ") <= 1:
        return creators
    return re.split(r",|&| and ", creators)[0].strip() + " et al."


def normalize_doi(text: Optional[str]) -> Optional[str]:
    """Return the bare, lower-case DOI in a string (URL, "doi:" prefix, ...) or None."""
    if not text:
        return None
    match = DOI_PATTERN.search(urllib.parse.unquote(str(text)))
    if not match:
        return None
    doi = match.group(0)
    # Strip trailing punctuation and unbalanced closing brackets, e.g. "(see 10.1/x)."
    while doi:
        last = doi[-1]
        if last in TRAILING:
            doi = doi[:-1]
        elif last in PAIRS and doi.count(last) > doi.count(PAIRS[last]):
            doi = doi[:-1]
        else:
            break
    return doi.lower()


def safe_url(url: Optional[str]) -> Optional[str]:
    """Only http(s) links may reach the page (no javascript: etc.)."""
    url = (url or "").strip()
    return url if re.match(r"https?://", url, re.I) else None


def is_forrt_url(link: str) -> bool:
    try:
        parts = urllib.parse.urlsplit(str(link or "").strip())
    except ValueError:
        return False
    return parts.scheme in ("http", "https") and ("." + (parts.hostname or "")).endswith(".forrt.org")


def _doi(metadata: Dict) -> Optional[str]:
    link = str(metadata.get("link_to_resource") or "")
    # A replication atlas URL may contain the DOI of the paper it describes.
    return normalize_doi(metadata.get("doi")) or (None if is_forrt_url(link) else normalize_doi(link))


def reference_url(metadata: Dict) -> Optional[str]:
    """https://doi.org/<doi> when there is a DOI, else the resource link if it is http(s)."""
    doi = _doi(metadata)
    if doi:
        return f"https://doi.org/{urllib.parse.quote(doi, safe='/:;()._-')}"
    return safe_url(metadata.get("link_to_resource"))


def normalize_url(url: Optional[str]) -> str:
    """A link for comparing: scheme and host in lower case, trailing slash stripped only from path; path, query and
    fragment keep their case. Malformed bracketed URLs fall back cleanly without raising. "" for no link."""
    url = str(url or "").strip()
    if not url:
        return ""
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return url.rstrip("/")
    if not parts.scheme or not parts.netloc:
        return url.rstrip("/")
    path = parts.path.rstrip("/")
    return urllib.parse.urlunsplit((parts.scheme.lower(), parts.netloc.lower(), path, parts.query, parts.fragment))


def document_key(metadata: Dict) -> str:
    """One key per paper, so chunks of the same paper share one reference number: the DOI, else the title, else (a
    web page or recommendation with neither) "url:" and its normalized link, so two untitled links stay apart."""
    title = re.sub(r"[^a-z0-9]", "", str(metadata.get("title") or "").lower())
    if doi := _doi(metadata):
        return doi
    if title:
        return title
    link = normalize_url(metadata.get("link_to_resource"))
    return f"url:{link}" if link else ""


def title_key(title: str) -> str:
    title = unicodedata.normalize("NFC", str(title or "")).casefold()
    return "".join(c for c in title if c.isalnum() or unicodedata.category(c).startswith("M"))


def forrt_citation_type(metadata: Dict) -> Optional[str]:
    """Group page copies across indexes without changing the material type used for quotation rights."""
    kind = metadata.get("material_type")
    if kind in FORRT_CONTENT_TYPES:
        return "FORRT page" if kind == LIVE_PAGE_TYPE else kind
    # The resource catalogue uses categories like "Reading, Article" even for FORRT's own pages.
    if is_forrt_url(metadata.get("link_to_resource")) and not (normalize_doi(metadata.get("work_doi")) or _doi(metadata)):
        return "FORRT page"
    return None


# Entries keep this title suffix when they are passed on as live pages.
GLOSSARY_ENTRY = re.compile(r"\(FORRT Glossary, [^)]*\)")
GLOSSARY_LANDING = re.compile(r"//(?:www\.)?forrt\.org/glossary(?:/[^/?#]+)?$")


def paper_key(metadata: Dict) -> str:
    """Prefer the audited version group. Distinct unaudited DOIs always retain distinct keys."""
    if kind := forrt_citation_type(metadata):
        # Several glossary terms may share a language's landing page.
        title = title_key(metadata.get("title"))
        link = normalize_url(metadata.get("link_to_resource"))
        if kind == GLOSSARY_TYPE or (
                GLOSSARY_LANDING.search(link) and GLOSSARY_ENTRY.search(str(metadata.get("title") or ""))):
            return f"{kind}:{link}:{title}"
        return f"{kind}:{link or _doi(metadata) or title}"
    if work := normalize_doi(metadata.get("work_doi")) or _doi(metadata):
        return "work:" + work
    return title_key(metadata.get("title")) or document_key(metadata)


def licence_words(text: Optional[str]) -> str:
    """A licence text for matching: lower case, with ASCII and Unicode hyphens/dashes, slashes, commas and brackets as spaces."""
    return " ".join(re.sub(r"[-_\u2010-\u2015\u2212\u00ad/,;:()\[\].]+", " ", str(text or "").lower()).split())


def licence_vetoes(text: Optional[str]) -> bool:
    """The text restricts or denies reuse (NC, ND, a negation, closed, reserved rights) or is a cluster PDF label."""
    words = licence_words(text)
    return bool(RESTRICTED.search(words) or CLUSTER_PDF.search(words))


# material types of the FORRT content index that are FORRT's own text (scripts/build_forrt_content.py)
FORRT_TEXTS = ("FORRT page", GLOSSARY_TYPE)
# A live page shares its stored copy's citation identity but has no licence to quote its text.
LIVE_PAGE_TYPE = "FORRT live page"
FORRT_CONTENT_TYPES = (*FORRT_TEXTS, "FORRT document", LIVE_PAGE_TYPE)


def passage_allowed(conditions_of_use: Union[str, Dict, None]) -> bool:
    """True for CC BY (and SA), CC0 and public domain; False for NC/ND, negated, closed or unknown licences and the
    FORRT cluster PDF label. A metadata dict is checked with metadata_passage_allowed."""
    if isinstance(conditions_of_use, dict):
        return metadata_passage_allowed(conditions_of_use)
    return bool(OPEN_LICENCE.search(licence_words(conditions_of_use))) and not licence_vetoes(conditions_of_use)


def metadata_passage_allowed(meta: Dict) -> bool:
    """A chunk's passage may be shown only when its conditions_of_use is itself an open licence (passage_allowed).
    licence and oa_status can only veto: closed access, NC/ND or a negation in either field denies the quote, but an
    open `licence` never allows one, since convert_cluster_pdfs records there the licence of an OpenAlex open-access
    copy, not of the cluster PDF in the index. So a cluster PDF shows no passage until its conditions_of_use is set
    to a licence checked for that copy."""
    meta = plain_metadata(meta or {})
    if meta.get("material_type") in FORRT_TEXTS:  # FORRT's own texts: the bot is a FORRT project (19 Dec 2026)
        return True
    if str(meta.get("oa_status") or "").strip().lower() == "closed":
        return False
    if any(licence_vetoes(meta.get(key)) for key in ("licence", "conditions_of_use")):
        return False
    return passage_allowed(str(meta.get("conditions_of_use") or ""))


EXCERPT_FORMAT = 2  # raised when the choice of quotes changes, so cached answers with older quotes are not sent again
SNIPPET_MAX = 300  # characters of the quote under a source
WORD = re.compile(r"[^\W\d_]+")
HAN = re.compile(r"[\u3400-\u9fff]")
# Common function words and generic paper vocabulary are weak evidence on their own.
WEAK = frozenset("""
    about after also analysis approach before been between both could data different during effects findings first
    example found from have including into more most much must often only other over paper papers process
    research researchers results show showed shown shows should some studies study such than that their them there these they
    this those through using were
    what when where which will with would your
    auch dass diese durch eine einen einer für haben nicht oder sind über wird werden
    como cuando donde entre estos para pero sobre esta avec dans pour sont
""".split())


MIN_LETTER_SHARE = 0.75  # below this a "sentence" is mostly numbers, links or table cells
SUPERSCRIPT = re.compile(r"<sup(?:>|\s)\s*([+−-]?\d+(?:(?:\s*[,–-]\s*|\s+)\d+)*)\s*</sup\b>?", re.I)
RAISED = str.maketrans("0123456789+−-", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁻")
# A citation after the full stop belongs to the sentence that precedes it. After a
# bracketed sentence, a capital or a year starts the next one.
RAISED_NUMBERS = r"(?:[ \t]*[⁺⁻]?[⁰¹²³⁴⁵⁶⁷⁸⁹]+(?:(?:\s*[,⁻–]\s*|\s+)[⁰¹²³⁴⁵⁶⁷⁸⁹]+)*)?"
SENTENCE_END = re.compile(
    rf"""[。！？؟।][）」』》】”’)"]*{RAISED_NUMBERS}"""
    rf"""|[.!?](?:["”’]|\)(?=\s+["“]?(?:[^\W\d_]|(?:19|20)\d\d(?:s|[–-]\d{{2,4}})?,?\s)))?{RAISED_NUMBERS}(?=\s|$)"""
)
# An unknown abbreviation can precede a lowercase word, unlike a start such as "p-hacking" or "eLife".
CONTINUES = re.compile(r"\s*(?![^\W\d_][-‐‑]|[a-z]+[A-Z])[^\W\d_A-Z]")
# "sample # 1." and "condition # A" continue a sentence, unlike "... ends. # 1 Methods".
NUMBER_SIGN = r"(?<=[\w,(][ \t])# +(?:\d|[A-Za-z]\b(?! [A-Z]))|# +\d[\d.]*(?:[^\d.\s]|\s+[*_]*[a-zà-ÿ\d(=&–-]|$)"
KEYWORD_LABEL = r"(?:key\s*words?|schlüsselwörter|palabras clave|mots[ -]clés)"
KEYWORDS = re.compile(rf"^{KEYWORD_LABEL}\b" + r"(?:\s*[:–-]|\s*$|(?:\s+[\w-]+){1,3}\s*[;·])", re.I)
KEYWORD_HEADING = re.compile(KEYWORD_LABEL + r"\s*:?", re.I)
SECTION_HEADING = re.compile(
    r"(?:\d+(?:\.\d+)*\.?\s+)?(?:introduction|background|methods?|materials and methods|results|discussion|conclusions?)\s*:?", re.I
)
FRONT_MATTER = re.compile(
    r"^(?:received|accepted|revised|published online|corresponding author|e-?mail|doi)\s*:|^©", re.I
)
AFFILIATION = re.compile(
    r"^(?:(?:[\d⁰¹²³⁴⁵⁶⁷⁸⁹]+|[a-z])(?:\s*[,;]\s*[\d⁰¹²³⁴⁵⁶⁷⁸⁹a-z]+)*\.?\s*)?"
    r"(?:department|faculty|school) of\b", re.I
)
INTEREST_LABEL = r"(?:(?:declaration of )?(?:competing|conflicts? of) interests?|declaration of interests?)(?: statement)?"
DISCLOSURE = re.compile(
    rf"^(?:{INTEREST_LABEL}\s*[:.]?\s*)?"
    r"(?:(?:the )?authors?|we|i)\s+(?:(?:have |has )?(?:declared?|disclosed?|certify)|(?:report|have|has) no)\b[^.!?]{0,100}"
    r"\b(?:competing interests?|conflicts? of interest|financial (?:ties|interests?|relationships?))\b"
    r"|^(?:there (?:are|is)|no)\s+(?:no\s+)?(?:competing interests?|conflicts? of interest)\b"
    rf"|^{INTEREST_LABEL}\s*[:.]?\s*(?:none\b|$)"
    rf"|^(?:{INTEREST_LABEL}|disclosure statement)\s*:"
    r"|^(?:disclaimer\b|(?:the authors|we) (?:thank|are grateful to)\b)", re.I
)


TERM_SEPARATORS = ",;·،、，；"


def _term_list(line: str, *, continuation: bool = False) -> bool:
    """Look for parallel short terms after a label or a wrapped list separator."""
    if not continuation:
        parts = re.split(r"[:：]\s*", line, maxsplit=1)
        if len(parts) != 2 or len(parts[0].split()) > 3:
            return False
        line = parts[1]
    # Require at least three actual terms, even when the line wraps after a comma.
    first = re.split(r"\.\s|[。！？]", line, maxsplit=1)[0]
    items = re.split(f"[{TERM_SEPARATORS}]", first.rstrip(" " + TERM_SEPARATORS))
    # Whitespace does not separate the words of a Chinese clause.
    if (not continuation and len(items) < 3) or any(len(HAN.findall(item)) > 8 for item in items):
        return False
    lengths = [len(item.split()) for item in items]
    # A list of short coordinated clauses can still report findings.
    if max(lengths[0], lengths[-1]) >= 3 and re.match(r"^\s*(and|or|und|et|y|e)\s", items[-1], re.I):
        return False
    return 0 < min(lengths) and max(lengths) <= 3


def _front_matter(line: str) -> bool:
    """Affiliations list short institution and location fields, not whole clauses."""
    if FRONT_MATTER.match(line):
        return True
    marker = AFFILIATION.match(line)
    return bool(marker and all(len(field.split()) <= 5 for field in re.split("[,;]", line[marker.end():])))


BRACKET_START = re.compile(r'\)\s+["“]?([^\W\d_])')


def _sentence_ends(text: str) -> Iterator[re.Match]:
    """Do not strand the rest of a citation or a name as the next candidate."""
    for end in SENTENCE_END.finditer(text):
        period = end.start() + 1
        recent = last_words(0, period)
        start = BRACKET_START.match(text, period)
        if start and start[1].islower():
            continue  # "(Smith et al.) found" continues
        if end.end() < len(text) and (
            ABBREVIATION.search(text, recent, period) or abbreviated(text, 0, period)
            or (text[end.start()] in ".!?" and (following := CONTINUES.match(text, end.end())) and following[0][-1].islower())
            # "Study No. 4" continues, but "The answer is no. We found" does not.
            or ((label := NUMBER_LABEL.search(text, recent, period)) and continues_label(label, text[period:].lstrip()))
        ):
            continue
        yield end


def _author_line(line: str) -> bool:
    """Names and initials before an identifier, as distinct from prose about ORCID."""
    names = re.split(r"\[|https?://|orcid\.org/", line, maxsplit=1, flags=re.I)[0]
    words = re.findall(r"[^\W\d_⁰¹²³⁴⁵⁶⁷⁸⁹]+", names)
    return len(words) >= 2 and all(w[0].isupper() or w in {"and", "de", "van", "von", "der"} for w in words)


def _without_title_and_byline(header: str) -> str:
    """Keep pre-abstract prose even when a title, bylines and publication dates follow it."""
    lines = header.splitlines()
    byline = False
    for i in reversed(range(len(lines))):
        # Ignore letter affiliation markers only when recognising metadata. Never
        # silently remove an exponent from prose that survives the header scan.
        line = re.sub(r"<sup>[a-z\d,*†‡§ ]{1,12}</sup>", "", lines[i], flags=re.I).strip(" \t#*_")
        if not line or _front_matter(line):
            lines[i] = ""
            continue
        if _author_line(line) and ":" not in line.split("http")[0]:
            byline = True
            lines[i] = ""
        elif byline:
            if line.endswith((".", "!")) or line.lower().startswith("summary"):
                break
            lines[i] = ""
            if i and not lines[i - 1].strip():
                break
    return "\n".join(lines)


def _split_bold_heading(match: re.Match) -> str:
    """A bold number or a few bold words can be part of a longer title."""
    heading, label, tail = match.groups()
    if SECTION_HEADING.fullmatch(label) or KEYWORD_HEADING.fullmatch(label) or label.rstrip(":").lower() == "abstract":
        return heading + "\n" + tail
    # Otherwise require prose after the bold span before treating it as a heading.
    end = next(_sentence_ends(tail), None)
    if end and any(c.isalpha() for c in label) and readable(clean_markdown(tail[:end.end()])):
        return heading + "\n" + tail
    return match[0]


# A table has no sentence to quote. Its rows would run together with the prose around it.
TABLE = re.compile(
    r"^(?:[^\n|]*\|[^\n]*\n)?[ \t>]*+(?:\|?[ \t]*+:?-+:?[ \t]*+(?:\|[ \t]*+:?-+:?[ \t]*+)+\|?|\|[ \t]*+:?-+:?[ \t]*+\|)[ \t]*+$(?:\n[^\n|]*\|[^\n]*)*", re.M
)
# "Abstract Screening" and "abstract reasoning" are terms, so "Abstract" is no label before them.
ABSTRACT_NOUN = re.compile(r"(?:screen|cod(?:ing|er)|select|sift|review|submi|book|length|format|text|level|quality|concept|reasoning|thinking|idea|art\b|algebra)", re.I)
SENTENCE_START = re.compile(r"(?:we|our|this|these|the|in|here|it|an?|as|to|although|while|when|many|most|recent)\b", re.I)
SUBJECT = re.compile(r"(?:we|our|it|although|while|when)\b", re.I)  # no title starts with these
ABSTRACT_PART = re.compile(r"(?:background|introduction|objectives?|aims?|purpose|methods?|results|conclusions?)\b\s*", re.I)
ABSTRACT_LABEL = re.compile(ABSTRACT_PART.pattern + r"[:.–—-]\s*\S", re.I)
SMALL_WORDS = frozenset("a an and as at by for from in of on or the to via vs with".split())


def _abstract_role(tail: str, following: str = "") -> str:
    """Tell a label before the text of an abstract from a title such as "Abstract Coding".

    "text" means that the word may belong to the sentence, so it has to stay."""
    if ABSTRACT_LABEL.match(tail):
        return "label"
    part = ABSTRACT_PART.match(tail)  # "Background Trials show", but not "Methods for open science"
    body = tail[part.end():] if part and not tail[part.end():][:1].islower() else tail
    first = re.split(r"[.:!?](?=\s|$)", body, maxsplit=1)[0]
    words = first.split()
    ends = len(first) < len(body)
    # A title is not joined to the line below it unless one of the two lines is clearly incomplete.
    wrapped = not ends and (following[:1].islower() or bool(words) and (words[-1].lower() in SMALL_WORDS or words[-1][-1] == ","))
    if ABSTRACT_NOUN.match(tail):
        sentence = ends and len(words) > 1 and words[1][0].islower() and words[1] not in SMALL_WORDS
        return "text" if wrapped or sentence else "title"
    if all(word.lower() in SMALL_WORDS or not word[0].islower() for word in words):
        return "title" if not wrapped else "label" if SENTENCE_START.match(tail) else "text"
    sentence = ends and (len(words) > 6 or (len(words) > 3 and words[1] not in SMALL_WORDS) or SENTENCE_START.match(tail))
    return "label" if wrapped or sentence or SUBJECT.match(tail) or len(words) > 12 else "title"


def _split_abstract(match: re.Match) -> str:
    """Text can follow the heading on its line."""
    tail = match[1]
    role = "title" if tail[0].islower() else _abstract_role(tail, match.string[match.end() + 1:match.end() + 200].lstrip(" \t"))
    return {"label": f"\nAbstract: {tail}", "text": f"\nAbstract {tail}", "title": match[0]}[role]


def passage_paragraphs(passage: str) -> Iterator[str]:
    """Keep prose separate from PDF headings and metadata before flattening Markdown."""
    passage = SUPERSCRIPT.sub(lambda m: m[1].translate(RAISED), passage.replace("\r\n", "\n"))
    # Line breaks may be flattened in previously saved chunks.
    passage = re.sub(r"<br\b(?:\s*/?>)?", " ", passage, flags=re.I)
    passage = re.sub(r"(?<=\S)[ \t]{2,}(?=#)", " ", passage)
    passage = re.sub(rf"(?<![ \t])[ \t]+(?=#{{1,6}} )(?!{NUMBER_SIGN})", "\n", passage)
    passage = TABLE.sub("\n\n", passage)
    passage = re.sub(r"^[ \t]*(?:-{3,}|={3,})[ \t]*$", "", passage, flags=re.M)  # a rule or an underlined title
    passage = re.sub(r"^#{1,6} +Abstract +(\S.*)$", _split_abstract, passage, flags=re.I | re.M)
    passage = re.sub(r"^(#{1,6} +\*\*([^*\n]+)\*\*) +(\S.*)$", _split_bold_heading, passage, flags=re.M)
    # The line break before a label may be flattened too. After a sentence, only a typical first word shows a label.
    passage = re.sub(
        r"(?<! )( {2,})(?:Abstract|ABSTRACT) +(?=([A-Z][^\n]{0,300})(?:\n[ \t]*(.))?)",
        lambda m: "\nAbstract: " if SENTENCE_START.match(m[2]) or ABSTRACT_LABEL.match(m[2]) or (
            m.string[max(0, m.start() - 1):m.start()] not in tuple(".!?:,\"”’)]⁰¹²³⁴⁵⁶⁷⁸⁹") and _abstract_role(m[2], m[3] or "") == "label") else m[0],
        passage)
    parts = re.split(r"^[ \t#*_]*abstract[ \t*_]*(?::[ \t*_]*|\r?$)", passage, flags=re.I | re.M)
    if len(parts) > 1:
        parts[0] = _without_title_and_byline(parts[0])
    paragraph = []
    previous_terms = ""
    for line in unquoted("\n\n".join(parts).splitlines()):
        line = line.strip()
        label = re.sub(r"[*_]", "", line).strip(" \t#")
        byline = "orcid.org/" in line.lower() and ("·" in line or _author_line(line))
        boundary = (not label or line.lstrip().startswith("#") or SECTION_HEADING.fullmatch(label)
                    or _front_matter(label) or byline)
        # A list can follow a separate heading or wrap after a separator.
        continuation = previous_terms and not boundary and (
            KEYWORD_HEADING.fullmatch(previous_terms)
            or (previous_terms[-1] in TERM_SEPARATORS and _term_list(label, continuation=True))
        )
        keywords = KEYWORDS.match(label) or continuation or _term_list(label)
        if boundary or keywords:
            if paragraph:
                yield " ".join(paragraph)
                paragraph = []
            if not label and KEYWORD_HEADING.fullmatch(previous_terms):
                continue
            previous_terms = ""
            if keywords:
                end = next(_sentence_ends(re.sub(r"[*_]", " ", line)), None)
                if not end:
                    previous_terms = label
                    continue
            elif line.startswith("#"):
                # Recover a complete sentence after a flattened heading. A section number
                # or a subtitle on its own must never be joined to the next paragraph.
                line = re.sub(r"^#+\s*[*_]*(?:\d+(?:\.\d+)*\.?\s+)?", "", line)
                ends = _sentence_ends(line)
                end = next(ends, None)
                if not end or not next(ends, None):
                    continue
            else:
                continue
            line = line[end.end():].lstrip("*_").strip()
        previous_terms = ""
        while DISCLOSURE.match(line.replace("*", "").replace("_", "")):
            end = next(_sentence_ends(re.sub(r"[*_]", " ", line)), None)
            line = line[end.end():].lstrip("*_").strip() if end else ""
        if line:
            paragraph.append(line)
    if paragraph:
        yield " ".join(paragraph)


def clean_markdown(text: str) -> str:
    """Plain text from converted-PDF Markdown: [text](link) -> text, no "( page-7-27)"
    anchors, no backslash escapes, single spaces."""
    # Markdown links keep their words and images go. An address can contain nested parentheses.
    address = r"\((?:[^()]|\((?:[^()]|\([^()]*\))*\))*\)"
    image = rf"!\[[^\]]*\]{address}"
    text = re.sub(rf"(?:(?<!\s)\s++)?(?:\[{image}\]{address}|{image})(?P<word>(?=[\w(\[“‘«„]))?", lambda m: "" if m["word"] is None else " ", text)
    text = re.sub(rf"\[([^\]]*)\]{address}", r"\1", text)
    # A remaining <sup> is an exponent or broken markup. readable() rejects it.
    text = re.sub(r"</?(?:sub|i|em|b|strong|u|span)\b[^<>]*>", "", text, flags=re.I)
    text = re.sub(r"\(\s*#?page-[\d-]+\s*\)", "", text)  # page anchors from the PDF converter
    text = re.sub(r"\\([\\()\[\]*_#.-])", r"\1", text)
    return " ".join(re.sub(r"[#*_|`]+", " ", text).split())


def _flattened_metadata(sentence: str) -> bool:
    """A linked catalogue label or a byline followed by a date can run into prose."""
    if ("orcid.org/" in sentence.lower() or "]:" in sentence) and _author_line(sentence):
        return True
    date = re.search(r"\b(?:19|20)\d{2}\b", sentence)
    if date:
        prefix = sentence[:date.start()]
        return prefix.count(",") >= 2 and _author_line(prefix)
    return False


def readable(sentence: str) -> bool:
    """A full sentence of words: starts with a capital letter or a digit (not mid-sentence)
    and at least MIN_LETTER_SHARE of its non-space characters are letters."""
    # Parenthetical years and reference numbers are not table cells. Keep them in the quote.
    prose = re.sub(r"\[[\d, –-]+\]|\([^()]*\b(?:19|20)\d{2}[a-z]?[^()]*\)", "", sentence)
    chars = [c for c in prose if not c.isspace()]
    first = sentence[:1]
    # A numbered list can start with a circled numeral. A raised citation belongs to earlier text.
    numbered = first.isnumeric() and first not in "⁰¹²³⁴⁵⁶⁷⁸⁹"
    return (
        len(prose) >= (14 if HAN.search(prose) else 40)
        and not re.search(r"</?sup\b", sentence, re.I)
        and not _flattened_metadata(prose)
        and not DISCLOSURE.match(sentence)
        and not KEYWORDS.match(sentence)
        and not _term_list(sentence)
        and (numbered or (first.isalpha() and not first.islower()))
        and sum(c.isalpha() for c in chars) >= MIN_LETTER_SHARE * len(chars)
    )


def _terms(text: str, aliases: Dict[str, str]) -> tuple[set, dict, set]:
    """Keep translated glossary names and distinctive identifiers separate from ordinary words."""
    # Keep a short prefix attached (pre-registration), but allow open-access / open access.
    tokens = WORD.findall(re.sub(r"\b(\w{1,3})[‐‑-](?=\w)", r"\1", text))
    words = {w.casefold() for w in tokens if (len(w) >= 4 or len(w) == 3 and w.isupper())
             and w.casefold() not in WEAK}
    identifiers = {w for w in tokens if len(w) >= 4 and re.search(r"[a-z][A-Z]", w)}
    text = text.casefold()
    if HAN.search(text):
        words.update(re.findall(r"(?=([\u3400-\u9fff]{2}))", text))
    names = {}
    for name, concept in aliases.items():
        if name in text and (HAN.search(name) or re.search(r"(?<!\w)" + re.escape(name) + r"(?!\w)", text)):
            names.setdefault(concept, set()).add(name)
    return words, names, identifiers


def _overlap(claim: tuple, sentence: tuple) -> int:
    """One ordinary word is weak evidence for a longer claim, even when it is a glossary term."""
    words, names, identifiers = claim
    terms, labels, entities = sentence
    shared = words & terms
    translations = sum(names[k] != labels[k] for k in names.keys() & labels.keys())
    # Count a shared stem once, including for different forms of the same word.
    stems = {w[:6] for w in words if len(w) >= 6} & {w[:6] for w in terms if len(w) >= 6}
    stems -= {w[:6] for w in shared}
    # Long cognates in different languages can differ by one letter (replication / Replikation).
    cognate = any(len(a) == len(b) >= 9 and a[:3] == b[:3] and a[:6] != b[:6]
                  and sum(x != y for x, y in zip(a, b)) == 1 for a in words - shared for b in terms - shared)
    if len(words) > 2 and len(shared) + len(stems) < 2 and not (translations or cognate or identifiers & entities):
        return 0
    return 2 * len(shared) + len(stems) + cognate + 3 * translations


def best_snippet(claim: str, passage: str, *, aliases: Optional[Dict[str, str]] = None) -> str:
    """Rank readable sentences by evidence shared with the claim. Abstain on no match."""
    words = _terms(claim, aliases or {})
    if not any(words):
        return ""
    best, score = "", 0
    for paragraph in passage_paragraphs(passage):
        text = clean_markdown(paragraph)
        start = 0
        for end in _sentence_ends(text):
            sentence = text[start:end.end()].strip()
            if readable(sentence):
                overlap = _overlap(words, _terms(sentence, aliases or {}))
                if overlap > score:
                    best, score = sentence, overlap
            start = end.end()
    if len(best) <= SNIPPET_MAX:
        return best
    cut = best.rfind(" ", SNIPPET_MAX // 2, SNIPPET_MAX)  # Chinese has no spaces to cut at
    return best[:cut if cut > 0 else SNIPPET_MAX] + " …"


def load_publication_years(path: Optional[str]) -> Dict[str, str]:
    """Read a doi,year CSV (made by scripts/get_pub_years.py). Missing file → empty dict."""
    if not path or not Path(path).exists():
        return {}
    with open(path, encoding="utf-8") as f:
        return {
            doi: row["year"]
            for row in csv.DictReader(f)
            if (doi := normalize_doi(row.get("doi"))) and row.get("year")
        }


def publication_year(metadata: Dict, years: Dict[str, str]) -> str:
    """Publication year from the metadata or the lookup table; never the form time stamp."""
    if metadata.get("pub_year"):
        return str(metadata["pub_year"])
    doi = _doi(metadata)
    return years.get(doi, "n.d.") if doi else "n.d."
