"""The FORRT content index (FORRT_CONTENT_STORE): downloaded forrt.org pages, the glossary and own Markdown files,
built by scripts/build_forrt_content.py.

It is stored apart from the papers, so it can be rebuilt on its own. At start its chunks are added to the loaded paper
index in memory (no embedding: the stored vectors), so both are searched together and ranked by one score. A missing
or broken content index is skipped with a warning: the papers and the FORRT page links still work.
"""

import json
import logging
import re
from functools import cached_property
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np
from llama_index.core import StorageContext
from llama_index.vector_stores.faiss import FaissVectorStore

from just_os.evidence import GLOSSARY, glossary_entries, glossary_names, is_glossary_entry, requested_definitions
from just_os.manifest import check_index_dir, embedder_dimension
from just_os.references import DOI_PATTERN, plain_metadata

logger = logging.getLogger(__name__)

PAGES_FILE = "pages.json"  # {"pages": {url: {"title", "markdown"}}, "hash", "sites": {site: pages}}


class ForrtContent:
    atlas: List[Dict[str, Any]] = []  # replication atlas studies (link, description); read live when a question matches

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
        self.load_atlas(directory, float(config.get("ATLAS_MIN_SIMILARITY") or 0))

    def atlas_search(self, question: str, vector, limit: int = 2) -> List[Dict[str, Any]]:
        """Replication atlas studies for a question: those whose DOI it names, then the closest descriptions with a
        cosine of at least ATLAS_MIN_SIMILARITY; at most `limit`."""
        if not self.atlas or limit <= 0:
            return []
        named = [doi.rstrip(".,;:)?!]").lower() for doi in DOI_PATTERN.findall(question)]
        rows = [self.atlas_by_doi[doi] for doi in named if doi in self.atlas_by_doi]
        if vector is not None:
            query = np.asarray(vector, dtype=np.float32).reshape(-1)
            scores = self.atlas_vectors @ (query / (np.linalg.norm(query) or 1))
            rows += [int(i) for i in np.argsort(-scores)[:limit] if scores[i] >= self.atlas_floor]
        return [self.atlas[i] for i in list(dict.fromkeys(rows))[:limit]]

    def load_atlas(self, directory: Path, floor: float) -> None:
        """The atlas list of scripts/build_atlas.py; without it (or when broken) the content index works alone."""
        try:
            records = json.loads((directory / "atlas.json").read_text(encoding="utf-8"))
            vectors = np.load(directory / "atlas.npy").astype(np.float32)
            if len(records) != len(vectors) or (len(records) and vectors.shape[1] != self.faiss.d):
                raise ValueError(f"{len(records)} studies, vectors of shape {vectors.shape}")
        except Exception as e:
            logger.warning(f"Replication atlas list not loaded from {directory}: {e.__class__.__name__}: {e}")
            return
        self.atlas, self.atlas_vectors, self.atlas_floor = records, vectors, floor
        self.atlas_by_doi = {r["doi"]: i for i, r in enumerate(records)}
        logger.info(f"Replication atlas: {len(records)} studies")

    def merge_into(self, index) -> bool:
        """Add the chunks to the loaded paper index; False (and a warning) when the vectors have another size."""
        size = index.vector_store._faiss_index.d
        if size != self.faiss.d:  # FAISS would fail the whole start-up
            logger.warning(f"FORRT content index left out: its vectors have {self.faiss.d} numbers, the papers' {size}")
            return False
        index.insert_nodes(self.nodes)
        return True

    @cached_property
    def glossary_pages(self):
        """Only entries with their own stored page. A language landing page is not a term."""
        pages = {}
        for i, node in enumerate(self.nodes):
            url = plain_metadata(node.metadata).get("link_to_resource")
            if url in self.pages and is_glossary_entry(url):
                pages[i] = node
        terms = glossary_entries(pages)
        # Drop a trailing qualifier only if the shorter name unambiguously identifies one concept.
        aliases, exact = {}, set()
        for concept, versions in terms.items():
            for name in glossary_names(concept, versions):
                name = name.casefold()
                exact.add(name)
                short = re.split(r"\s+\([^()]+\)$|（", name)[0].strip()
                if short and short != name:
                    aliases.setdefault(short, set()).add(concept)
        for name, concepts in aliases.items():
            if len(concepts) == 1 and name not in exact:
                terms[name] = terms[next(iter(concepts))]
        return terms

    def glossary_entry(self, question, language):
        """Resolve a named website entry independently of vector rank, using only indexed URLs."""
        # "Glossary of ..." names the collection, even when its subject also has a definition.
        question = re.sub(r"\bglossary of\b.*?(?=\b(?:entry|definition|page)\b|$)", "glossary ", question, flags=re.I)
        marker = GLOSSARY.search(question)
        if not marker:
            return None
        # Prefer the term after the glossary name in every supported language. The words
        # before it may name the collection, even if they are themselves an indexed concept.
        matches = requested_definitions(question[marker.start():], self.glossary_pages, language, 1)
        if not matches:
            # Allow "the X entry in the glossary", but never turn a miss for "glossary
            # entry for Y" or a question about having a glossary into a hit for its subject.
            suffix = question[marker.end():]
            if re.search(r"\b(?:for|on|about|zu|zum|zur|für|über|için|عن)\b|中的|条目", suffix, re.I):
                return None
            if (not suffix.strip() and re.search(r"\b(?:have|is there) an?\b", question, re.I)
                    and not re.search(r"\b(?:entry|definition|in)\b", question, re.I)):
                return None
            matches = requested_definitions(question[:marker.end()], self.glossary_pages, language, 1)
        if not matches:
            return None
        meta = plain_metadata(matches[0].metadata)
        title = meta["title"]
        if meta["language"] != language:
            title += f" (fallback, no indexed {language.title()} entry)"
        return {"url": meta["link_to_resource"], "title": title}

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
