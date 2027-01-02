"""FORRT page router (issues #15, #34): answer questions about FORRT from forrt.org's own pages.

    question -> embed (the app's bge-m3) -> top FORRT_TOP_K pages of the page index
             -> decision model (FORRT_SELECT_MODEL, e.g. cloudflare/clef) scores each page yes/no -> 1-4 pages
             -> fetch those pages live from forrt.org (in-memory cache FORRT_CACHE_TTL s; no stored copies)
             -> answer model with the page excerpts -> checks in code (forrt_checks) -> Markdown + sources

The page index (FORRT_PAGES_DIR = data/indexes/forrt_pages/, built by scripts/build_forrt_pages.py) holds
LINKS AND SHORT DESCRIPTIONS ONLY, NOT PAGE CONTENT: index.json has one record per page (its url, title,
date and an LLM-written summary / "use when" / example questions / key links, used to pick the page) and
vectors.npy one vector per record (of the description). The content of the chosen pages is always fetched
live from forrt.org; it is never stored. Scope: forrt.org menu pages, announcements, newsletters and FORRT
project sites; not the curated resources, clusters or glossary terms (open-science content).
"""

import json
import logging
import re
import sys
from collections import Counter, OrderedDict
from contextvars import ContextVar
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional
from urllib.parse import urljoin, urlparse

import httpx
import numpy as np
from bs4 import BeautifulSoup, NavigableString, Tag

from just_os import forrt_checks as checks
from just_os import messages as msg
from just_os.decisions import DecisionClient
from just_os.evidence import is_glossary_entry
from just_os.glossary import (GLOSSARY, GLOSSARY_LANGUAGES, background, edition_request, follow_up_term, glossary_clause,
                              request_parts, requested_name, split_edition)
from just_os.manifest import check_manifest, embedder_dimension, read_manifest
from just_os import trace

logger = logging.getLogger(__name__)
_stream_summary: ContextVar[Dict[str, Any]] = ContextVar("forrt_stream_summary", default={})


def _pop_stream_summary(_result=None, *a, **k) -> Dict[str, Any]:
    val = _stream_summary.get()
    _stream_summary.set({})
    return val

# Atlas lookups can reach thousands of distinct pages. Bound both stored text and per-entry overhead.
MAX_CACHE_BYTES = 50 * 1024 * 1024
MAX_CACHE_PAGES = 500
MAX_REVALIDATIONS = 2
MAX_REDIRECTS = 5  # per page fetch, each hop checked against FORRT_FETCH_DOMAINS
MAX_PAGE_BYTES = 2 * 1024 * 1024  # a page body is read up to this size (the longest forrt.org pages are ~0.5 MB)

STOP = set("""the and for with that this what which who how are was were can could should would does did have has had
you your our from about into there their they them where when why will not but any all some more most other such
only own same than too very just also its it's i'm forrt""".split())
TIME_WORDS = re.compile(
    r"\b(events?|upcoming|latest|recent(ly)?|news|new|newest|current(ly)?|now|today|this (week|month|year)|next|soon|"
    r"conferences?|workshops?|webinars?|hackathons?|deadlines?|calls?|announce\w*|newsletters?|opportunit\w*|"
    r"positions?|vacanc\w*|jobs?|happening|schedule|veranstaltung\w*|aktuell\w*|neu\w*|nieuws|eventos?|noticias)\b", re.I)
NOISE_TAGS = ["script", "style", "nav", "header", "footer", "noscript", "svg", "form", "iframe", "button"]
NOISE_SELECTORS = [".navbar", ".page-footer", ".modal", ".docs-sidebar", ".search-results", "#search", ".d-none", ".sr-only"]

ANSWER_SYSTEM = """You are the FORRT assistant on forrt.org. Today's date is {today}.
Answer the visitor's question using ONLY the numbered page excerpts. Rules:
1. Language: write the whole answer in {language}.
2. Citations: after each fact, put the number of the page it comes from in square brackets, e.g. [1] or [2][3].
   Every paragraph and every bullet needs at least one citation (except a brief scope caveat under rule 7).
3. Links: give the links the visitor needs (sign-up forms, Slack, project pages) as Markdown links, copied exactly
   from the excerpts. Never make up a URL or an email address.
4. Dates: today is {today}. Anything dated before today is in the past: say it took place, never call it
   upcoming. If the excerpts mention nothing upcoming, say so.
5. If any excerpt is relevant, answer with what it says, even if it is only part of the answer. Say you could not
   find the information only when no excerpt is relevant.
6. Be concise and practical. When a page lists several relevant items (teams, projects, references), include them.
7. If the visitor asks you to draft, edit, or peer-review their own manuscript, preregistration, or code, briefly state
   (without citing sources for that caveat) that you cannot draft, edit, or review bespoke work, then point to relevant
   templates or guidance from the excerpts.
Never invent names, dates, numbers, emails or links."""
ANSWER_USER = """Page excerpts:

{context}

Question: {question}

Reminder: answer in {language}, cite page numbers like [1], today is {today}, use only links from the excerpts."""
REWRITE_USER = """{original}

Your draft answer:
{draft}

The draft has these problems: {problems}
Return only the corrected answer, following all rules."""


def as_list(value: Any) -> List[str]:
    return [v.strip() for v in (value.split(",") if isinstance(value, str) else value or []) if v.strip()]


def tokens(text: str) -> set:
    return {w for w in re.findall(r"[a-z0-9]{3,}", text.lower()) if w not in STOP}


# ---------- HTML -> Markdown (BeautifulSoup only) ----------

