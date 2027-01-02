"""Questions naming specific reference(s): find library paper(s) by DOI, title or authors.

Only the chunk text is embedded and searched; titles, authors and DOIs are metadata (just_os/rag_service.py). So
"Why did Simmons, Nelson and Simonsohn start the replication crisis?" matched the ~1,800 chunks of other papers that
cite them, not their paper. This lookup runs before the search (REFERENCE_LOOKUP), on the question as typed and on
its rewrite, and matches:
  1. a DOI in the question;
  2. a title: all of its content words (for distinctive titles of at least MIN_UNCUE_TITLE_WORDS), or TITLE_COVERAGE
     of them when the question explicitly refers to a work (paper, article, et al., a year, quotes), or its short
     title (before the colon, at least two uncommon words) as a phrase ("the False-Positive Psychology paper");
  3. authors: two surnames of the same paper, one surname + publication year, or a corporate author phrase + year
     ("open science collaboration 2015", matched case-insensitively). Comparative queries citing multiple distinct
     (author, year) pairs ("Compare Nosek 2018 and Lakens 2019") retain the top paper(s) for each pair.

In the default "boost" mode (REFERENCE_LOOKUP_MODE="boost"), up to REFERENCE_LOOKUP_SLOTS chunks from the matched
paper(s) (selected round-robin across matched papers) are merged ahead of normal search results + FORRT_IN_PAPERS,
so criticisms, comparisons, and later replications are not excluded. Only an explicit DOI skips the topic check;
title and author matches still run the router so FORRT-org questions cannot be hijacked by short paper titles.
"""

import calendar
import csv
import re
import unicodedata
from dataclasses import dataclass, field, replace
from typing import Dict, Iterable, List, Optional, Tuple

import numpy as np

from just_os import trace
from just_os.references import _doi, DOI_PATTERN, GLOSSARY_TYPE, is_reference_chunk, normalize_doi, paper_key, plain_metadata, publication_year

TITLE_COVERAGE = 0.8
MIN_TITLE_WORDS = 4
MIN_UNCUE_TITLE_WORDS = 6
MAX_MATCHES = 10
WORD = re.compile(r"[^\W\d_]{3,}", re.U)
YEAR = re.compile(r"\b(19[5-9]\d|20[0-4]\d)\b")
MONTHS = {month.lower() for names in (calendar.month_name, calendar.month_abbr) for month in names}
PAREN = re.compile(r"\([^)]*\)")
ORG_SUFFIX = re.compile(
    r"\b(collaboration|consortium|committee|accelerator|alliance|coalition|initiative|project|network|"
    r"society|association|foundation|council|board|team|group|labs?)\b",
    re.I,
)
# words that appear in creator strings (roles, institutions, or ordinary English) and must not act as surnames
COMMON = set("""the and for with from that this what which when where who why how does did are was were has have had
about into over under after before between their there these those than then them they your you our out not but all any
can could would should will may might must also more most many much such some other open science research data study
studies paper papers article review reviews new young brown green white black wood field rich hope king best long short
good less fair free well hall bell page center centre university institute psychology psychological registration
association society foundation conference european american international journal network team project committee
group department school college science sciences council office forrt training framework teaching education
reproducible reproducibility replication replicability slack community initiative lab laboratory
author authored authors editor editors funder funders consortium collaboration board blog social health
researcher researchers member members staff working forum alliance coalition partnership commission publishing
publishers library libraries academy organization organisation program programme series press unknown anonymous
various company""".split())
# function words, left out of titles (COMMON is for author names: "science" or "reproducible" are real title words)
STOP = set("""the and for with from that this what which when where who why how does are was were has have had about
into over under after before between their there these those than then them they your you our not but all any can
its via why""".split())
# a short title is often a topic term too ("Registered report: a survey ..."): it names a paper only when the question
# refers to a work (or names one of its authors, or quotes)
WORK_CUE = r"paper|papers|article|study|publication|preprint|book|chapter|titled|entitled"
WORK = re.compile(rf"\b({WORK_CUE}|et al)\b|[\"“”]", re.I)


def words(text: str) -> set:
    return {w.lower() for w in WORD.findall(text or "")}


def authors(creators: str) -> List[str]:
    """The surname of each person in a creator string: the last non-common word of each part
    ("Joseph P. Simmons" -> simmons, "Anna van der Berg" -> berg). Parenthetical notes like
    "(company-authored research)" and role/institutional words ("author", "collaboration") are ignored."""
    cleaned = PAREN.sub("", creators or "")
    out = []
    for part in re.split(r"\s*(?:;|,|&|\band\b)\s*", cleaned):
        names = [w for w in WORD.findall(part.lower()) if w not in COMMON]
        if names:
            out.append(names[-1])
    return out


