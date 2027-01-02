"""Bounded offline #104 probe. Run from the project root with PYTHONPATH=. (docs/latency.md)."""

import math
import os
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import faiss
import numpy as np
from llama_index.core import StorageContext, VectorStoreIndex
from llama_index.core.embeddings import MockEmbedding
from llama_index.core.schema import TextNode

from just_os.forrt_pages import ForrtPages
from just_os.qualle import DocumentRetriever
from just_os.rag_service import TracedFaissVectorStore
from just_os.reference_lookup import ReferenceLookup
from test_qualle import CONFIG, make_qualle

PAIRS = [
    ("How should I conduct a direct replication of a published psychology experiment?", "How do I preregister it?"),
    ("What does the paper with DOI 10.1126/science.aac4716 report about how many psychology findings replicated?",
     "What counts as a successful replication?"),
    ("Welche praktischen Schritte empfiehlst du, um Forschungsdaten nach den FAIR-Prinzipien zu teilen?",
     "And what specific challenges do researchers face when applying those principles to sensitive human-subjects data?"),
]


class Replay(MockEmbedding):
    """Use local vectors in place of inference. No network or model downloads."""

    def _get_query_embedding(self, query):
        return VECTORS[sum(map(ord, query)) % len(VECTORS)].tolist()


VECTORS = np.load("data/indexes/forrt_pages/vectors.npy")


def fixture():
    embed = Replay(embed_dim=1024)
    raw = faiss.IndexScalarQuantizer(1024, faiss.ScalarQuantizer.QT_fp16)
    store = TracedFaissVectorStore(faiss_index=raw)
    nodes = [TextNode(text=f"Open data and replication, example {i}.", embedding=VECTORS[i % len(VECTORS)].tolist(),
                      metadata={"title": f"Example {i}", "doi": "10.1126/science.aac4716" if i == 0 else ""})
             for i in range(2048)]
    index = VectorStoreIndex(nodes, storage_context=StorageContext.from_defaults(vector_store=store), embed_model=embed)
    # Match the historical scan size without allocating 166k documents. Far-away rows can never enter the top 20.
    pad = np.full((1024, 1024), 2, dtype=np.float32)
    while raw.ntotal < 166449:
        raw.add(pad[:166449 - raw.ntotal])
    config = dict(CONFIG, EVIDENCE_ROUTING=False, ROUTER="banded", BAND_PAPER_HIGH=0.5, BAND_PAGE_HIGH=2,
                  FORRT_PAGES_DIR="data/indexes/forrt_pages", EMBEDDING_MODEL="BAAI/bge-m3",
                  FORRT_IN_PAPERS=True, FORRT_IN_PAPERS_MIN_SCORE=2, RERANK=False, MAX_CHUNKS=7, MIN_RELEVANCE=0)
    retriever = index.as_retriever(similarity_top_k=20)
    papers = DocumentRetriever(config, retriever)
    references = ReferenceLookup.from_index(index, embed)
    pages = ForrtPages(config, embed, None)
    pages.http.close()  # the score floor prevents selection and fetching

    def conversation(pair, barrier):
        q = make_qualle(True, [], [], "Example [0].")
        q.config, q._embed_model, q._retriever = config, embed, retriever
        q.document_retriever, q.references, q.forrt_pages = papers, references, pages
        q.chat_manager.get_history = lambda chat_id: list(q.chat_manager.messages)
        for turn, question in enumerate(pair):
            barrier.wait(timeout=60)
            start = time.perf_counter()
            final = list(q.get_response(question, "fixture", debug=True))[-1]
            elapsed = (time.perf_counter() - start) * 1000
            steps = {s["name"]: s for s in final["debug"]["steps"]}
            assert final["outcome"] == "answered" and steps["sources"]["retrieved"] == 20
            assert steps["sources"]["kept"] == 7 and "FAISS" in steps and "page search" in steps
            yield turn, elapsed, steps

    return conversation


if __name__ == "__main__":
    run = fixture()
    workload = PAIRS * 3
    for clients in (1, 3):
        rows = []
        print("clients", clients, "load", os.getloadavg())
        with ThreadPoolExecutor(clients) as pool:
            for offset in range(0, len(workload), clients):
                barrier = Barrier(clients)
                jobs = [pool.submit(list, run(pair, barrier)) for pair in workload[offset:offset + clients]]
                for job in jobs:
                    rows.extend(job.result())
        for turn in (0, 1):
            group = [(ms, steps) for t, ms, steps in rows if t == turn]
            times = np.array([ms for ms, _ in group])
            print("turn", turn + 1, "n", len(group), "median/max ms", round(np.median(times)), round(max(times)),
                  ">15s", sum(times > 15000), ">30s", sum(times > 30000))
            for name in ("router FAISS", "sources", "search", "FAISS", "reference match", "reference chunks", "page search", "answer"):
                values = [s[name]["ms"] for _, s in group if name in s]
                if values:
                    print(name, len(values), np.median(values), max(values))
        ordered = sorted(ms for _, ms, _ in rows)
        print("p95 (nearest rank) ms", round(ordered[math.ceil(.95 * len(ordered)) - 1]), "load", os.getloadavg())
        assert ordered[-1] <= 30000, "slow turn reproduced"
