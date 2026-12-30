"""The /settings team page: every chosen setting at a glance, read-only, from the running app.

Only the settings named in SECTIONS are shown, so a new setting never appears by accident. Keys show as set or not
set, and passwords inside URLs are removed. Values come from config/settings.py (code default), this server's config
and deploy/kubernetes/just-os.yaml (public deployment), as on /architecture.
"""

import csv
import json
import logging
import os
import re
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlsplit

import yaml

from just_os import architecture
from just_os.decisions import model_host
from just_os.manifest import read_manifest
from just_os.references import GLOSSARY_TYPE, plain_metadata
from just_os.voyage import is_voyage

logger = logging.getLogger(__name__)

NOT_RECORDED = "not recorded"
CARD_TYPE = "FORRT abstract card"  # scripts/build_abstract_cards.py
URL_PASSWORD = re.compile(r"(://)[^/@\s]+@")
URL_QUERY = re.compile(r"(://[^?\s]*)\?\S*")

# Thinking and generation: what each value does in an answer
USED_FOR = {
    "NO_REASONING_MODELS": "Some models think silently before writing and can use up the whole answer limit doing so. "
                           "When a model on this list is called, the request tells it not to. A model not on the list "
                           "is called as it is.",
    "TEMPERATURE": "How freely the answer model words its answer: 0 is the most repeatable. Used when writing an answer.",
    "TEMPERATURE_GENERAL": "The same for the small helper calls: rewriting a follow-up question and the fallback topic "
                           "check.",
    "PROMPT_STYLE": "Which instructions the answer model gets: the long OpenScholar prompt or a short neutral one.",
    "MAX_ANSWER_TOKENS": "Where a paper answer is cut off (a token is about three quarters of a word).",
    "FORRT_MAX_ANSWER_TOKENS": "The same for answers written from FORRT pages.",
    "LLM_RETRIES": "How often a failed or empty model call is tried again before the user sees an error.",
    "LLM_TIMEOUT": "How long one try may take.",
    "LLM_DEADLINE": "How long all tries of one call may take together.",
    "GLOSSARY_BY_CONCEPT": "Off: at most one glossary entry per answer, placed first with the papers it cites. On: up to "
                           "three different terms, which helps questions that compare terms, but a definition can drop "
                           "out of the passages (\"What is a registered report?\" did on 20 December).",
    "GLOSSARY_MAX_CONCEPTS": "Each definition takes one of the passages the answer model gets.",
    "EVIDENCE_ROUTING": "Off: paper answers may also read live forrt.org pages (FORRT pages also used in paper answers). "
                        "On: that setting is ignored, research questions use the library and get \"Learn more at FORRT\" "
                        "links, and only mixed questions read live pages. In the 20 December comparison it answered two "
                        "off-topic questions and found fewer expected sources.",
    "MAX_MESSAGE_LENGTH": "A longer question is refused (HTTP 400). Checked after the request has been read.",
    "REQUIRE_RELEASE_INPUTS": "Require configured credentials, all three indexes and supporting data before serving.",
    "CHECK_LIBRARY_ANSWERS": "Require citations on library answers in /chat. Arena comparisons skip citation filtering.",
    "GLOBAL_CHAT_LIMIT": "Shared across clients on /chat. Each worker has local counters while Redis is unavailable.",
    "RATE_LIMIT": "How many requests one client (IP address) may send in a time window. More get HTTP 429.",
    "MAX_ANSWERS_PER_IP": "Answers one client may have being written at the same moment. A fourth at once gets HTTP 429. "
                          "People on one university network share an address, so keep it above 1.",
    "MAX_ANSWERS": "Answers being written at once for everyone together (per server process). The next one gets HTTP 503, "
                   "so some of the server threads stay free for the page, /up and /ready.",
    "MIXED_CONTEXT_CHARS": "Higher keeps more passages but costs more and can bury the relevant one.",
    "FORRT_SUGGESTION_MIN_SCORE": "Higher shows fewer links. Nobody has checked yet how relevant they are.",
}

RULES = {  # keys of OpenRouter's `provider` field
    "zdr": "Request zero data retention (check account exceptions)",
    "data_collection": "Providers that collect data",
    "max_price": "Highest price, US dollars per million tokens",
    "ignore": "Providers never used",
    "preferred_max_latency": "Preferred longest wait, seconds",
}