def org_phrases(creators: str) -> List[str]:
    """Multi-word capitalized corporate/collective author phrases (e.g. 'Open Science Collaboration'),
    matched case-insensitively in user queries."""
    cleaned = PAREN.sub("", creators or "")
    out = []
    for part in re.split(r"\s*(?:;|,|&)\s*", cleaned):
        text = " ".join(part.split()).strip()
        if len(WORD.findall(text)) >= 3 and text[:1].isupper() and ORG_SUFFIX.search(text):
            out.append(text)
    return out


def name_words(creators: str) -> set:
    """The surnames of an author list."""
    return set(authors(creators))


def short_title(title: str) -> str:
    """The title before its colon as lower-case words, when that has two uncommon or three content words ("" otherwise:
    "Open Science: a primer" names no paper)."""
    prefix = re.split(r"[:?]", title or "", maxsplit=1)[0].lower()
    head = WORD.findall(prefix)
    # A series number distinguishes e.g. Many Labs 2 from Many Labs 3.
    if 2 <= len(head) <= 8 and re.search(r"\b\d{1,3}\s*$", prefix):
        return " ".join(re.findall(r"[^\W\d_]{3,}|\d+", prefix))
    distinct = len([w for w in head if w not in COMMON]) >= 2 or len([w for w in head if w not in STOP]) >= 3
    return " ".join(head) if distinct and len(head) <= 8 else ""


@dataclass
class Paper:
    key: str
    title: str
    doi: str = ""
    year: str = ""
    names: set = field(default_factory=set)
    authors: List[str] = field(default_factory=list)
    title_words: set = field(default_factory=set)
    short_title: str = ""  # the words before the colon, as a phrase ("false positive psychology")
    orgs: List[str] = field(default_factory=list)
    work_doi: str = ""  # optional catalog identity across versions, never a replacement citation link
    records: Tuple[str, ...] = field(default=(), compare=False)  # keys of all matched records of this work


def paper_from_metadata(key, meta, years):
    doi = _doi(meta) or ""
    title = str(meta.get("title") or "")
    creators = str(meta.get("creators") or "")
    year = publication_year(meta, years)
    return Paper(key, title, doi, "" if year == "n.d." else year, names=name_words(creators),
                 authors=authors(creators), title_words=words(title) - STOP,
                 short_title=short_title(title), orgs=org_phrases(creators), work_doi=normalize_doi(meta.get("work_doi")) or "")


def _creators(p: Paper) -> set:
    names = (*p.authors, *(org.lower() for org in p.orgs))
    return {"".join(c for c in unicodedata.normalize("NFKD", n) if not unicodedata.combining(c)) for n in names}


def _share_author(a: Paper, b: Paper) -> bool:
    """Missing authors cannot tell two records apart."""
    return not (_creators(a) and _creators(b)) or not _creators(a).isdisjoint(_creators(b))


def link_works(papers: Iterable[Paper], catalog: Iterable[Paper] = ()) -> List[Paper]:
    """Settle identity once, against every known record. A record without a DOI takes the work that its
    title and author point to. The year decides between several. It stays apart if that is still unclear."""
    papers = list(papers)
    identified: Dict[str, List[Paper]] = {}
    for p in (*papers, *catalog):
        if (p.work_doi or p.doi) and (title := paper_key({"title": p.title})):
            identified.setdefault(title, []).append(p)
    out = []
    for p in papers:
        if not (p.work_doi or p.doi):
            same = [q for q in identified.get(paper_key({"title": p.title}), ()) if _share_author(p, q)]
            works = {q.work_doi or q.doi for q in same}
            if len(works) > 1:
                works = {q.work_doi or q.doi for q in same if p.year and q.year == p.year}
            if len(works) == 1:
                p = replace(p, work_doi=works.pop())
        out.append(p)
    return out


def same_work(a: Paper, b: Paper) -> bool:
    """Compare records from link_works. Without a known work, a title and a shared author must do."""
    works = a.work_doi or a.doi, b.work_doi or b.doi
    if a.key == b.key or any(works):
        return a.key == b.key or works[0] == works[1]
    title = paper_key({"title": a.title})
    return bool(title) and title == paper_key({"title": b.title}) and _share_author(a, b)


def _distinct(papers: Iterable[Paper]) -> List[Paper]:
    """One record per work, preferably one with its own DOI, whatever the order of copies and versions.
    It keeps the keys of the others, whose passages belong to the same work."""
    groups: List[List[Paper]] = []
    for p in papers:
        group = next((g for g in groups if all(same_work(p, q) for q in g)), None)
        if group is None:
            groups.append([p])
        else:
            group.append(p)
    out = []
    for g in groups:
        p = next((p for p in g if p.doi), g[0])
        keys = tuple(dict.fromkeys(key for q in g for key in q.records or (q.key,)))
        out.append(replace(p, records=keys) if len(keys) > 1 else p)
    return out