def _md(node, url: str) -> str:
    if isinstance(node, NavigableString):
        return re.sub(r"\s+", " ", str(node))
    if not isinstance(node, Tag):
        return ""
    inner = "".join(_md(child, url) for child in node.children)
    name = node.name
    if name in ("h1", "h2", "h3", "h4", "h5", "h6"):
        return f"\n\n{'#' * int(name[1])} {inner.strip()}\n\n"
    if name in ("p", "div", "section", "article", "main", "blockquote", "table", "ul", "ol", "dl"):
        return f"\n\n{inner.strip()}\n\n"
    if name == "li":
        return f"\n- {inner.strip()}"
    if name in ("tr",):
        return f"\n{inner.strip()}"
    if name in ("td", "th"):
        return f" {inner.strip()} |"
    if name == "br":
        return "\n"
    if name in ("strong", "b"):
        return f"**{inner.strip()}**" if inner.strip() else ""
    if name == "a" and node.get("href"):
        href = urljoin(url, node["href"].strip())
        text = inner.strip() or node.get("title", "")
        return f"[{text}]({href})" if text and href.startswith(("http", "mailto:")) else text
    if name == "img":
        return ""
    return inner


def refresh_target(html: str, url: str) -> Optional[str]:
    """Where a meta-refresh stub sends the browser (forrt.org/glossary/ → /glossary/english/), else None."""
    m = re.search(r"<meta[^>]+http-equiv=[\"']?refresh[\"']?[^>]*content=[\"'][^\"']*url=([^\"'>\s]+)", html[:3000], re.I)
    return urljoin(url, m.group(1)) if m else None


def extract(html: str, url: str) -> Dict[str, Any]:
    """Title and Markdown of a forrt.org page (menus, footers and scripts removed)."""
    soup = BeautifulSoup(html, "html.parser")
    title = soup.title.get_text(strip=True) if soup.title else ""
    title = re.sub(r"\s*[|\-–·•]\s*FORRT.*$", "", title).strip() or url
    meta_tag = soup.find("meta", attrs={"name": "description"}) or soup.find("meta", attrs={"property": "og:description"})
    meta = " ".join((meta_tag.get("content") or "").split()) if meta_tag else ""
    for tag in soup(NOISE_TAGS):
        tag.decompose()
    for selector in NOISE_SELECTORS:
        for tag in soup.select(selector):
            tag.decompose()
    body = soup.select_one("main") or soup.body or soup
    markdown = re.sub(r"[ \t]+\n", "\n", _md(body, url))
    markdown = re.sub(r"\S{1000,}", "", markdown)  # embedded data (base64 fonts, data: URLs) is not text
    markdown = re.sub(r"\n{3,}", "\n\n", markdown).strip()
    if len(markdown) < 300 and meta and meta not in markdown:  # JavaScript apps: keep their meta description
        markdown = f"# {title}\n\n{meta}\n\n{markdown}".strip()
    return {"title": title, "markdown": markdown}


def trim(markdown: str, question: str, max_chars: int) -> str:
    """Keep the parts of a long page that best match the question, in page order.

    The page is cut into paragraphs; a paragraph longer than 1,500 characters (a long list, such as
    /contributors/ with 200,000 characters in one block) is cut further into ~500-character pieces of
    whole lines. Pieces are scored by the question words they contain, rare words counting more
    ("Rohan" appears once, "contributed" in every entry). The best pieces and the piece after each
    (a list entry often continues there) are kept, then the rest in page order while space is left.
    """
    if len(markdown) <= max_chars:
        return markdown
    pieces: List[str] = []
    for block in re.split(r"\n\s*\n|\n(?=#)", markdown):
        if not block.strip():
            continue
        if len(block) <= 1500:
            pieces.append(block)
            continue
        window: List[str] = []
        # a line without breaks (a page cut inside its <head>: 1 MB of base64 fonts) is sliced too, so no piece,
        # not even the always-kept first one, is longer than max_chars
        for line in (long[k:k + 500] for long in block.split("\n") for k in range(0, max(1, len(long)), 500)):
            window.append(line)
            if sum(len(x) + 1 for x in window) >= 500:
                pieces.append("\n".join(window))
                window = []
        if window:
            pieces.append("\n".join(window))
    q = tokens(question)
    piece_tokens = [tokens(p) & q for p in pieces]
    df = Counter(t for ts in piece_tokens for t in ts)
    score = [sum(1.0 / df[t] for t in ts) for ts in piece_tokens]
    keep, used = {0}, len(pieces[0])
    for i in sorted(range(1, len(pieces)), key=lambda i: -score[i]):
        for j in ((i, i + 1) if score[i] > 0 else (i,)):
            if j < len(pieces) and j not in keep and used + len(pieces[j]) <= max_chars:
                keep.add(j)
                used += len(pieces[j])
    out, last = [], -1
    for i in sorted(keep):
        if last >= 0 and i != last + 1:
            out.append("[…]")
        out.append(pieces[i])
        last = i
    return "\n\n".join(out)


def check_page_index(directory: Path, records: List[Dict[str, Any]], vectors: np.ndarray, embedding_model: str,
                     embedder_size: Optional[int] = None) -> None:
    """One vector per page record (else a search hit points at the wrong page), the size and model of manifest.json
    when the folder has one (scripts/build_forrt_pages.py) and the embedder's vector size when known: ValueError
    otherwise (Qualle then starts without the FORRT page route)."""
    if vectors.ndim != 2 or len(vectors) != len(records):
        raise ValueError(f"{directory}: {len(records)} pages in index.json but {len(vectors)} rows in vectors.npy: "
                         "rebuild with scripts/build_forrt_pages.py")
    check_manifest(read_manifest(directory), embedding_model, vectors.shape[1], where=str(directory),
                   embedder_size=embedder_size)


