import csv
import json
import logging
from pathlib import Path
import threading
import time
from typing import Dict, Any, List, Optional, Tuple

import numpy as np
from llama_index.core import StorageContext, load_index_from_storage
from llama_index.core.base.embeddings.base import BaseEmbedding
from llama_index.core.bridge.pydantic import PrivateAttr
from llama_index.embeddings.huggingface import HuggingFaceEmbedding
from llama_index.vector_stores.faiss import FaissVectorStore

from config.settings import get_config
from just_os import forrt_content, trace
from just_os.clusters import CLUSTERS
from just_os.references import normalize_doi
from just_os.reference_lookup import ReferenceLookup
from just_os.chat_manager import ChatManager
from just_os.manifest import check_index_dir, embedder_dimension, read_manifest
from just_os.hybrid import excluded_node_ids, search_retriever
from just_os.qualle import Qualle, excluded_documents
from just_os.voyage import Voyage, is_voyage, voyage_dimension

logger = logging.getLogger(__name__)


class VoyageEmbedding(BaseEmbedding):
    """llama-index wrapper of just_os.voyage: questions as "query", passages as "document"."""

    _voyage: Voyage = PrivateAttr()

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._voyage = Voyage(self.model_name)

    @property
    def embedding_dimension(self) -> Optional[int]:
        return voyage_dimension(self.model_name)

    def _get_query_embedding(self, query: str) -> List[float]:
        return self._voyage.query(query)

    def _get_text_embedding(self, text: str) -> List[float]:
        return self._voyage.embed([text], "document")[0].tolist()

    async def _aget_query_embedding(self, query: str) -> List[float]:
        return self._get_query_embedding(query)


# Singleton instance for the RAG service. One lock: requests that arrive while the models load wait for that
# load instead of starting their own (each load holds ~4 GB, so parallel loads ran the pod out of memory).
_rag_service_instance: Optional[Qualle] = None
_rag_lock = threading.Lock()
# The last failed load: callers within INIT_RETRY_SECONDS get this error at once instead of loading again,
# so a broken index or a missing model cannot turn every request into a new ~1 min load. After that one
# caller tries again (Docker Compose restarts nothing; on Kubernetes the startup probe on /ready restarts the pod).
_rag_init_error: Optional[str] = None
_rag_init_failed_at = 0.0
INIT_RETRY_SECONDS = 60


def rag_status() -> Tuple[bool, Optional[str]]:
    """(loaded, last load error) without loading or waiting for the lock (for /ready)."""
    return _rag_service_instance is not None, _rag_init_error


def create_embedding_model(config: Dict[str, Any]):
    """
    Create and initialize the embedding model.

    Args:
        config: Configuration dictionary

    Returns:
        The initialized embedding model
    """
    try:
        if is_voyage(config["EMBEDDING_MODEL"]):
            return VoyageEmbedding(model_name=config["EMBEDDING_MODEL"])
        return HuggingFaceEmbedding(model_name=config["EMBEDDING_MODEL"])
    except Exception as e:
        logger.error(f"Failed to initialize embedding model: {str(e)}")
        raise


class TracedFaissVectorStore(FaissVectorStore):
    """Separate the vector store query from llama-index's subsequent document reads."""

    @trace.span("FAISS")
    def query(self, query, **kwargs):
        return super().query(query, **kwargs)


def load_index(config: Dict[str, Any], embed_model):
    persist_dir = config["VECTOR_STORE"]
    vector_store = TracedFaissVectorStore.from_persist_dir(persist_dir)
    # manifest.json (new indexes): the vectors are the size and model it names (ValueError otherwise); an older folder
    # is only checked against the embedder's vector size, when known
    dimension = getattr(getattr(vector_store, "_faiss_index", None), "d", None)
    if dimension is not None:
        check_index_dir(persist_dir, config.get("EMBEDDING_MODEL", ""), dimension, embedder_dimension(embed_model))
    storage_context = StorageContext.from_defaults(vector_store=vector_store, persist_dir=persist_dir)
    return load_index_from_storage(storage_context=storage_context, embed_model=embed_model)