def _title_phrase(text: str) -> str:
    return " " + " ".join(re.findall(r"[^\W\d_]{3,}|\d+", text.lower())) + " "


def _names_short(p: Paper, phrase: str) -> bool:
    """Numbers count only where the short title ends in one: "EveryTool4U", "Trial registration 10 years on"."""
    if p.short_title and not p.short_title[-1].isdigit():
        phrase = re.sub(r" \d+(?= )", "", phrase)
    return bool(p.short_title) and f" {p.short_title} " in phrase


INSTRUCTION = re.compile(r"^\s*(?:please\s+)?(?:compare|contrast|discuss|review|summari[sz]e|include|consider)\s+", re.I)


def _group_author(before: str, orgs: List[str]) -> str:
    """Prefer a catalog name, but keep a missing capitalized group such as Open Science Collaboration."""
    for org in orgs:
        if re.search(r"\b" + re.escape(org) + r"$", before, re.I):
            return org
    parts = INSTRUCTION.sub("", before).split()
    if parts and ORG_SUFFIX.fullmatch(parts[-1]):
        start = len(parts) - 1
        while start and parts[start - 1].istitle() and parts[start - 1].lower() not in STOP | {"in", "do", "did"}:
            start -= 1
        if len(parts) - start >= 3:
            return " ".join(parts[start:])
    return ""


QUOTED_TITLE = re.compile(r'''["“]([^"”]+)["”]|(?<!\w)['‘]([^'’]+)['’](?!\w)''')
SECTION = re.compile(r"\b(?:study|experiment|phase|section|chapter|table|figure|appendix|part|page)\s+\d+$", re.I)
CONNECTOR = r"and|versus|vs|alongside|against|with|to"
JOIN = re.compile(rf"(?:,|(?:,\s*)?(?:&|\b(?:{CONNECTOR}|"
                  rf"(?:compar\w*|contrast\w*|differ\w*)\s+(?:with|to|from))\b\.?))"
                  rf"(?:\s+(?:the\s+)?(?:{WORK_CUE}))?", re.I)
# A lowercase title must not swallow its connector or surrounding question.
BOUNDARY = rf"{CONNECTOR}|{'|'.join(sorted(STOP))}|of|in|do|did|mean|meant|only|just|{WORK_CUE}"
SERIES = re.compile(rf"\b(?:the\s+)?(?:(?!(?:{BOUNDARY})\b)[A-Z][\w-]+\s+){{2,6}}\d{{1,3}}\b"
                    r"(?![.,]\d|\s*%|\s+(?:years?|months?|weeks?|days?|studies|participants)\b)", re.I)
COMPARISON = re.compile(r"\b(compar\w*|contrast\w*|versus|vs|differ\w*)\b", re.I)


def _title_candidates(question):
    for quoted in QUOTED_TITLE.finditer(question):
        yield quoted, quoted[1] or quoted[2]
    prefix = INSTRUCTION.match(question)
    start = prefix.end() if prefix and SERIES.match(question, prefix.end()) else 0
    for series in SERIES.finditer(question, start):
        title = series.group()
        # In ordinary prose the number can instead quantify the following
        # noun ("highlight top 3 differences"). Require a title boundary.
        rest = question[series.end():].lstrip()
        if not title.istitle() and rest[:1].isalpha() and not JOIN.match(rest):
            continue
        if not SECTION.search(title):
            yield series, title


def _coordinated(question, first, last, references):
    """Only a direct link to an identified reference makes a possible title a missing study."""
    for start, end in references:
        if end <= first:
            gap = question[end:first]
        elif start >= last:
            gap = re.sub(r"^\s*\(?" + YEAR.pattern + r"\)?", "", question[last:start])
        else:
            continue
        if JOIN.fullmatch(gap.strip(" \"“”‘’'?!.)")):
            return True
    return False


def may_compare_studies(question: str) -> bool:
    """Avoid a semantic cache hit on a different pair of named works."""
    return (len(YEAR.findall(question)) >= 2 or bool(DOI_PATTERN.search(question))
            or bool(QUOTED_TITLE.search(question) or SERIES.search(question) or COMPARISON.search(question)))


@dataclass
class Mention:
    """A paper title as typed in the question. A short or generic one may only be a topic."""
    start: int
    end: int
    papers: List[Paper]
    clear: bool  # long and distinctive enough to name a paper without further cues
    likely: bool  # a full title in quotes, a few words long. Beside other studies it can still be a topic


TOKEN = re.compile(r"\w+")


def _tokens(text: str) -> List[str]:
    return TOKEN.findall(text.casefold())


def _overlaps(a, b) -> bool:
    return a[0] < b[1] and b[0] < a[1]


def _places(part: List[str], typed: List[str]) -> List[Tuple[int, int]]:
    return [(i, i + len(part)) for i in range(len(typed) - len(part) + 1) if typed[i:i + len(part)] == part]