def news_or_event(rec):
    return rec.get("section") in ("post", "newsletters", "event", "events") or rec.get("page_kind") == "event_or_news"


class ForrtPages:
    content = None  # ForrtContent, set at start: its stored pages are not fetched, and questions search them too

    def __init__(self, config: Dict[str, Any], embed_model, client_manager, decisions: Optional[DecisionClient] = None):
        self.config = config
        self.dir = Path(config["FORRT_PAGES_DIR"])
        self.records: List[Dict[str, Any]] = json.loads((self.dir / "index.json").read_text(encoding="utf-8"))
        vectors = np.load(self.dir / "vectors.npy").astype(np.float32)
        check_page_index(self.dir, self.records, vectors, config.get("EMBEDDING_MODEL", ""), embedder_dimension(embed_model))
        self.vectors = vectors / np.clip(np.linalg.norm(vectors, axis=1, keepdims=True), 1e-12, None)
        self.lex = [tokens(" ".join([r["title"], r.get("use_when", ""), " ".join(r.get("example_questions", []))]))
                    for r in self.records]
        self.news_dates = [date.fromisoformat(r["date"]) if r.get("date") and news_or_event(r) else None
            for r in self.records]
        self.embed_model = embed_model
        self.client_manager = client_manager
        self.decisions = decisions or DecisionClient(config)
        self.listing_urls = as_list(config.get("FORRT_LISTING_URLS", "https://forrt.org/post/"))
        self.allowed_domains = as_list(config.get("FORRT_FETCH_DOMAINS", "forrt.org"))
        # redirects by hand (get): every hop must stay on FORRT_FETCH_DOMAINS
        self.http = httpx.Client(timeout=config.get("FORRT_FETCH_TIMEOUT", 6), follow_redirects=False,
                                 headers={"User-Agent": "JUST-OS chatbot (forrt.org page reader)"})
        self.cache = OrderedDict()
        self._cache_bytes = 0
        self.lock = threading.Lock()
        self._revalidating: set = set()
        self._freshness = {r["url"]: r.get("freshness", "static") for r in self.records}
        logger.info(f"FORRT pages: {len(self.records)} pages from {self.dir}")

    # 1. candidates
    @trace.step("page search", lambda result, *a, **k: {"pages": [
        {"title": c["rec"]["title"], "url": c["rec"]["url"], "score": round(c["score"], 4)} for c in result]})
    def retrieve(self, question: str, query_vector: Optional[np.ndarray] = None, *, include_news=True) -> List[Dict[str, Any]]:
        """The FORRT_TOP_K candidate pages. query_vector: the question's embedding when the turn already has it."""
        if query_vector is None:
            query_vector = self.embed_model.get_query_embedding(question)
        qv = np.asarray(query_vector, dtype=np.float32)
        qv = qv / max(float(np.linalg.norm(qv)), 1e-12)
        scores = self.vectors @ qv
        q = tokens(question)
        if q:
            scores = scores + self.config.get("FORRT_LEXICAL_WEIGHT", 0.1) * np.array([len(q & t) / len(q) for t in self.lex])
        time_question = include_news and bool(TIME_WORDS.search(question))
        if time_question:  # recent news first: the boost halves every FORRT_RECENCY_HALF_LIFE days
            today, half = date.today(), max(self.config.get("FORRT_RECENCY_HALF_LIFE", 90), 1)
            scores = scores + np.array([self.config.get("FORRT_RECENCY_WEIGHT", 0.1) * 0.5 ** (max((today - d).days, 0) / half)
                                        if d else 0.0 for d in self.news_dates])
        top = list(np.argsort(-scores)[: self.config.get("FORRT_TOP_K", 12)])
        if time_question:  # the live news listing always shows the newest posts: the selector must see it
            index_of = {r["url"]: i for i, r in enumerate(self.records)}
            for slot, url in enumerate(u for u in self.listing_urls if index_of.get(u) is not None and index_of[u] not in top):
                top[-1 - slot] = index_of[url]
        return [{"rec": self.records[i], "score": float(scores[i])} for i in top]

    def _candidates(self, question: str, query_vector: Optional[np.ndarray]) -> List[Dict[str, Any]]:
        """retrieve, passing query_vector only when there is one (a replaced retrieve may not take it)."""
        return self.retrieve(question) if query_vector is None else self.retrieve(question, query_vector=query_vector)

    @staticmethod
    def _page_line(rec: Dict[str, Any]) -> str:
        dated = f", published {rec['date']}" if rec.get("date") and rec.get("section") == "post" else ""
        return f"{rec['title']} ({rec['url']}{dated}). {rec.get('summary', '')} Use when: {rec.get('use_when', '')}"[:700]

    def _page_probs(self, question: str, candidates: List[Dict[str, Any]]) -> Optional[List[float]]:
        """P(page helps) per candidate, from FORRT_SELECT_MODEL: a decision model (e.g. cloudflare/clef), "llm"
        (GENERAL_MODEL lists the page numbers: 1.0 listed, 0.0 not; no OpenRouter call, #69) or "search" (the
        search order alone: 1.0 for the top FORRT_MAX_PAGES). None when the call fails."""
        model = self.config.get("FORRT_SELECT_MODEL", "cloudflare/clef")
        today = f"Today's date: {date.today().isoformat()}\nUser question: {question}"
        if model == "search":
            top = self.config.get("FORRT_MAX_PAGES", 4)
            return [1.0 if n < top else 0.0 for n in range(len(candidates))]
        if model == "llm":
            pages = "\n".join(f"{n}. {self._page_line(c['rec'])}" for n, c in enumerate(candidates, 1))
            system = ("You pick forrt.org pages for a chat assistant. Reply with only the numbers of the pages whose "
                      "reading would help answer the user's question, comma separated, best first; reply none if none would.")
            try:
                reply = self._chat(self.config["GENERAL_MODEL"], system, f"{today}\n\nPages:\n{pages}")
            except Exception as exc:  # the caller falls back as for a failed decision call
                logger.error(f"FORRT page selection with {self.config.get('GENERAL_MODEL')} failed: {type(exc).__name__}")
                return None
            if not reply:
                return None
            picked = {int(n) for n in re.findall(r"\d+", reply)}
            return [1.0 if n in picked else 0.0 for n in range(1, len(candidates) + 1)]
        questions = {f"page_{n}": {"type": "noul", "instructions": "Would reading this forrt.org page help answer "
                                   f"the user's question? Page: {self._page_line(c['rec'])}"}
                     for n, c in enumerate(candidates, 1)}
        answers, _ = self.decisions.decide(model, today, questions)
        if answers is None:
            return None
        probs = []
        for n in range(1, len(candidates) + 1):
            a = answers.get(f"page_{n}")
            p = a.get("noul") if isinstance(a, dict) else a
            probs.append(float(p) if isinstance(p, (int, float)) else 0.0)
        return probs

    # 2. selection (FORRT_SELECT_MODEL; falls back to the top search results)
    def select(self, question: str, candidates: List[Dict[str, Any]], strict: bool = False) -> List[Dict[str, Any]]:
        """strict (pages next to the papers): only a clear yes counts; no fallback when unsure or failed."""
        max_pages = self.config.get("FORRT_MAX_PAGES", 4)
        probs = self._page_probs(question, candidates)
        if probs is None:
            chosen = [] if strict else list(range(min(max_pages, len(candidates))))
        else:
            order = sorted(range(len(probs)), key=lambda i: -probs[i])
            threshold, floor = self.config.get("FORRT_DECISION_THRESHOLD", 0.7), self.config.get("FORRT_DECISION_FLOOR", 0.2)
            chosen = [i for i in order if probs[i] >= threshold][:max_pages]
            if not chosen and order and probs[order[0]] >= floor and not strict:
                # unsure (e.g. "what is zotero"): keep the plausible pages and the top search result
                chosen = [i for i in order if probs[i] >= floor][: min(3, max_pages)]
                if 0 not in chosen:
                    chosen = chosen[: min(3, max_pages) - 1] + [0]
        if TIME_WORDS.search(question) and not strict:
            for i, c in enumerate(candidates):
                if c["rec"]["url"] in self.listing_urls and i not in chosen:
                    chosen = [i] + chosen[: max_pages - 1]
        return [candidates[i]["rec"] for i in chosen]

    # 2b. pages next to the papers (FORRT_IN_PAPERS): a papers answer can also read forrt.org pages
    def atlas_sources(self, question: str, query_vector: Optional[np.ndarray] = None) -> List[Dict[str, Any]]:
        """[{title, url, date, text}] of the replication atlas studies matching the question (ForrtContent.atlas_search),
        in places of their own; each page is read live, the stored description when that fails."""
        if self.content is None or not self.content.atlas:
            return []
        if query_vector is None:
            query_vector = self.embed_model.get_query_embedding(question)
        hits = self.content.atlas_search(question, query_vector, self.config.get("ATLAS_MAX_PAGES", 2))
        if not hits:
            return []
        with ThreadPoolExecutor(len(hits)) as pool:
            pages = list(pool.map(lambda r: self.fetch(r["url"])["markdown"], hits))
        return [{"title": r["title"], "url": r["url"], "date": None,
                 "text": trim(page, question, self.config.get("ATLAS_MAX_CHARS", 4000)) or r["summary"]}
                for r, page in zip(hits, pages)]

    def _prefer_glossary_entry(self, chosen, question, language_text, language_code=None):
        """Use the requested edition in place of glossary indexes and semantic neighbours on either route."""
        if self.content is None or not GLOSSARY.search(question):
            return chosen
        aliases, _ = self.content.glossary_pages
        # "The study is old, but need the glossary entry ..." has no clause of
        # its own, so the whole question stands in for it.
        clause = glossary_clause(question, aliases) or question
        # History concatenates turns. Only a request in the current turn can
        # replace a previous choice, whether or not it repeats "glossary".
        if language_text != question and question.endswith(language_text) and not GLOSSARY.search(language_text):
            # CONTEXT_METHOD=history joins the turns without a rewrite, so
            # "What about X?" still has to replace the earlier term.
            term, named = follow_up_term(language_text, aliases[1])
            if term:
                named = named or split_edition(clause)[1]
                clause = f"glossary entry for {term}" + (" in " + " or ".join(sorted(named)) if named else "")
        target, editions = split_edition(clause)
        typed = clause
        if language_text != question:
            lookup = glossary_clause(language_text, aliases)
            active = lookup and not background(lookup)
            requested = split_edition(lookup)[1] if active else set()
            if active and requested_name(lookup, aliases[1]):
                typed = lookup
                current = requested
            else:
                parts = request_parts(language_text)
                current = set().union(*(edition_request(part, target, aliases) for part in parts))
                # A scoped request takes precedence over a language mentioned
                # in passing. Keep ambiguity when a named lookup asks for
                # multiple editions and cannot resolve to a single target.
                if not current and len(requested) > 1:
                    current = requested
                if not lookup and any(not background(part) for part in parts):
                    typed = language_text
            editions = current or editions
        language = next(iter(editions)) if len(editions) == 1 else None
        if not language:
            # Use the wording around the glossary, so a long foreign title or a
            # separate research question cannot decide the edition.
            marker = GLOSSARY.search(typed)
            if marker:
                # A translated glossary name gives a stronger signal than an embedded
                # English title. "FORRT Glossary" itself is also used as a proper name.
                language = marker.lastgroup
                if language == "english":
                    prefix = GLOSSARY_LANGUAGES.get(checks.question_language(typed[:marker.start()]))
                    language = prefix or GLOSSARY_LANGUAGES.get(checks.question_language(typed), language)
            else:
                code = language_code or checks.question_language(typed)
                language = GLOSSARY_LANGUAGES.get(code, (GLOSSARY.search(clause) or GLOSSARY.search(question)).lastgroup)
        entry = self.content.glossary_entry(target, language) if len(editions) <= 1 else None
        if entry:
            return [entry] + [r for r in chosen if not urlparse(r["url"]).path.startswith("/glossary/")]
        # A miss can still point to the collection, even if the page selector skipped it.
        kept = [r for r in chosen if not is_glossary_entry(r["url"])]
        index = next((r for r in self.records if urlparse(r["url"]).path.rstrip("/") == "/glossary"), None)
        if index:
            return [index] + [r for r in kept if r["url"] != index["url"]]
        return kept

    def extra_sources(self, question: str, min_score: Optional[float],
                      query_vector: Optional[np.ndarray] = None, language_text=None) -> List[Dict[str, Any]]:
        """[{title, url, date, text}] for the papers route: pages with a search score >= min_score (None: no
        floor, for the `both` route), then a clear yes from the decision model (strict select), at most
        FORRT_IN_PAPERS_MAX_PAGES, each cut to the FORRT_IN_PAPERS_MAX_CHARS that best match the question.
        No page close enough: no decision call."""
        candidates = [c for c in self._candidates(question, query_vector) if (min_score is None or c["score"] >= min_score)
                      and not (self.content and c["rec"]["url"] in self.content.pages)]  # searched with the papers already
        atlas = self.atlas_sources(question, query_vector)
        chosen = self.select(question, candidates, strict=True) if candidates else []
        if min_score is None:
            chosen = self._prefer_glossary_entry(chosen, question, language_text or question)
        found = []
        for rec in chosen[:self.config.get("FORRT_IN_PAPERS_MAX_PAGES", 2)]:
            markdown = self.fetch(rec["url"])["markdown"]
            if markdown:
                if is_glossary_entry(rec["url"]):
                    # Mixed context normally contains just the title and text. Keep the direct URL with the entry.
                    markdown = f"URL: {rec['url']}\n{markdown}"
                page = {"title": rec["title"], "url": rec["url"], "date": rec.get("date"),
                        "text": trim(markdown, question, self.config.get("FORRT_IN_PAPERS_MAX_CHARS", 3000))}
                if rec.get("en_title"):
                    page["en_title"] = rec["en_title"]
                found.append(page)
        return found + [a for a in atlas if a["url"] not in {f["url"] for f in found}]

    # 3. fetch: live from forrt.org through get() (allowed hosts on every redirect hop, one deadline, a size cap);
    # conditional HTTP (ETag / Last-Modified -> 304) with a freshness-aware TTL and stale-while-revalidate, so slow
    # GitHub Pages responses do not block user turns after warm-up. In-memory only, no files.
    def allowed(self, url: str) -> bool:
        """http(s) on one of FORRT_FETCH_DOMAINS (or a subdomain)."""
        parts = urlparse(url)
        host = (parts.hostname or "").lower()
        return parts.scheme in ("http", "https") and any(host == d or host.endswith("." + d) for d in self.allowed_domains)

    def get(self, url: str, deadline: float, headers: Optional[Dict[str, str]] = None,
            meta: Optional[Dict[str, Any]] = None):
        """(page text, final url): GET that follows at most MAX_REDIRECTS redirects, each to an allowed URL; a redirect
        elsewhere (another site, a non-http scheme) raises instead of being read. All hops share one deadline
        (time.monotonic()), and the body is read up to MAX_PAGE_BYTES, never buffered whole. headers: conditional
        request headers; meta gets the response's status, etag and last_modified (a 304 returns no text)."""
        for _ in range(MAX_REDIRECTS + 1):
            if not self.allowed(url):
                raise ValueError(f"not an allowed FORRT address: {url[:200]}")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("FORRT_FETCH_TIMEOUT passed")
            extra = {"headers": headers} if headers else {}  # test doubles without a headers parameter keep working
            with self.http.stream("GET", url, timeout=remaining, **extra) as resp:
                location = (getattr(resp, "headers", None) or {}).get("location")
                if getattr(resp, "is_redirect", False) and location:
                    url = urljoin(url, location)
                    continue
                status = getattr(resp, "status_code", 200)
                if meta is not None:
                    found = getattr(resp, "headers", None) or {}
                    meta.update(status=status, etag=found.get("etag"), last_modified=found.get("last-modified"))
                if status == 304:
                    return "", url
                resp.raise_for_status()
                body = bytearray()
                for piece in resp.iter_bytes():
                    if time.monotonic() > deadline:  # httpx's timeout is per read, not for the whole body
                        raise TimeoutError("FORRT_FETCH_TIMEOUT passed while reading")
                    body += piece
                    if len(body) >= MAX_PAGE_BYTES:
                        logger.warning(f"FORRT page {url[:200]} is larger than {MAX_PAGE_BYTES} bytes; read in part")
                        del body[MAX_PAGE_BYTES:]
                        break
                return bytes(body).decode(getattr(resp, "encoding", None) or "utf-8", errors="replace"), url
        raise ValueError(f"more than {MAX_REDIRECTS} redirects")

    def _ttl_for(self, url: str) -> float:
        static_ttl = self.config.get("FORRT_CACHE_TTL", 86400)
        if not static_ttl:
            return 0.0
        if url in self.listing_urls or self._freshness.get(url) == "changes_often":
            return float(min(self.config.get("FORRT_DYNAMIC_CACHE_TTL", 3600), static_ttl))
        return float(static_ttl)

    def _cache_page(self, url, entry):
        with self.lock:
            previous = self.cache.pop(url, None)
            if previous:
                self._cache_bytes -= sys.getsizeof(previous["markdown"])
            size = sys.getsizeof(entry["markdown"])
            if size > MAX_CACHE_BYTES:
                return
            self.cache[url] = entry
            self._cache_bytes += size
            while len(self.cache) > MAX_CACHE_PAGES or self._cache_bytes > MAX_CACHE_BYTES:
                _, evicted = self.cache.popitem(last=False)
                self._cache_bytes -= sys.getsizeof(evicted["markdown"])

    def _fetch_live(self, url: str, hit: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        cond: Dict[str, str] = {}
        if hit:
            if hit.get("etag"):
                cond["If-None-Match"] = hit["etag"]
            if hit.get("last_modified"):
                cond["If-Modified-Since"] = hit["last_modified"]
        # one FORRT_FETCH_TIMEOUT for the whole fetch: redirects, the body and a meta-refresh hop
        deadline = time.monotonic() + float(self.config.get("FORRT_FETCH_TIMEOUT", 6))
        try:
            meta: Dict[str, Any] = {}
            text, final = self.get(url, deadline, cond or None, meta)
            if meta.get("status") == 304 and hit is not None:
                updated = {"ts": time.time(), "markdown": hit["markdown"],
                           "etag": meta.get("etag") or hit.get("etag"),
                           "last_modified": meta.get("last_modified") or hit.get("last_modified")}
                self._cache_page(url, updated)
                return {"markdown": hit["markdown"], "status": "cache (304)"}
            target = refresh_target(text, final)
            if target and self.allowed(target):  # a "this page has moved" stub: read the real page
                text, final = self.get(target, deadline)
            markdown = extract(text, final)["markdown"]
            entry = {"ts": time.time(), "markdown": markdown, "etag": meta.get("etag"),
                     "last_modified": meta.get("last_modified")}
            self._cache_page(url, entry)
            return {"markdown": markdown, "status": "live"}
        except Exception as exc:
            if hit:  # forrt.org unreachable: an expired cached copy is better than nothing
                logger.warning(f"FORRT page fetch failed for {url}: {exc.__class__.__name__}; using the expired cache")
                return {"markdown": hit["markdown"], "status": "cache (expired)"}
            logger.warning(f"FORRT page fetch failed for {url}: {exc.__class__.__name__}; page skipped")
            return {"markdown": "", "status": "failed"}

    def _revalidate_async(self, url: str, hit: Dict[str, Any]) -> None:
        with self.lock:
            if url in self._revalidating or len(self._revalidating) >= MAX_REVALIDATIONS:
                return
            self._revalidating.add(url)

        def run():
            try:
                self._fetch_live(url, hit)
            finally:
                with self.lock:
                    self._revalidating.discard(url)

        try:
            threading.Thread(target=run, daemon=True, name="forrt-page-revalidate").start()
        except RuntimeError:
            with self.lock:
                self._revalidating.discard(url)
            logger.warning("Could not start a page refresh")


    def fetch(self, url: str) -> Dict[str, Any]:
        if not self.allowed(url):
            return {"markdown": "", "status": "failed"}
        if self.content is not None and url in self.content.pages:
            return {"markdown": self.content.pages[url]["markdown"], "status": "stored"}
        with self.lock:
            hit = self.cache.get(url)
            if hit:
                self.cache.move_to_end(url)
        ttl = self._ttl_for(url)
        if hit and ttl > 0:
            if time.time() - hit["ts"] < ttl:
                return {"markdown": hit["markdown"], "status": "cache"}
            if self.config.get("FORRT_STALE_WHILE_REVALIDATE", True):
                self._revalidate_async(url, hit)
                return {"markdown": hit["markdown"], "status": "cache (revalidating)"}
        return self._fetch_live(url, hit)

    def refresh_stale(self, urls: Optional[List[str]] = None, max_workers: int = 4) -> Dict[str, int]:
        """Conditionally refresh uncached or expired FORRT pages (e.g., from a daily cron or warm-up)."""
        targets = list(urls) if urls is not None else [r["url"] for r in self.records]
        now = time.time()
        accepted = 0
        todo = []
        for u in targets:
            if not self.allowed(u):
                continue
            accepted += 1
            with self.lock:
                hit = self.cache.get(u)
            ttl = self._ttl_for(u)
            if hit is None or ttl == 0 or (now - hit["ts"] >= ttl):
                todo.append((u, hit))
        counts: Dict[str, int] = {"live": 0, "not_modified": 0, "failed": 0, "fresh": accepted - len(todo)}
        if not todo:
            return counts
        with ThreadPoolExecutor(max(1, min(max_workers, len(todo)))) as pool:
            for res in pool.map(lambda item: self._fetch_live(*item), todo):
                st = res["status"]
                if st == "live":
                    counts["live"] += 1
                elif st == "cache (304)":
                    counts["not_modified"] += 1
                else:
                    counts["failed"] += 1
        return counts

    # 4. answer (shared prompt, max_tokens, streaming, history & checks aligned with ResponseGenerator)
    def _max_answer_tokens(self) -> int:
        val = self.config.get("FORRT_MAX_ANSWER_TOKENS")
        return int(self.config.get("MAX_ANSWER_TOKENS", 2000) if val is None else val)

    @staticmethod
    def _messages(system: str, user: str, history: Optional[List[Dict[str, str]]] = None) -> List[Dict[str, str]]:
        return [
            {"role": "system", "content": system},
            *[{"role": m["role"], "content": m["content"]} for m in history or []],
            {"role": "user", "content": user},
        ]

    def _deadline(self, model):
        budget = getattr(self.client_manager, "budget", None)
        seconds = budget(model)[1] if budget else float(self.config.get("LLM_DEADLINE", 120))
        return time.monotonic() + seconds

    def _chat(self, model: str, system: str, user: str, history: Optional[List[Dict[str, str]]] = None,
              deadline: Optional[float] = None, first_wait: Optional[float] = None) -> str:
        completion = self.client_manager.create_chat_completion(
            model=model, messages=self._messages(system, user, history),
            temperature=0, max_tokens=self._max_answer_tokens(), deadline=deadline, first_wait=first_wait)
        return (completion.choices[0].message.content or "").strip() if completion else ""

    def _prepare_pages(self, question: str, language_text: Optional[str] = None,
                       query_vector: Optional[np.ndarray] = None):
        language_code = checks.question_language(language_text or question)
        language = checks.language_name(language_code)
        candidates = self._candidates(question, query_vector)
        chosen = self.select(question, candidates)
        if self.content is not None:
            vector = query_vector if query_vector is not None else self.embed_model.get_query_embedding(question)
            urls = {r["url"] for r in chosen}
            budget = len(chosen) + 2  # two stored pages, including any named glossary entry
            chosen = chosen + [hit for hit in self.content.search(vector) if hit["url"] not in urls]
            chosen = self._prefer_glossary_entry(chosen, question, language_text or question, language_code)[:budget]
        with ThreadPoolExecutor(max(1, len(chosen))) as pool:
            fetched = list(pool.map(lambda r: {**self.fetch(r["url"]), "rec": r}, chosen))
        pages = []
        for f in fetched:
            excerpt = trim(f["markdown"], question, self.config.get("FORRT_MAX_CHARS_PER_PAGE", 12000))
            # a moved page (forrt.org/glossary/) and its new address give the same text: read it once
            if excerpt.strip() and all(excerpt != p["excerpt"] for p in pages):
                pages.append({"n": len(pages) + 1, "url": f["rec"]["url"], "title": f["rec"]["title"],
                              "date": f["rec"].get("date"), "excerpt": excerpt, "status": f["status"]})
        for hit in self.atlas_sources(question, query_vector):  # places of their own, after the FORRT pages
            if all(hit["url"] != p["url"] for p in pages):
                pages.append({"n": len(pages) + 1, "url": hit["url"], "title": hit["title"], "date": None,
                              "excerpt": hit["text"], "status": "atlas"})
        page_trace = {"candidates": [c["rec"]["url"] for c in candidates], "selected": [r["url"] for r in chosen],
                      "fetched": [f"{p['url']} ({p['status']})" for p in pages], "language": language}
        return language_code, language, pages, page_trace

    def _build_prompts(self, question: str, pages: List[Dict[str, Any]], language: str, today: date):
        def published(p: Dict[str, Any]) -> str:
            if p["url"] in self.listing_urls:
                return "Live news listing, fetched today: newest posts first.\n"
            if not p.get("date"):
                return ""
            age = (today - date.fromisoformat(p["date"])).days
            past = " Events and deadlines it announces before today are in the past." if age > 0 else ""
            return f"Published: {p['date']} ({age} days before today).{past}\n"

        context = "\n\n".join(f"[{p['n']}] {p['title']}\nURL: {p['url']}\n{published(p)}{p['excerpt']}" for p in pages)
        system = ANSWER_SYSTEM.format(today=today.isoformat(), language=language)
        user = ANSWER_USER.format(context=context, question=question, language=language, today=today.isoformat())
        return system, user

    def _finalize(self, text: str, pages: List[Dict[str, Any]], model: str, system: str, user: str,
                  language_code: Optional[str], language: str, today: date, page_trace: Dict[str, Any],
                  start: float, deadline: float) -> Dict[str, Any]:
        problems = []
        got = checks.wrong_language(text, language_code)
        if got:
            problems.append(f"it is written in {got}, but must be written in {language}")
        stale = checks.past_events_called_upcoming(text, today)
        if stale:
            problems.append(f"it calls events before today ({today.isoformat()}) upcoming: " + " | ".join(stale[:3]))
        if problems:  # one rewrite, only when a check failed
            text = self._chat(model, system, REWRITE_USER.format(original=user, draft=text, problems="; ".join(problems)),
                              deadline=deadline) or text
        text, removed = checks.strip_unsupported_links(text, pages)
        text = checks.clean_citations(text, len(pages))
        # the pages go to the Sources box under the answer (Qualle), not into the text
        # excerpt: the text the model read (eval/run.py saves it for the judges; the app shows title and url)
        sources = [{"n": p["n"], "title": p["title"], "url": p["url"], "excerpt": p["excerpt"]} for p in pages]
        page_trace.update(rewrite=problems, removed_links=removed, seconds=round(time.perf_counter() - start, 1))
        logger.info(f"Timing: FORRT pages {page_trace['seconds']}s, {len(pages)} pages, removed {len(removed)} links")
        return {"text": text, "sources": sources, "found": True, "trace": page_trace}

    @trace.step("FORRT pages", lambda result, *a, **k: {k2: v for k2, v in (result.get("trace") or {}).items()
                                                         if k2 in ("fetched", "language", "rewrite", "removed_links")})
    def answer(self, question: str, model: Optional[str] = None, language_text: Optional[str] = None,
               history: Optional[List[Dict[str, str]]] = None,
               answer_question: Optional[str] = None, query_vector: Optional[np.ndarray] = None) -> Dict[str, Any]:
        """{"text": Markdown answer citing [n], "sources": [{n, title, url}], "trace": {...}}; text is None on error.
        language_text: what the user typed (a rephrased follow-up may be in another language)."""
        start = time.perf_counter()
        language_code, language, pages, page_trace = self._prepare_pages(question, language_text, query_vector)
        if not pages:
            return {"text": msg.message("no_sources", language_text or question), "sources": [], "found": False, "trace": page_trace}
        today = date.today()
        system, user = self._build_prompts(answer_question or question, pages, language, today)
        model = model or self.config.get("FORRT_ANSWER_MODEL") or self.config["CITATION_MODEL"]
        deadline = self._deadline(model)
        text = self._chat(model, system, user, history=history, deadline=deadline)
        if not text:
            return {"text": None, "sources": [], "found": False, "trace": page_trace}
        return self._finalize(text, pages, model, system, user, language_code, language, today, page_trace, start, deadline)

    @trace.step("FORRT pages", _pop_stream_summary)
    def stream_answer(self, question: str, model: Optional[str] = None, language_text: Optional[str] = None,
                      history: Optional[List[Dict[str, str]]] = None,
                      answer_question: Optional[str] = None,
                      query_vector: Optional[np.ndarray] = None) -> Iterator[Dict[str, Any]]:
        """Stream partial deltas while generating, then yield {"status": "complete", "result": ...} after checks."""
        start = time.perf_counter()
        _stream_summary.set({})
        language_code, language, pages, page_trace = self._prepare_pages(question, language_text, query_vector)
        _stream_summary.set({k2: v for k2, v in page_trace.items() if k2 in ("fetched", "language")})
        if not pages:
            yield {"status": "complete", "result": {
                "text": msg.message("no_sources", language_text or question),
                "sources": [], "found": False, "trace": page_trace,
            }}
            return
        today = date.today()
        system, user = self._build_prompts(answer_question or question, pages, language, today)
        model = model or self.config.get("FORRT_ANSWER_MODEL") or self.config["CITATION_MODEL"]
        raw = ""
        deadline, first_wait = self._deadline(model), None
        stream_failed = False
        if hasattr(self.client_manager, "stream_chat_completion"):
            from just_os.qualle import LLMSlotTimeout  # here: qualle imports this module

            try:
                for piece in self.client_manager.stream_chat_completion(
                        model=model, messages=self._messages(system, user, history), temperature=0,
                        max_tokens=self._max_answer_tokens(), deadline=deadline):
                    raw += piece
                    yield {"status": "partial", "delta": piece}
            except LLMSlotTimeout:
                # No free slot. Return the usual generation error without a second wait.
                yield {"status": "complete", "result": {"text": None, "sources": [], "found": False, "trace": page_trace}}
                return
            except Exception as exc:  # StreamInterrupted: an error or a cut-off stream; asked again without streaming
                logger.warning(f"FORRT pages answer stream failed ({exc.__class__.__name__}); "
                               "asking again without streaming")
                stream_failed = True
                first_wait = getattr(exc, "retry_after", None)
                if raw:
                    yield {"status": "in-progress", "message": "Generating response"}
        text = ("" if stream_failed else raw.strip()) or self._chat(
            model, system, user, history=history, deadline=deadline, first_wait=first_wait)
        if not text:
            yield {"status": "complete", "result": {"text": None, "sources": [], "found": False, "trace": page_trace}}
            return
        result = self._finalize(text, pages, model, system, user, language_code, language, today, page_trace, start, deadline)
        _stream_summary.set({k2: v for k2, v in (result.get("trace") or {}).items()
                             if k2 in ("fetched", "language", "rewrite", "removed_links")})
        yield {"status": "complete", "result": result}

    def suggestions(self, question, query_vector, references, min_score):
        """Up to two resources from local descriptions. No fetch, selector or new embedding."""
        if query_vector is None:
            return []
        seen = {checks.url_key(r["url"]) for r in references if r.get("url")}
        links = []
        for candidate in self.retrieve(question, query_vector=query_vector, include_news=False):
            rec = candidate["rec"]
            url = rec["url"]
            parsed = urlparse(url)
            host = parsed.hostname or ""
            if (not candidate["score"] >= min_score or news_or_event(rec) or url in self.listing_urls
                    or parsed.scheme != "https" or parsed.username is not None or not self.allowed(url)
                    or not (host == "forrt.org" or host.endswith(".forrt.org"))):
                continue
            key = checks.url_key(url)
            if key not in seen:
                links.append({"title": rec["title"], "url": url})
                seen.add(key)
                if len(links) == 2:
                    break
        return links

    def links(self, question: str, limit: int = 3, query_vector: Optional[np.ndarray] = None) -> List[Dict[str, str]]:
        """The best FORRT pages for a question, without fetching or an answer (the "both" route)."""
        chosen = self.select(question, self._candidates(question, query_vector))[:limit]
        return [{"title": r["title"], "url": r["url"]} for r in chosen]