def index_docs(index):
    """All chunks of the index as {node_id: node}. llama-index rebuilds every node from the stored JSON on each
    `docstore.docs` access (estimated from a synthetic index: about a second and a few hundred MB at the full index's
    166k chunks), so start-up reads it once here
    and hands the dict to everything that needs it; None without a docstore (test doubles)."""
    try:
        return index.docstore.docs
    except AttributeError:
        return None


def create_retriever(config: Dict[str, Any], embed_model, index=None, docs=None):
    """
    Create and initialize the retriever component.

    Args:
        config: Configuration dictionary
        embed_model: The embedding model to use

    Returns:
        The initialized retriever
    """
    try:
        index = index if index is not None else load_index(config, embed_model)
        top_k = config["RETRIEVER_TOP_K"]
        # chunks of excluded documents (config/index_corrections.json) are fetched in addition and dropped before the
        # cut to top_k, so they never take a valid chunk's place
        excluded = excluded_documents(config.get("INDEX_CORRECTIONS_FILE"))
        mode = config.get("SEARCH_MODE", "vector")
        if docs is None and (excluded or mode != "vector"):
            docs = index.docstore.docs
        excluded_ids = excluded_node_ids(docs.values(), excluded) if excluded else frozenset()
        retriever = index.as_retriever(similarity_top_k=top_k + len(excluded_ids))
        nodes = list(docs.values()) if mode != "vector" else []
        return search_retriever(mode, retriever, nodes, top_k, excluded_ids)
    except Exception as e:
        logger.error(f"Failed to initialize retriever: {str(e)}")
        raise


def create_rag_service(
    config: Optional[Dict[str, Any]] = None, chat_manager: Optional[ChatManager] = None
) -> Qualle:
    """
    Create a RAG service (Qualle) instance with the necessary components.
    Uses a singleton pattern to avoid creating multiple instances.

    Args:
        config: Configuration dictionary. If None, uses the default config.
        chat_manager: Chat manager instance. If None, creates a new instance.

    Returns:
        Qualle: The initialized RAG service instance
    """
    global _rag_service_instance, _rag_init_error, _rag_init_failed_at

    # Return existing instance if available
    if _rag_service_instance is not None:
        return _rag_service_instance

    with _rag_lock:
        # a caller that waited for the lock finds the service another one just loaded, or its fresh error
        if _rag_service_instance is not None:
            return _rag_service_instance
        if _rag_init_error is not None and time.monotonic() - _rag_init_failed_at < INIT_RETRY_SECONDS:
            raise RuntimeError(f"RAG service failed to load (retry within {INIT_RETRY_SECONDS} s): {_rag_init_error}")
        try:
            _rag_service_instance = _build_rag_service(config, chat_manager)
        except Exception as e:
            _rag_init_error, _rag_init_failed_at = f"{e.__class__.__name__}: {e}", time.monotonic()
            logger.error(f"Failed to create RAG service: {str(e)}")
            raise
        _rag_init_error = None
        logger.debug("Created new Qualle instance")
        return _rag_service_instance


def check_release_inputs(config):
    """Check the stock public deployment before allocating model memory. Never log key values."""
    for key in ("LLM_API_KEY", "DECISION_API_KEY"):
        value = (config.get(key) or "").strip()
        if not value or value.startswith("missing-"):
            raise ValueError(f"Missing {key} for the public deployment")
    fixes = json.loads(Path(config["INDEX_CORRECTIONS_FILE"]).read_text(encoding="utf-8"))
    if not isinstance(fixes, dict) or not isinstance(fixes.get("exclude"), dict):
        raise ValueError("Missing index exclusions")
    with open(config["PUB_YEARS_FILE"], encoding="utf-8", newline="") as f:
        years = csv.DictReader(f, strict=True)
        if not {"doi", "year"}.issubset(years.fieldnames or ()):
            raise ValueError("Missing doi or year column in PUB_YEARS_FILE")
        seen = set()
        for row in years:
            year = row.get("year") or ""
            doi = normalize_doi(row["doi"])
            if None in row or not doi or len(year) != 4 or not year.isdecimal():
                raise ValueError(f"Invalid PUB_YEARS_FILE row {years.line_num}")
            if doi in seen:
                raise ValueError(f"Duplicate DOI in PUB_YEARS_FILE row {years.line_num}")
            seen.add(doi)
        if not seen:
            raise ValueError("No records in PUB_YEARS_FILE")
    if not Path(config["CLUSTERS_FILE"]).stat().st_size:
        raise ValueError("Empty CLUSTERS_FILE")