def _title_spans(title: List[str], title_words: set, typed: List[str]) -> List[Tuple[int, int]]:
    """Where a title stands among the typed tokens: in full, or once with a few of its words missing."""
    if (exact := _places(title, typed)) or len(title_words) < MIN_TITLE_WORDS:
        return exact
    best, run, allowed = None, [], set(title) | STOP
    for i, token in enumerate([*typed, None]):
        if token is None or token not in allowed and (len(token) > 2 or token == "vs"):
            found = {t for t in run if t in title_words}
            if len(found) >= TITLE_COVERAGE * len(title_words) and (best is None or len(found) > best[0]):
                # Shrink to the shortest stretch: the run can include words around the title.
                start = i - len(run)
                spans = [(a, b) for a in range(start, i) if typed[a] in found
                         for b in [next((b for b in range(a + 1, i + 1) if found <= set(typed[a:b])), None)] if b]
                best = len(found), min(spans, key=lambda span: span[1] - span[0])
            run = []
        else:
            run.append(token)
    if not best:
        return []
    start, end = best[1]
    # A closing "2010-2015" or "et al. (2009)" belongs to the title, not to its citation.
    tail = title[max(i for i, token in enumerate(title) if token in title_words) + 1:]
    if tail and typed[end:end + len(tail)] == tail:
        end += len(tail)
    return [(start, end)]


def _mentions(question: str, papers: List[Paper]) -> List[Mention]:
    """Each stretch of the question names at most one title. The fullest match takes it, so a part of a title
    never names another paper."""
    text = DOI_PATTERN.sub(lambda m: " " * len(m.group()), question)
    places = [m.span() for m in TOKEN.finditer(text)]
    typed = [text[a:b].casefold() for a, b in places]
    asked = words(text)
    quotes = [(m.start() + 1, m.end() - 1) for m in QUOTED_TITLE.finditer(text)]
    found = []
    for p in papers:
        if len(p.title_words & asked) >= TITLE_COVERAGE * len(p.title_words) and (
                p.short_title or len(p.title_words) >= MIN_TITLE_WORDS):
            title = _tokens(p.title)
            for span in _title_spans(title, p.title_words, typed):
                part = typed[span[0]:span[1]]
                same = len(p.title_words.intersection(part))
                clear = title[-1].isdigit() or len(p.title_words) >= MIN_UNCUE_TITLE_WORDS and len(p.title_words - COMMON) >= 2
                found.append(((same, len(set(title) & set(part)) / len(set(title) | set(part)), 1), span, p, clear))
        if p.short_title and p.short_title.split()[0] in asked:
            title = _tokens(re.split(r"[:?]", p.title, maxsplit=1)[0])
            for span in _places(title, typed):
                start = places[span[0]][0]
                # Inside quotes, the words must begin the quoted title.
                if not any(a <= start < b and text[a:start].strip() for a, b in quotes):
                    found.append(((len(words(p.short_title) - STOP), 1, 0), span, p, title[-1].isdigit()))
    taken: List[Tuple[Tuple[int, int], tuple, Mention]] = []
    full = set()
    for rank, span, p, clear in sorted(found, key=lambda hit: hit[0], reverse=True):
        place = places[span[0]][0], places[span[1] - 1][1]
        other = next((t for t in taken if _overlaps(span, t[0])), None)
        if other is None:
            taken.append((span, rank, Mention(*place, [p], clear, bool(
                rank[2] and (":" in p.title or len(p.title_words) >= MIN_TITLE_WORDS) and any(_overlaps(place, quote) for quote in quotes)))))
        # "Registered Reports" can be one paper's title and the start of another's.
        elif span == other[0] and p.key not in full and (rank == other[1] or not rank[2]):
            other[2].papers.append(p)
        else:
            continue
        if rank[2]:
            full.add(p.key)
    for _, rank, m in taken:
        if not rank[2]:  # a short form of a title that is also given in full
            m.papers = [p for p in m.papers if p.key in full] or m.papers
    return sorted((m for _, _, m in taken), key=lambda m: m.start)


def _by_doi(papers: Iterable[Paper], dois) -> List[Paper]:
    """Records of these DOIs and their copies without one. Another version only when nothing else is known."""
    papers = list(papers)
    return [p for p in papers if (p.doi or p.work_doi) in dois] or [p for p in papers if p.work_doi in dois]


def _known(title, works):
    """Whether a possible title repeats, extends or is part of one already found."""
    title = title.casefold()
    return any(label.casefold() in title or title in label.casefold() for label in works)


# In "Did Allen study 'X'?" the quoted term is a topic.
CUE_BEFORE = rf"\b(?:(?!study\b)(?:{WORK_CUE})|(?:the|a|this|that) study|I mean(?:t)?)"