# section -> (what it does, setting name)
SECTIONS = {
    "Thinking and generation": [
        ("Models with reasoning (thinking) switched off", "NO_REASONING_MODELS"),
        ("Temperature of answers", "TEMPERATURE"),
        ("Temperature of rewrites and checks", "TEMPERATURE_GENERAL"),
        ("Answer prompt style", "PROMPT_STYLE"),
        ("Longest answer (tokens)", "MAX_ANSWER_TOKENS"),
        ("Longest FORRT page answer (tokens)", "FORRT_MAX_ANSWER_TOKENS"),
        ("Extra tries after a failed model call", "LLM_RETRIES"),
        ("Seconds for one call", "LLM_TIMEOUT"),
        ("Seconds for all tries together", "LLM_DEADLINE"),
    ],
    "OpenRouter and providers": [
        ("Answer and rewrite API", "BASE_URL"),
        ("Additional OpenRouter chat provider rules", "LLM_PROVIDER_ROUTING"),
        ("Decision model API", "DECISION_URL"),
        ("Calls at once per process (0 = no limit)", "MAX_CONCURRENT_LLM_CALLS"),
        ("uniGPT API", "UNIGPT_BASE_URL"),
        ("Self-hosted OpenScholar API", "OPENSCHOLAR_BASE_URL"),
        ("OpenRouter key", "OPENROUTER_API_KEY"),
        ("Answer model key", "LLM_API_KEY"),
        ("Decision model key", "DECISION_API_KEY"),
        ("uniGPT key", "UNIGPT_API_KEY"),
        ("OpenScholar key", "OPENSCHOLAR_API_KEY"),
    ],
    "Retrieval": [
        ("Search mode (vector, bm25 or hybrid)", "SEARCH_MODE"),
        ("Chunks found by the search", "RETRIEVER_TOP_K"),
        ("Chunks given to the answer model", "MAX_CHUNKS"),
        ("Chunks per paper (0 = no limit)", "MAX_CHUNKS_PER_DOC"),
        ("Re-ranker on", "RERANK"),
        ("Lowest re-ranker score kept", "MIN_RELEVANCE"),
        ("Adaptive number of chunks", "ADAPTIVE_TOP_K"),
        ("FORRT cluster boost (0 = off)", "CLUSTER_BOOST"),
        ("Boost a paper the question names", "REFERENCE_LOOKUP"),
        ("How it boosts", "REFERENCE_LOOKUP_MODE"),
        ("FORRT pages also used in paper answers", "FORRT_IN_PAPERS"),
        ("FORRT pages read for one answer", "FORRT_MAX_PAGES"),
        ("Replication atlas pages added when they match (0 = off)", "ATLAS_MAX_PAGES"),
        ("How close a study must be to the question", "ATLAS_MIN_SIMILARITY"),
        ("FORRT resource sheet search", "FORRT_LOOKUP"),
    ],
    "Optional answer behaviour (off by default)": [
        ("Several glossary definitions per answer", "GLOSSARY_BY_CONCEPT"),
        ("Most definitions per answer (when the above is on)", "GLOSSARY_MAX_CONCEPTS"),
        ("Separate FORRT links from the answer's sources", "EVIDENCE_ROUTING"),
        ("Characters of sources for a mixed question (when routing is on)", "MIXED_CONTEXT_CHARS"),
        ("Lowest score of a suggested link (when routing is on)", "FORRT_SUGGESTION_MIN_SCORE"),
    ],
    "Hallucination and quality": [
        ("Check each cited sentence against its source", "VERIFY_CITATIONS"),
        ("Lowest score of that check", "VERIFY_MIN_SCORE"),
        ("No answer below this similarity", "MIN_VECTOR_SIMILARITY"),
        ("Leave out reference-list chunks", "SKIP_REFERENCE_CHUNKS"),
        ("Answer cache seconds (0 = off)", "ANSWER_CACHE_TTL"),
    ],
    "Limits and chat memory": [
        ("Longest question (characters)", "MAX_MESSAGE_LENGTH"),
        ("Shortest question (characters)", "MIN_MESSAGE_LENGTH"),
        ("Messages kept per chat", "MAX_HISTORY_MESSAGES"),
        ("Seconds a chat is remembered", "MESSAGE_TTL"),
        ("How follow-ups are handled", "CONTEXT_METHOD"),
        ("Require complete release data", "REQUIRE_RELEASE_INPUTS"),
        ("Check library answers", "CHECK_LIBRARY_ANSWERS"),
        ("Shared chat limit", "GLOBAL_CHAT_LIMIT"),
        ("Requests allowed per client", "RATE_LIMIT"),
        ("Answers at once per client (0 = no limit)", "MAX_ANSWERS_PER_IP"),
        ("Answers at once in total (0 = no limit)", "MAX_ANSWERS"),
        ("Team pages and team logs off (public mode)", "PROD_MODE"),
    ],
    "Chunking and index": [
        ("Chunk size for new builds (tokens)", "CHUNK_SIZE"),
        ("Paper index in use", "VECTOR_STORE"),
        ("FORRT content index", "FORRT_CONTENT_STORE"),
        ("Embedding model", "EMBEDDING_MODEL"),
        ("FORRT page index", "FORRT_PAGES_DIR"),
    ],
}


