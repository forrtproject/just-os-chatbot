"""The /settings team page: every chosen setting at a glance, read-only, from the running app.

Only the settings named in SECTIONS are shown, so a new setting never appears by accident. Keys show as set or not
set, and passwords inside URLs are removed. Values come from config/settings.py (code default), this server's config
and deploy/kubernetes/just-os.yaml (public deployment), as on /architecture.
"""

import csv
import json
import logging
import re
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlsplit

from just_os import architecture
from just_os.decisions import is_unigpt_model
from just_os.manifest import read_manifest
from just_os.references import GLOSSARY_TYPE, plain_metadata

logger = logging.getLogger(__name__)

NOT_RECORDED = "not recorded"
CARD_TYPE = "FORRT abstract card"  # scripts/build_abstract_cards.py
URL_PASSWORD = re.compile(r"(://)[^/@\s]+@")
URL_QUERY = re.compile(r"(://[^?\s]*)\?\S*")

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
        ("Provider rules sent to OpenRouter (empty = its default routing)", "LLM_PROVIDER_ROUTING"),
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
        ("Requests allowed per client", "RATE_LIMIT"),
        ("Team pages off and nothing saved (public mode)", "PROD_MODE"),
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
        out.append(dict(row, label=label))
    return out


def host(url: str) -> str:
    return urlsplit(url or "").hostname or "?"


def model_steps(config: Dict[str, Any]) -> List[Dict[str, str]]:
    """Which model does each step, where it runs, and whether the step is on."""

    def where(model: str) -> str:
        if model and model == config.get("OPENSCHOLAR_MODEL") and config.get("OPENSCHOLAR_BASE_URL"):
            return host(config["OPENSCHOLAR_BASE_URL"])
        if is_unigpt_model(model) and config.get("UNIGPT_API_KEY"):
            return host(config.get("UNIGPT_BASE_URL"))
        return host(config.get("BASE_URL"))

    def step(name, model, place=None, on=True):
        return {"step": name, "model": model or "none", "where": place or where(model), "on": "on" if on else "off"}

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
    "hand": ("Files downloaded by hand", "File converted with GROBID", GROBID_KEEPS),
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
    if "lukas" in run:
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
    by_hand = [r for r in run_names if "lukas" in r]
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
    """The stored FORRT pages (title, link) and the glossary entries per language."""
    metas = documents((node.node_id, node) for node in content.nodes) if content else []
    languages = Counter(m.get("language") or NOT_RECORDED for m in metas if m.get("material_type") == GLOSSARY_TYPE)
    return {
        "links": sorted({(m.get("title", ""), web_link(m.get("link_to_resource", "")))
                         for m in metas if m.get("material_type") == "FORRT page"}, key=lambda x: x[1]),
        "languages": languages.most_common(),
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
    fixed = [  # numbers that live in the code, not in the settings
        ("Earlier turns given to the answer model", constants.history_turns),
        ("Characters of an earlier answer read by the rewrite", constants.rephrase_answer_chars),
        ("Chunk overlap of new builds (tokens, library default)", constants.chunk_overlap),
        ("Citations asked for per 100 words", constants.citations_per_100_words),
    ]
    return {"sections": {title: rows(s, names) for title, names in SECTIONS.items()}, "steps": model_steps(config),
            "fixed": fixed, "spaces": vector_spaces(config, rag), "others": other_indexes(config)}