def _named_works(question, papers, mentions=None):
    """Explicit identifiers, including missing ones. A shared short title may be ambiguous."""
    works = {doi: _by_doi(papers, {doi}) for doi in map(normalize_doi, DOI_PATTERN.findall(question)) if doi}
    for m in _mentions(question, papers) if mentions is None else mentions:
        if not any({p.key for p in m.papers} == {p.key for p in group} for group in works.values()):
            works[question[m.start:m.end]] = m.papers
    for candidate, title in _title_candidates(question):
        if re.search(rf"{CUE_BEFORE}\s+$", question[:candidate.start()], re.I) and not _known(title, works):
            works[title] = [p for p in papers if p.title.casefold() == title.casefold()]
    return works


NO_AUTHOR = STOP | COMMON | MONTHS | {"since", "until", "during", "around"}
DATE = rf"\(?{YEAR.pattern}"


def _studies_only(question, mentions, references):
    """A short or generic title can just as well be a topic ("Bayesian inference and Bayes factor", "on Registered
    Reports (RRs)"). Only a word such as "paper", a date or a direct link to another study makes it a study."""
    kept, unsure = [], []
    for m in mentions:
        before, after = question[:m.start].rstrip("\"“‘' "), question[m.end:].lstrip("?!.\"”’' ")
        cued = re.search(rf"{CUE_BEFORE}$|\([^()]*{YEAR.pattern}[,;]$", before, re.I) or re.match(
            rf"(?:{WORK_CUE})\b|[,;]?\s*{DATE}|(?:\(|by\s)[^()]{{3,60}}?{DATE}", after, re.I)
        (kept if m.clear or cued or m.likely and not references else unsure).append(m)
    while linked := [m for m in unsure if m not in kept and _coordinated(
            question, m.start, m.end, references + [(k.start, k.end) for k in kept])]:
        kept += linked
    return sorted(kept, key=lambda m: m.start)


