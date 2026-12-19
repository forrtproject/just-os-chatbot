"""The FORRT content index (FORRT_CONTENT_STORE): downloaded forrt.org pages, the glossary and own Markdown files,
built by scripts/build_forrt_content.py.

It is stored apart from the papers, so it can be rebuilt on its own. At start its chunks are added to the loaded paper
index in memory (no embedding: the stored vectors), so both are searched together and ranked by one score. A missing
or broken content index is skipped with a warning: the papers and the FORRT page links still work.
"""

import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np
from llama_index.core import StorageContext
from llama_index.vector_stores.faiss import FaissVectorStore

from just_os.manifest import check_index_dir, embedder_dimension

logger = logging.getLogger(__name__)

PAGES_FILE = "pages.json"  # {"pages": {url: {"title", "markdown"}}, "hash", "sites": {site: pages}}


class ForrtContent:
    def __init__(self, directory: Path, embed_model, config: Dict[str, Any]):
        vector_store = FaissVectorStore.from_persist_dir(str(directory))
        self.faiss = vector_store._faiss_index
        check_index_dir(str(directory), config.get("EMBEDDING_MODEL", ""), self.faiss.d,
                        embedder_dimension(embed_model))
        storage = StorageContext.from_defaults(vector_store=vector_store, persist_dir=str(directory))
        rows = storage.index_store.index_structs()[0].nodes_dict  # {faiss row: node id}
        self.nodes = [storage.docstore.get_node(rows[str(i)]) for i in range(self.faiss.ntotal)]
        for i, node in enumerate(self.nodes):
            node.embedding = self.faiss.reconstruct(i).tolist()
        self.info = json.loads((directory / PAGES_FILE).read_text(encoding="utf-8"))
        self.pages: Dict[str, Dict[str, str]] = self.info["pages"]
        self.floor = float(config.get("MIN_VECTOR_SIMILARITY") or 0)

    def merge_into(self, index) -> bool:
        """Add the chunks to the loaded paper index; False (and a warning) when the vectors have another size."""
        size = index.vector_store._faiss_index.d
        if size != self.faiss.d:  # FAISS would fail the whole start-up
            logger.warning(f"FORRT content index left out: its vectors have {self.faiss.d} numbers, the papers' {size}")
            return False
        index.insert_nodes(self.nodes)
        return True

    def search(self, vector, limit: int = 2) -> List[Dict[str, str]]:
        """The stored pages closest to the question: [{url, title}], best first, above the similarity floor."""
        query = np.asarray(vector, dtype=np.float32).reshape(1, -1)
        query = query / (np.linalg.norm(query) or 1)
        distances, rows = self.faiss.search(query, min(20, self.faiss.ntotal))
        found: Dict[str, str] = {}
        for distance, row in zip(distances[0], rows[0]):
            if row < 0 or 1 - distance / 2 < self.floor:  # unit vectors: squared L2 = 2 - 2 cosine
                continue
            url = self.nodes[row].metadata.get("link_to_resource")
            if url in self.pages:
                found.setdefault(url, self.pages[url]["title"])
        return [{"url": url, "title": title} for url, title in list(found.items())[:limit]]


def load(config: Dict[str, Any], embed_model) -> Optional[ForrtContent]:
    directory = config.get("FORRT_CONTENT_STORE")
    if not directory:
        return None
    try:
        content = ForrtContent(Path(directory), embed_model, config)
    except Exception as e:  # the other two vector spaces must keep working
        logger.warning(f"FORRT content index not loaded from {directory}: {e.__class__.__name__}: {e}; "
                       "build it with ./run forrt-content")
        return None
    logger.info(f"FORRT content: {len(content.nodes)} chunks, {len(content.pages)} pages from {directory}")
    return content