def safe(value: str) -> str:
    """A value without the password or query string of a URL in it."""
    return URL_QUERY.sub(r"\1", URL_PASSWORD.sub(r"\1", value))


def rows(s: "architecture.Settings", names) -> List[Dict[str, Any]]:
    out = []
    for label, name in names:
        row = s.row(name)
        if "KEY" in name:
            row["here"] = "set" if s.running.get(name) else "not set"
            row["code"] = "from .env"
        for column in ("code", "here", "prod"):
            row[column] = safe(row[column])
        out.append(dict(row, label=label, used=USED_FOR.get(name, "")))
    return out


def host(url: str) -> str:
    return urlsplit(url or "").hostname or "?"


def model_steps(config: Dict[str, Any]) -> List[Dict[str, str]]:
    """Which model does each step, where it runs, and whether the step is on."""

    def step(name, model, place=None, on=True):
        return {"step": name, "model": model or "none", "where": place or model_host(config, model), "on": "on" if on else "off"}

    decision = host(config.get("DECISION_URL"))
    router = config.get("ROUTER") or ("default" if config.get("DECISION_ROUTER") else "llm")
    select = config.get("FORRT_SELECT_MODEL") or ""
    return [
        step("Rewrite a follow-up question", config.get("GENERAL_MODEL")),
        step(f"Topic check ({router}): decision model",
             config.get("BAND_MIDDLE_ROUTER") if router == "banded" else config.get("DECISION_ROUTER_MODEL"), decision,
             router not in ("llm", "cosine", "none")),
        step("Topic check: fallback when the decision model fails", config.get("GENERAL_MODEL")),
        step("Embed questions and documents", config.get("EMBEDDING_MODEL"), "local"),
        step("Re-rank the found chunks", config.get("RERANK_MODEL"), "local", bool(config.get("RERANK"))),
        step("Pick FORRT pages", select, "local" if select == "search" else None if select == "llm" else decision,
             bool(config.get("FORRT_PAGES"))),
        step("Write the answer", config.get("CITATION_MODEL")),
        step("Write the answer from FORRT pages", config.get("FORRT_ANSWER_MODEL") or config.get("CITATION_MODEL"),
             on=bool(config.get("FORRT_PAGES"))),
        step("Describe FORRT pages (only when building that index)", config.get("FORRT_DESCRIBE_MODEL")),
    ]


def provider_rules(raw: str) -> Dict[str, str]:
    """{rule: value} of an LLM_PROVIDER_ROUTING JSON object; {} when empty or not one."""
    try:
        rules = json.loads(raw or "{}")
        return {k: (", ".join(map(str, v)) if isinstance(v, list)
                    else ", ".join(f"{a} {b}" for a, b in v.items()) if isinstance(v, dict) else str(v))
                for k, v in rules.items()}
    except (ValueError, AttributeError):
        return {}