def comparison_groups(question: str, papers: List[Paper]) -> Dict[str, List[Paper]]:
    """Candidates per cited work, including explicit references with no matching evidence."""
    if not question:
        return {}
    mentions = _mentions(question, papers)
    works = _named_works(question, papers, mentions)
    if len(works) < 2 and not may_compare_studies(question) and not (works and YEAR.search(question)):
        return {}
    # A parenthetical title can narrow an author citation even if that
    # title isn't indexed. It needn't be a separate comparison row.
    known = works
    possible_titles = works.copy()
    # Mask the title and its own date together. Leaving "(2020)" behind can
    # turn the instruction before the title into a fictitious author.
    spans = [(m.start, m.end) for m in mentions]
    for title in works:
        if not any(question[a:b] == title for a, b in spans):
            spans += [m.span() for m in re.finditer(re.escape(title), question, re.I)]
    citations = question
    masked = {}
    for a, b in spans:
        start = a - (question[a - 1:a] in tuple("\"“‘'"))
        end = b + re.match(r"""[?!.]?["”’']?(?:\s*\(?""" + YEAR.pattern + r"\)?)?", question[b:]).end()
        masked[a] = start, end
        citations = citations[:start] + " " * (end - start) + citations[end:]
    solid = [masked[a] for a, b in spans if works.get(question[a:b]) and all(a != m.start for m in mentions)]
    cited = [m.span() for m in re.finditer(rf"([^\W\d_]{{3,}})(?:\s+et al\.?)?,?\s+{DATE}\)?", citations)
             if m[1].lower() not in NO_AUTHOR]
    series = [c.span() for c, title in _title_candidates(question) if title[-1].isdigit() and title.istitle()]
    studies = _studies_only(question, mentions, solid + cited + series)
    works = _named_works(question, papers, studies)
    references = solid + [masked[m.start] for m in studies]
    citations = DOI_PATTERN.sub(lambda m: " " * len(m.group()), citations)
    orgs = sorted({org for p in papers for org in p.orgs}, key=len, reverse=True)
    groups = {}
    clarified = set()
    seen = set()
    explicit = {p.key for candidates in possible_titles.values() for p in candidates}
    for candidate, title in _title_candidates(question):
        if short_title(title):
            if not _known(title, known):
                possible_titles.setdefault(title, [])
            # Leave the author and year visible in "Author (Title, 2020)"
            # even when the title has no catalog entry.
            if (question[:candidate.start()].rstrip().endswith("(")
                    and re.match(r"\s*[,;]\s*" + YEAR.pattern + r"\)", question[candidate.end():])):
                citations = citations[:candidate.start()] + " " * len(candidate.group()) + citations[candidate.end():]
    for ym in YEAR.finditer(citations):
        year = ym.group()
        before = re.sub(r"['’]s$", "", citations[:ym.start()].rstrip(" (,;"), flags=re.I)
        org = _group_author(before, orgs)
        if org:
            label = org
            name = org.lower()
            group = [p for p in papers if p.year == year and org in p.orgs]
        else:
            author = re.search(r"\b([^\W\d_]{3,})(\s+et al\.?)?$", before, re.I)
            if not author:
                continue
            label = author.group()
            name = author[1].lower()
            if name in COMMON or name in {"since", "until", "during", "between", "around"}:
                continue
            group = [p for p in papers if p.year == year and name in p.authors]
            # An unmatched word before a year can just be prose ("through 2020").
            if not group and not author[2]:
                if name in MONTHS or re.match(r"\s*[-–—]\s*\d{2,4}\b", citations[ym.end():]):
                    continue
                cue = re.search(rf"(?:\bcompare|\b(?:{CONNECTOR})\.?|[,&])\s*$", before[:author.start()], re.I)
                if not author[1][0].isupper() or not (cue or citations[:ym.start()].rstrip().endswith("(")):
                    continue
            lead = [p for p in group if p.authors[0] == name]
            group = lead or group
        references.append((len(before) - len(label), ym.end() + int(question[ym.end():].startswith(")"))))
        if (name, year) in seen:
            continue
        seen.add((name, year))
        # An explicit title can disambiguate. Mere topical overlap cannot.
        named = [p for p in group if p.key in explicit]
        named_keys = {p.key for p in _distinct(named)}
        if len(named_keys) > 1 and sum(any(p.key in named_keys for p in candidates)
                                       for candidates in works.values()) > 1:
            # The titles below are the identities. The common surname/year
            # cannot distinguish the rows, including when repeated verbatim.
            continue
        for title, candidates in possible_titles.items():
            # A title next to a citation can supply missing creator metadata.
            actor = rf"\b{re.escape(name)}(?:\s+et al\.?)?"
            work = rf"""["“‘']?{re.escape(title)}[?!.]?["”’']?"""
            if re.search(
                rf"{actor},?\s+(?:(?:\(?{year}\)?\s*,?\s*)?I\s+mean(?:t)?|\(?{year}\)?\s*[:—–(-])\s*{work}"
                rf"|{actor}\s+\((?:{year}[,;]\s*{work}|{work}[,;]\s*{year})\)"
                rf"|(?<!\w){work}\s*(?:\({actor},?\s+{year}\)|\s+by\s+{actor}\s+\(?{year}\)?)", question, re.I,
            ):
                group = [p for p in candidates if not p.year or p.year == year]
                named = []
                clarified.add(title)
                break
        groups[f"{label} ({year})"] = _distinct(named or group)

    # "Summarise Allen (2020) and River Delta" names two, "River Delta, Allen (2020)" can be one.
    linked = any(_coordinated(question.replace(",", " "), m.start, m.end, cited) for m in studies)
    for candidate, title in _title_candidates(question):
        if (not _coordinated(question, candidate.start(), candidate.end(), references)
                or any(_overlaps(candidate.span(), (m.start, m.end)) for m in mentions)):
            continue
        linked = True
        exact = [p for p in papers if p.title.casefold() == title.casefold()]
        if (exact or short_title(title)) and not _known(title, known):
            works[title] = exact
    # A single citation and a title can refer to the same paper even when
    # the catalog lacks its authors ("What did Smith (2020) find in ...?").
    if len(groups) == len(works) == 1 and not (linked or COMPARISON.search(question) or DOI_PATTERN.search(question)):
        return {}

    grouped = [p for group in groups.values() for p in group]
    for label, candidates in works.items():
        free = [p for p in candidates if not any(same_work(p, q) for q in grouped)]
        date = re.search(re.escape(label) + r'[?!.]?["”’\']?\s*\(?' + YEAR.pattern, question, re.I)
        dated = [p for p in candidates if date and p.year == date[1]]
        if label in clarified or (not free and candidates) or (dated and not any(p in free for p in dated)):
            continue  # the same study is already in the comparison
        candidates = _distinct(p for p in free if not date or p.year == date[1])
        years = {p.year for p in candidates}
        year = date[1] if date else next(iter(years)) if len(years) == 1 else ""
        groups[label + (f" ({year})" if year else "")] = candidates
        grouped.extend(candidates)
    return groups if len(groups) >= 2 and any(groups.values()) else {}


def _comparison_papers(question, papers):
    groups = comparison_groups(question, papers)
    combined = _distinct(p for group in groups.values() for p in group)
    return combined if len(combined) <= MAX_MATCHES else []


def _org_matches(question: str, p: Paper) -> bool:
    return any(re.search(r"\b" + re.escape(org) + r"\b", question or "", re.I) for org in p.orgs)