def check_release_index(config, key, count):
    manifest = read_manifest(config[key])
    if not count or not manifest or manifest.get("vector_count") != count:
        raise ValueError(f"{key} is empty or its manifest count does not match")
    if manifest.get("embedding_model") != config["EMBEDDING_MODEL"]:
        raise ValueError(f"{key} does not match EMBEDDING_MODEL")


def check_release_service(config, service):
    content = service.forrt_content
    if not content or not content.pages or (config.get("ATLAS_MAX_PAGES") and not content.atlas):
        raise ValueError("Missing FORRT content or replication atlas")
    check_release_index(config, "FORRT_CONTENT_STORE", len(content.nodes))
    if not service.forrt_pages:
        raise ValueError("Missing FORRT page descriptions")
    check_release_index(config, "FORRT_PAGES_DIR", len(service.forrt_pages.records))
    boost = getattr(service.document_retriever, "cluster_boost", None)
    if config.get("CLUSTER_BOOST"):
        if not boost or not boost.table:
            raise ValueError("Missing FORRT cluster data")
        centers = boost.centroids
        if (centers.ndim != 2 or len(centers) != len(CLUSTERS) or not np.isfinite(centers).all()
                or not centers.any(axis=1).all()):
            raise ValueError("Incomplete FORRT cluster centroids")
    if service.client_manager.client is None:
        raise ValueError("Could not initialize the answer provider")


def _build_rag_service(config: Optional[Dict[str, Any]], chat_manager: Optional[ChatManager]) -> Qualle:
    logger.debug("Initializing RAG components")

    # Use default config if not provided
    if config is None:  # without the app (eval scripts): the same AUTO_DEFAULTS as the app
        from just_os import eval_report
        from just_os.decisions import ROUTERS

        config = get_config()
        eval_report.apply_auto_defaults(config, ROUTERS)

    strict = config.get("REQUIRE_RELEASE_INPUTS")
    if strict:
        check_release_inputs(config)

    # Create chat manager if not provided
    if chat_manager is None:
        chat_manager = ChatManager()

    # Initialize embedding model
    embed_model = create_embedding_model(config)

    # Initialize retriever
    index = load_index(config, embed_model)
    if strict:
        check_release_index(config, "VECTOR_STORE", index.vector_store._faiss_index.ntotal)
    content = forrt_content.load(config, embed_model)  # None when off or not built: the papers still work
    if content is not None and not content.merge_into(index):
        content = None
    docs = index_docs(index)  # read once; released when start-up ends
    retriever = create_retriever(config, embed_model, index, docs)
    # Questions about one specific paper (by DOI, title or authors) are answered from it alone
    references = (ReferenceLookup.from_index(index, embed_model, config.get("PUB_YEARS_FILE"),
                                             excluded_documents(config.get("INDEX_CORRECTIONS_FILE")), docs=docs)
                  if config.get("REFERENCE_LOOKUP", True) else None)

    service = Qualle(config, chat_manager, embed_model, retriever, references, docs=docs)
    service.forrt_content = content
    if content is not None and service.forrt_pages is not None:
        service.forrt_pages.content = content  # stored pages are read from it, not fetched
    if strict:
        check_release_service(config, service)
    return service