def contabo_routing(path: Path = Path("compose.contabo.yaml")) -> str:
    """The provider rules of the temporary Contabo deployment; "" when the file is not here."""
    try:
        services = (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("services") or {}
    except (OSError, yaml.YAMLError):
        return ""
    values = [(s.get("environment") or {}).get("LLM_PROVIDER_ROUTING") for s in services.values()]
    return next((v for v in values if v), "")


def privacy(config: Dict[str, Any], contabo: str) -> Dict[str, Any]:
    """Where a question's text is sent at each step, and the rules OpenRouter is given about providers."""
    here = provider_rules(config.get("LLM_PROVIDER_ROUTING"))
    model = config.get("EMBEDDING_MODEL") or ""
    answer_host = model_host(config, config.get("CITATION_MODEL"))
    rewrite_host = model_host(config, config.get("GENERAL_MODEL"))
    decision_host = host(config.get("DECISION_URL"))

    def rules_sent(where: str) -> str:
        if where != "openrouter.ai":
            return "not OpenRouter"
        return "yes" if here else "none set on this server"

    steps = [
        (f"Search: the question is turned into a vector ({model})",
         "openrouter.ai" if is_voyage(model) else "stays on this server", "-"),
        ("Rewrite of a follow-up question", rewrite_host, rules_sent(rewrite_host)),
        ("Writing a library answer", answer_host, rules_sent(answer_host)),
    ]
    if config.get("FORRT_PAGES"):
        forrt_host = model_host(config, config.get("FORRT_ANSWER_MODEL") or config.get("CITATION_MODEL"))
        steps.append(("Writing an answer from FORRT pages", forrt_host, rules_sent(forrt_host)))
    steps.append(("Topic check and FORRT page choice (decision models)", decision_host,
                  "Production sends ZDR and denies data collection. Development sends no rules."
                  if decision_host == "openrouter.ai" else "not OpenRouter"))
    there = provider_rules(contabo)
    keys = list(dict.fromkeys([*RULES, *here, *there]))
    return {"steps": steps,
            "rules": [(RULES.get(k, k), here.get(k, "not set"), there.get(k, "not set") if contabo else NOT_RECORDED)
                      for k in keys]}


def shown_path(path: str) -> str:
    """The configured path; an absolute one (a private folder name) only by its last part."""
    return Path(path).name if Path(path).is_absolute() else Path(path).as_posix()


def files_info(directory: Path) -> Dict[str, str]:
    """Size and date of the last change of a folder's files."""
    stats = [p.stat() for p in directory.glob("*") if p.is_file()] if directory.is_dir() else []
    if not stats:
        return {"size": NOT_RECORDED, "generated": NOT_RECORDED}
    newest = datetime.fromtimestamp(max(s.st_mtime for s in stats))
    return {"size": f"{sum(s.st_size for s in stats) / 1e6:,.0f} MB", "generated": f"{newest:%d %b %Y %H:%M}"}


_contents: Dict[int, Dict[str, Any]] = {}  # per loaded service: counting 166,000 chunks once is enough


# source of a paper -> (name, how its text was made, what is kept from the original)
GROBID_KEEPS = ("Title, abstract, section headings and paragraphs, figure and table captions. Figures, the contents of "
                "tables and the reference list are left out")
SOURCES = {
    "justos": ("JUST-OS papers", "PDF converted with marker", "Text, headings and tables. Images are left out"),
    "cluster": ("FORRT cluster papers", "PDF converted with GROBID (a few with pymupdf4llm)", GROBID_KEEPS),
    "curated": ("Full texts added later (./run curate)", "PDF converted with GROBID", GROBID_KEEPS),
    "hand": ("Files downloaded by hand", "File converted with GROBID (a few as plain PDF text)", GROBID_KEEPS),
    "web": ("Web pages", "Downloaded page, no PDF", "The main text of the page"),
    "card": ("Abstract cards (no full text)", "Written from FORRT's resource list, no PDF",
             "Title, authors, year, type, cluster, FORRT's summary, the abstract and the link"),
    "unknown": ("Source not recorded", NOT_RECORDED, NOT_RECORDED),
}


def plain(metadata: Dict[str, Any]) -> Dict[str, str]:
    """Metadata as text (10 documents hold every value wrapped in a dict, issue #24)."""
    return {k: str((next(iter(v.values()), "") if isinstance(v, dict) else v) or "")
            for k, v in plain_metadata(metadata).items()}


def documents(nodes) -> List[Dict[str, str]]:
    """The metadata of each document of (node id, node) pairs, once."""
    found = {}
    for node_id, node in nodes:
        found.setdefault(node.ref_doc_id or node_id, node.metadata)
    return [plain(meta) for meta in found.values()]


def title_key(title: str) -> str:
    return re.sub(r"[^a-z0-9]", "", title.lower())


HAND_RUNS = ("lukas", "muenster")  # run names of files people downloaded themselves


def by_hand_run(run: str) -> bool:
    return any(name in run for name in HAND_RUNS)


def curation_runs(data: Path) -> Dict[str, str]:
    """{DOI or title: the ./run curate run that added it}, from each run's metadata.csv."""
    runs: Dict[str, str] = {}
    for path in sorted(data.glob("curation/*/metadata.csv")):
        with open(path, encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                for key in ((row.get("doi") or "").lower().strip(), title_key(row.get("title") or "")):
                    if key:
                        runs.setdefault(key, path.parent.name)
    return runs


def source_of(meta: Dict[str, str], runs: Dict[str, str], data: Path) -> str:
    if meta.get("material_type", "").startswith(CARD_TYPE):
        return "card"
    if "source_file" in meta:  # scripts/convert_cluster_pdfs.py
        return "cluster"
    if "timestamp" in meta:  # the JUST-OS sheet's columns
        return "justos"
    run = runs.get(meta.get("doi", "").lower().strip()) or runs.get(title_key(meta.get("title", "")))
    if not run:
        return "unknown"
    if by_hand_run(run):
        return "hand"
    return "curated" if (data / "pdfs" / "curation" / run).is_dir() else "web"


# counted when the cluster papers were added (12 Nov 2026, docs/data.md); the build wrote no file with them
CLUSTER_DUPLICATES = "247 identical files, 58 further copies of a paper, 105 already among the JUST-OS papers"


def skipped_as_duplicate(data: Path, runs: List[str]):
    """Resources a ./run curate run left out because the index had them (its report.csv)."""
    reports = [data / "curation" / run / "report.csv" for run in runs]
    reports = [path for path in reports if path.is_file()]
    if not reports:
        return NOT_RECORDED
    found = 0
    for path in reports:
        with open(path, encoding="utf-8-sig", newline="") as f:
            found += sum(row.get("outcome") in ("duplicate", "already_indexed") for row in csv.DictReader(f))
    return f"{found} already in the index, skipped"


def files(pattern_folders, suffix: str):
    """Number of files with this ending under the folders; NOT_RECORDED when none of them is here."""
    folders = [f for f in pattern_folders if f.is_dir()]
    if not folders:
        return NOT_RECORDED
    return sum(p.suffix.lower() == suffix for folder in folders for p in folder.rglob("*"))


def paper_tables(metas: List[Dict[str, str]], data: Path = Path("data")) -> Dict[str, Any]:
    """Where the papers come from, and FORRT's type labels split into full texts and abstract cards."""
    runs = curation_runs(data)
    counts = Counter(source_of(meta, runs, data) for meta in metas)
    run_names = sorted(set(runs.values()))
    by_hand = [r for r in run_names if by_hand_run(r)]
    downloaded = [r for r in run_names if r not in by_hand and (data / "pdfs" / "curation" / r).is_dir()]
    pages = [r for r in run_names if r not in by_hand and r not in downloaded]
    folders = {  # source -> (PDF folders, Markdown folders)
        "justos": ([data / "pdfs/justos_content"], [data / "markdown/justos"]),
        "cluster": ([data / "pdfs/forrt_clusters"], [data / "markdown/forrt_clusters"]),
        "curated": ([data / "pdfs/curation" / r for r in downloaded], [data / "markdown/curation" / r for r in downloaded]),
        "hand": ([data / "pdfs/curation" / r for r in by_hand], [data / "markdown/curation" / r for r in by_hand]),
        "web": ([], [data / "markdown/curation" / r for r in pages]),
        "card": ([], [data / "markdown/abstract_cards"]),
    }
    duplicates = {"cluster": CLUSTER_DUPLICATES, "curated": skipped_as_duplicate(data, downloaded),
                  "hand": skipped_as_duplicate(data, by_hand), "web": skipped_as_duplicate(data, pages)}
    sources = []
    for key, (name, how, keeps) in SOURCES.items():
        if counts[key]:
            pdfs, markdown = folders.get(key, ([], []))
            sources.append({"name": name, "how": how, "keeps": keeps, "documents": counts[key],
                            "duplicates": duplicates.get(key, NOT_RECORDED),
                            "pdfs": files(pdfs, ".pdf") if pdfs else "none",
                            "markdown": files(markdown, ".md")})
    labels: Dict[str, List[int]] = {}
    for meta in metas:
        kind = meta.get("material_type", "")
        card = kind.startswith(CARD_TYPE)
        label = kind[len(CARD_TYPE):].lstrip(": ") if card else kind
        labels.setdefault(label or NOT_RECORDED, [0, 0])[card] += 1
    return {"sources": sources,
            "labels": [(label, full, card) for label, (full, card) in sorted(labels.items(), key=lambda x: -sum(x[1]))]}


_contents: Dict[int, Dict[str, Any]] = {}  # per loaded service: counting 183,000 chunks once is enough


def index_contents(rag) -> Optional[Dict[str, Any]]:
    """Chunks, documents, sources and type labels of the loaded paper index, without the FORRT content chunks added
    to it at start; None while it is not loaded."""
    if not hasattr(rag, "document_retriever"):
        return None
    if id(rag) not in _contents:
        try:
            index = getattr(rag._retriever, "vector_retriever", rag._retriever)._index
            content = getattr(rag, "forrt_content", None)
            added = {node.node_id for node in content.nodes} if content else set()
            metas = documents((node_id, node) for node_id, node in index.docstore.docs.items() if node_id not in added)
            _contents[id(rag)] = {
                **paper_tables(metas), "documents": len(metas),
                "chunks": int(index.vector_store._faiss_index.ntotal) - len(added),
                "dimension": int(index.vector_store._faiss_index.d)}
        except Exception as e:  # the page must still show the rest
            logger.warning(f"/settings could not read the index: {e}")
            return None
    return _contents[id(rag)]


def web_link(url: str) -> str:
    return url if url.startswith(("https://", "http://")) else ""


def content_tables(content) -> Dict[str, Any]:
    """The stored FORRT pages (title, link), the replication atlas pages and the glossary entries per language."""
    metas = documents((node.node_id, node) for node in content.nodes) if content else []
    languages = Counter(m.get("language") or NOT_RECORDED for m in metas if m.get("material_type") == GLOSSARY_TYPE)
    return {
        "links": sorted({(m.get("title", ""), web_link(m.get("link_to_resource", "")))
                         for m in metas if m.get("material_type") == "FORRT page"}, key=lambda x: x[1]),
        "languages": languages.most_common(),
        "atlas": [(r.get("title", "").replace(" (replication atlas)", ""), web_link(r.get("url", "")), r.get("doi", ""))
                  for r in content.atlas] if content else [],
        "own": sum(m.get("material_type") == "FORRT document" for m in metas),
        "sites": [(web_link(site.split(" ")[0]), site, n) for site, n in content.info.get("sites", {}).items()]
                 if content else []}


PAGE_KINDS = {  # page_kind of scripts/build_forrt_pages.py
    "org_info": "About FORRT", "get_involved": "How to take part", "team_or_project": "A team or project",
    "event_or_news": "An event, news item or newsletter", "teaching_material": "Teaching material",
    "listing": "A list or overview page", "tool": "A tool or web app", "curated_resource": "A curated resource",
    "other": "Anything else",
}


def vector_spaces(config: Dict[str, Any], rag=None) -> List[Dict[str, Any]]:
    """The searchable stores of this server: the paper index, the FORRT page index, the answer cache."""
    store = Path(config.get("VECTOR_STORE") or "")
    try:
        manifest = read_manifest(store) or {}
    except (OSError, ValueError):
        manifest = {}
    contents = index_contents(rag) or {}

    def known(name: str, manifest_name: str):
        return contents.get(name, manifest.get(manifest_name, NOT_RECORDED))

    paper = {
        "name": "Open science papers", "file": shown_path(str(store)), "in_use": True,
        "stores": "Text chunks of the documents and one vector per chunk (FAISS)",
        "model": config.get("EMBEDDING_MODEL"), "chunk_size": manifest.get("chunk_size") or NOT_RECORDED,
        "documents": known("documents", "document_count"), "chunks": known("chunks", "vector_count"),
        "dimension": known("dimension", "dimension"), "sources": contents.get("sources", []),
        "labels": contents.get("labels", []), **files_info(store)}

    content_dir = Path(config.get("FORRT_CONTENT_STORE") or "")
    content = getattr(rag, "forrt_content", None)
    try:
        stored = read_manifest(content_dir) or {}
    except (OSError, ValueError):
        stored = {}
    forrt = {
        "name": "FORRT content", "file": shown_path(str(content_dir)), "in_use": content is not None,
        "stores": "Text chunks and vectors of downloaded forrt.org pages, the glossary and own Markdown files",
        "model": config.get("EMBEDDING_MODEL"), "documents": stored.get("document_count", NOT_RECORDED),
        "chunks": stored.get("vector_count", NOT_RECORDED), "dimension": stored.get("dimension", NOT_RECORDED),
        "chunk_size": stored.get("chunk_size") or NOT_RECORDED, **content_tables(content),
        **files_info(content_dir)}

    pages_dir = Path(config.get("FORRT_PAGES_DIR") or "")
    try:
        records = json.loads((pages_dir / "index.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        records = []
    pages = {
        "name": "FORRT web pages", "file": shown_path(str(pages_dir)), "in_use": bool(config.get("FORRT_PAGES")),
        "stores": "One description and vector per forrt.org page, not the page text",
        "model": config.get("EMBEDDING_MODEL"), "documents": len(records) or NOT_RECORDED,
        "kinds": [(kind, PAGE_KINDS.get(kind, ""), n) for kind, n in
                  Counter(r.get("page_kind") or NOT_RECORDED for r in records).most_common()],
        "links": sorted(((r.get("title", ""), web_link(r.get("url", "")), r.get("page_kind") or NOT_RECORDED)
                         for r in records), key=lambda x: x[1]),
        **files_info(pages_dir)}

    cache = {
        "name": "Answer cache", "file": "Redis", "in_use": bool(config.get("ANSWER_CACHE_TTL")),
        "stores": "Vectors of answered questions and their answers", "model": config.get("EMBEDDING_MODEL"),
        "size": NOT_RECORDED, "generated": "while running"}
    return [paper, forrt, pages, cache]


def other_indexes(config: Dict[str, Any], root: Path = Path("data/indexes_other")) -> List[Dict[str, str]]:
    """Index folders on disk that the app does not use."""
    in_use = Path(config.get("VECTOR_STORE") or "").resolve()
    return [{"model": folder.parent.name, "name": folder.name, **files_info(folder)}
            for folder in sorted(root.glob("*/*")) if folder.is_dir() and folder.resolve() != in_use]


def page(config: Dict[str, Any], rag=None) -> Dict[str, Any]:
    """Everything templates/settings.html shows."""
    s = architecture.Settings(config)
    constants = architecture.constants(config)
    from just_os.app import MAX_CHAT_BYTES, MAX_REQUEST_BYTES  # the limits #84 enforces
    fixed = [  # numbers that live in the code, not in the settings
        ("Largest request to /chat (HTTP 413 above it)",
         f"{MAX_CHAT_BYTES // 1024} KB. Checked before the request is read into memory, so a huge request cannot fill "
         "the server's memory. A question of the longest allowed length is at most about 24 KB."),
        ("Largest request to every other page (HTTP 413 above it)",
         f"{MAX_REQUEST_BYTES // 1024 // 1024} MB. The biggest real request is saving a full /review form."),
        ("Server threads (PYTHON_MAX_THREADS)",
         f"{int(os.getenv('PYTHON_MAX_THREADS', 16))} per server process. Each answer being written holds one for up to "
         "minutes; see the answer limits above."),
        ("Earlier turns given to the answer model", constants.history_turns),
        ("Characters of an earlier answer read by the rewrite", constants.rephrase_answer_chars),
        ("Chunk overlap of new builds (tokens, library default)", constants.chunk_overlap),
        ("Citations asked for per 100 words", constants.citations_per_100_words),
    ]
    return {"sections": {title: rows(s, names) for title, names in SECTIONS.items()}, "steps": model_steps(config),
            "fixed": fixed, "spaces": vector_spaces(config, rag), "others": other_indexes(config),
            "privacy": privacy(config, contabo_routing())}