def match(question: str, papers: Iterable[Paper]) -> Tuple[List[Paper], str]:
    """(the papers the question names, why), or ([], "") when it names none or too many."""
    papers = list(papers)
    dois = {normalize_doi(d) for d in DOI_PATTERN.findall(question or "")} - {None}
    if combined := _comparison_papers(question, papers):
        if dois and all(p.doi in dois or p.work_doi in dois for p in combined):
            return combined, "DOI"
        return combined, "authors" if YEAR.search(DOI_PATTERN.sub("", question)) else "title"
    if dois:
        hit = _distinct(_by_doi(papers, dois))
        if hit:
            return hit[:MAX_MATCHES], "DOI"
    asked = words(question)
    years = set(YEAR.findall(question or ""))
    cue = bool(WORK.search(question or "")) or bool(years)

    mentions = _mentions(question, papers) if QUOTED_TITLE.search(question or "") else []
    named = _distinct(p for m in mentions if m.clear for p in m.papers)
    if 0 < len(named) <= MAX_MATCHES:
        return named, "title"

    scored = [(len(p.title_words & asked) / len(p.title_words), p) for p in papers
              if len(p.title_words) >= MIN_TITLE_WORDS]
    # Short generic titles (<6 words) and all-common-word titles require an explicit work cue
    # even at 100% overlap so topic and FORRT questions are not hijacked.
    eligible = [(s, p) for s, p in scored
                if (s == 1 and len(p.title_words) >= MIN_UNCUE_TITLE_WORDS and len(p.title_words - COMMON) >= 2)
                or (s >= TITLE_COVERAGE and cue)]
    if eligible:
        best = max(s for s, _ in eligible)
        hit = [p for s, p in eligible if s == best]
        if len(hit) <= MAX_MATCHES:
            return hit, "title"
    named = _distinct(p for group in _named_works(question, papers, mentions).values() for p in group) if mentions else []
    if 0 < len(named) <= MAX_MATCHES:
        return named, "title"
    phrase = _title_phrase(question or "")
    hit = [p for p in papers if _names_short(p, phrase) and (cue or p.names & asked or p.short_title[-1].isdigit())]
    if hit and len(hit) <= MAX_MATCHES:
        return hit, "title"

    by_names = []
    for p in papers:
        n = len(set(p.authors) & asked)  # surnames: "Gilad Feldman" is one author
        org_hit = bool(p.orgs) and _org_matches(question, p)
        if n >= 2 or ((n == 1 or org_hit) and p.year in years):
            by_names.append(((n + int(org_hit) + (p.year in years), len(p.title_words & asked)), p))
    if by_names:
        top = max(s for s, _ in by_names)
        hit = [p for s, p in by_names if s == top]
        if len(hit) <= MAX_MATCHES:
            return hit, "authors"
    return [], ""


