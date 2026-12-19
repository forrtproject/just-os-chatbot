"""The /settings team page: every chosen setting at a glance, read-only, from the running app.

Only the settings named in SECTIONS are shown, so a new setting never appears by accident. Keys show as set or not
set, and passwords inside URLs are removed. Values come from config/settings.py (code default), this server's config
and deploy/kubernetes/just-os.yaml (public deployment), as on /architecture.
"""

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

logger = logging.getLogger(__name__)

NOT_RECORDED = "not recorded"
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


def count(nodes) -> Dict[str, Any]:
    """Documents and their types and languages of (node id, node) pairs."""
    documents = {}
    for node_id, node in nodes:
        documents.setdefault(node.ref_doc_id or node_id, node.metadata)
    types, languages = Counter(), Counter()
    for meta in documents.values():
        for counter, field in ((types, "material_type"), (languages, "language")):
            value = meta.get(field)
            if isinstance(value, dict):  # the 10 documents with every value wrapped (issue #24)
                value = next(iter(value.values()), "")
            counter[str(value or "") or NOT_RECORDED] += 1
    return {"documents": len(documents), "types": types.most_common(8), "languages": languages.most_common(8)}


def index_contents(rag) -> Optional[Dict[str, Any]]:
    """Chunks, documents and their types and languages of the loaded paper index, without the FORRT content chunks
    added to it at start; None while it is not loaded."""
    if not hasattr(rag, "document_retriever"):
        return None
    if id(rag) not in _contents:
        try:
            index = getattr(rag._retriever, "vector_retriever", rag._retriever)._index
            content = getattr(rag, "forrt_content", None)
            added = {node.node_id for node in content.nodes} if content else set()
            _contents[id(rag)] = {
                **count((node_id, node) for node_id, node in index.docstore.docs.items() if node_id not in added),
                "chunks": int(index.vector_store._faiss_index.ntotal) - len(added),
                "dimension": int(index.vector_store._faiss_index.d)}
        except Exception as e:  # the page must still show the rest
            logger.warning(f"/settings could not read the index: {e}")
            return None
    return _contents[id(rag)]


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
        "dimension": known("dimension", "dimension"), "types": contents.get("types", []),
        "languages": contents.get("languages", []), **files_info(store)}

    content_dir = Path(config.get("FORRT_CONTENT_STORE") or "")
    content = getattr(rag, "forrt_content", None)
    try:
        stored = read_manifest(content_dir) or {}
    except (OSError, ValueError):
        stored = {}
    counted = count((node.node_id, node) for node in content.nodes) if content else {}
    forrt = {
        "name": "FORRT content", "file": shown_path(str(content_dir)), "in_use": content is not None,
        "stores": "Text chunks and vectors of downloaded forrt.org pages, the glossary and own Markdown files",
        "model": config.get("EMBEDDING_MODEL"), "documents": stored.get("document_count", NOT_RECORDED),
        "chunks": stored.get("vector_count", NOT_RECORDED), "dimension": stored.get("dimension", NOT_RECORDED),
        "chunk_size": stored.get("chunk_size") or NOT_RECORDED, "types": counted.get("types", []),
        "languages": counted.get("languages", []), "sites": list(content.info.get("sites", {}).items()) if content else [],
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
        "types": Counter(r.get("page_kind") or r.get("section") or NOT_RECORDED for r in records).most_common(8),
        **files_info(pages_dir)}

    cache = {
        "name": "Answer cache", "file": "Redis", "in_use": bool(config.get("ANSWER_CACHE_TTL")),
        "stores": "Vectors of answered questions and their answers", "model": config.get("EMBEDDING_MODEL"),
        "size": NOT_RECORDED, "generated": "while running", "types": []}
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