class ReferenceLookup:
    """The papers of the index (not the glossary entries), their chunks' node ids, and where the chunks' vectors are
    in FAISS. Ids and rows only: a matched paper's nodes are read from the docstore and its vectors from FAISS per
    question, so neither the chunks nor the vectors are held twice in memory."""

    def __init__(self, papers: List[Paper], chunks: Dict[str, List[str]], rows: Dict[str, List[int]], faiss_index,
                 embed_model, docstore):
        self.papers, self._chunks, self._rows = link_works(papers), chunks, rows
        self._faiss, self._embed = faiss_index, embed_model
        self._docstore = docstore

    @classmethod
    def from_index(cls, index, embed_model, pub_years_file: Optional[str] = None, excluded=(),
                   docs=None) -> "ReferenceLookup":
        """docs: index.docstore.docs when the caller already has it (rag_service reads it once at start-up)."""
        years = {}
        if pub_years_file:
            try:
                with open(pub_years_file, encoding="utf-8") as f:
                    years = {normalize_doi(r["doi"]): r["year"] for r in csv.DictReader(f)}
            except OSError:
                pass
        faiss_index = index.vector_store._faiss_index
        row_of = {node_id: int(row) for row, node_id in index.index_struct.nodes_dict.items()}
        papers: Dict[str, Paper] = {}
        chunks: Dict[str, List] = {}
        for node_id, node in (index.docstore.docs if docs is None else docs).items():
            meta = plain_metadata(node.metadata)
            # Stored website pages and local FORRT notes stay searchable, but a title
            # match on one must never override the topic check as a named paper.
            if meta.get("material_type") in (GLOSSARY_TYPE, "FORRT page", "FORRT document") or node_id not in row_of:
                continue
            if (normalize_doi(meta.get("doi")) or normalize_doi(meta.get("link_to_resource")) or "") in excluded:
                continue  # text of another work (config/index_corrections.json)
            key = node.ref_doc_id or node_id
            if key not in papers:
                papers[key] = paper_from_metadata(key, meta, years)
            chunks.setdefault(key, []).append(node_id)
        rows = {key: [row_of[node_id] for node_id in ids] for key, ids in chunks.items()}
        return cls(list(papers.values()), chunks, rows, faiss_index, embed_model, index.docstore)

    @trace.span("reference match")
    def match(self, *questions: str) -> Tuple[List[Paper], str]:
        """Use a rewritten comparison only when it retains the user's clarification."""
        for question in questions:
            if question:
                found, why = match(question, self.papers)
                if (found and questions[-1] != question
                        and not comparison_groups(question, self.papers)):
                    comparison = _comparison_papers(questions[-1], self.papers)
                    if any(same_work(p, hit) for p in comparison for hit in found):
                        return comparison, "authors"
                if found:
                    return found, why
        return [], ""

    def is_comparison(self, question):
        return bool(comparison_groups(question, self.papers))

    def clarify(self, question, previous):
        """Resolve a title or DOI against one prior candidate set, even if the rewrite lost the others."""
        if not previous or comparison_groups(question, self.papers):
            return {}
        works = _named_works(question, self.papers)
        # A new question about one of the candidates need not discuss the other studies.
        subject = re.sub(r"^(?:what|how)\s+about\s+", "", question.strip(), flags=re.I).strip(" .!?\"“”")
        if not any(subject.casefold() == title.casefold().strip(" .!?") for title in works) and not re.search(
                r"\b(?:mean|meant|referring to|instead|clarify)\b", question, re.I):
            return {}
        named = _distinct(p for group in works.values() for p in group)
        if len(named) > 1 or not works:
            return {}
        chosen = named[0] if named else None
        catalog = {p.key: p for p in self.papers}
        labels = [label for label, study in previous.items()
                  if (study.get("ambiguous") or study.get("uncertain") or not study["ids"])
                  and ((chosen and any(same_work(chosen, catalog[k]) for k in study.get("keys", []) if k in catalog)) or
                       (label.split()[0].casefold() in question.casefold()
                        and (not chosen or not chosen.year or label.endswith(f"({chosen.year})"))))]
        if len(labels) != 1:
            return {}
        return {label: named if label == labels[0] else
                _distinct(catalog[k] for k in study.get("keys", []) if k in catalog)
                for label, study in previous.items()}

    @trace.span("reference chunks")
    def chunks(self, question: str, found: List[Paper], n: int, skip_reference_chunks: bool = False,
               dropped: Optional[List] = None, query_vector: Optional[np.ndarray] = None) -> List:
        """Up to n chunks of the found papers closest to the question (NodeWithScore; score = FAISS L2 distance of unit
        vectors, as the vector search gives them). When several papers matched (e.g. a comparison), picks round-robin
        across papers so every paper is represented. skip_reference_chunks (SKIP_REFERENCE_CHUNKS): no reference-list
        chunks, unless a paper has nothing else; the left-out chunks go to `dropped`."""
        from llama_index.core.schema import NodeWithScore

        vector = query_vector if query_vector is not None else self._embed.get_query_embedding(question)
        q = np.array(vector, dtype=np.float32)  # a copy: normalised in place
        q /= np.linalg.norm(q) or 1
        per_paper: List[List[Tuple[float, object]]] = []
        left_out = []
        for p in found:
            keys = p.records or (p.key,)  # e.g. an abstract card and the full text
            vectors = np.stack([self._faiss.reconstruct(row) for key in keys for row in self._rows[key]])
            cosine = vectors @ q / np.maximum(np.linalg.norm(vectors, axis=1), 1e-9)
            pairs = [(float(c), node) for c, node in zip(cosine, self._docstore.get_nodes([i for key in keys for i in self._chunks[key]]))]
            if skip_reference_chunks:
                kept = [(c, node) for c, node in pairs if not reference_chunk(node)]
                if kept:  # a paper whose every chunk looks like a reference list keeps them all
                    left_out += [pair for pair in pairs if reference_chunk(pair[1])]
                    pairs = kept
            ranked = sorted(pairs, key=lambda x: -x[0])
            if ranked:
                per_paper.append(ranked)
        if dropped is not None:
            dropped.extend(NodeWithScore(node=node, score=2 - 2 * c) for c, node in sorted(left_out, key=lambda x: -x[0]))
        if len(per_paper) <= 1:
            picked = (per_paper[0] if per_paper else [])[:n]
        else:
            # Order papers by their best chunk first, then take round-robin so every matched paper gets slots
            per_paper.sort(key=lambda lst: -lst[0][0])
            picked = []
            depth = 0
            while len(picked) < n:
                added = False
                for lst in per_paper:
                    if depth < len(lst) and len(picked) < n:
                        picked.append(lst[depth])
                        added = True
                if not added:
                    break
                depth += 1
        return [NodeWithScore(node=node, score=2 - 2 * c) for c, node in picked]


def reference_chunk(node) -> bool:
    """A reference-list chunk as the retriever skips it (SKIP_REFERENCE_CHUNKS); abstract cards are short on purpose."""
    if str(plain_metadata(node.metadata).get("material_type", "")).startswith("FORRT abstract card"):
        return False
    return is_reference_chunk(node.text)
