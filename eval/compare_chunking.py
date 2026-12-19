"""Does another chunk size find the right papers more often? Retrieval only, no answer model (#36).

    python eval/compare_chunking.py data/indexes_other/bge-m3/vs_latest_bge-m3_glossary data/indexes_other/bge-m3/vs_chunk512_<date> [--k 7]

Per index, as the bot picks its sources (SEARCH_MODE=vector, RERANK=false): the nearest chunks, reference-list
chunks left out (SKIP_REFERENCE_CHUNKS), at most MAX_CHUNKS_PER_DOC per paper, the first k. Two question sets:
- main: the eval questions with expected_dois; a hit is a chunk of an expected paper
- retrieval: eval/retrieval_questions.jsonl (474); a hit is a chunk of the paper the question was written from
  (by title)
hit@k and MRR (1 / rank of the first hit, 0 without one), and the characters the k chunks give the answer model.
Caveat: the expected DOIs were partly picked from bge-m3 search results on the 350-token index, and 150 retrieval
questions were written from one 350-token chunk each, which can favour the current chunking.
Output: a Markdown table, and eval/results/chunking_<YYMMDD-HHMM>.csv (one row per index, set, k and question).
"""

import argparse
import csv
import json
import sys
from datetime import datetime
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from config.settings import DEFAULT_CONFIG  # noqa: E402
from just_os import questions as bank  # noqa: E402
from just_os.references import is_reference_chunk, normalize_doi, plain_metadata  # noqa: E402

POOL = 200  # nearest chunks looked at before the filters


def title_key(text):
    return " ".join("".join(c if c.isalnum() else " " for c in str(text or "").lower()).split())


def question_sets():
    """{set: [(id, question, {keys of the right papers})]}: DOIs for main, title keys for retrieval."""
    main = [(q["id"], q["question"], {normalize_doi(d) for d in q["expected_dois"]})
            for q in bank.read("main") if q.get("expected_dois")]
    retrieval = [(q["id"], q["question"], {title_key(q["title"])})
                 for q in map(json.loads, open("eval/retrieval_questions.jsonl", encoding="utf-8"))]
    return {"main": main, "retrieval": retrieval}


def load_chunks(index_dirs):
    """One FAISS index and its chunks; "a+b" searches the folders together, as the app does with two vector spaces."""
    import faiss
    parts = [_load(d) for d in str(index_dirs).split("+")]
    if len(parts) == 1:
        return parts[0]
    merged = faiss.IndexFlatL2(parts[0][0].d)
    for index, _ in parts:
        for start in range(0, index.ntotal, 20000):
            merged.add(index.reconstruct_n(start, min(20000, index.ntotal - start)))
    return merged, [chunk for _, chunks in parts for chunk in chunks]


def _load(index_dir):
    """FAISS index and per FAISS row (doi, title key, document id, text)."""
    import faiss
    store = json.load(open(Path(index_dir) / "index_store.json", encoding="utf-8"))["index_store/data"]
    rows = json.loads(next(iter(store.values()))["__data__"])["nodes_dict"]
    docs = json.load(open(Path(index_dir) / "docstore.json", encoding="utf-8"))["docstore/data"]
    chunks = []
    for i in range(len(rows)):
        node = docs[rows[str(i)]]["__data__"]
        meta = plain_metadata(node["metadata"])
        chunks.append((normalize_doi(meta.get("doi")), title_key(meta.get("title")),
                       node["relationships"].get("1", {}).get("node_id", node["id_"]), node["text"]))
    return faiss.read_index(str(Path(index_dir) / "default__vector_store.json")), chunks


def pick(order, chunks, k, per_doc):
    """The first k chunks the bot would use: no reference lists, at most per_doc per paper."""
    out, per = [], {}
    for i in order:
        if i < 0 or is_reference_chunk(chunks[i][3]):
            continue
        doc = chunks[i][2]
        if per.get(doc, 0) < per_doc:
            per[doc] = per.get(doc, 0) + 1
            out.append(i)
            if len(out) == k:
                break
    return out


def score(picked, chunks, targets, by):
    """(hit, reciprocal rank, characters) of one question's picked chunks; by 0: DOI, 1: title key."""
    ranks = [r for r, i in enumerate(picked, 1) if chunks[i][by] in targets]
    return int(bool(ranks)), 1 / ranks[0] if ranks else 0.0, sum(len(chunks[i][3]) for i in picked)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("indexes", nargs="+")
    parser.add_argument("--k", default="7", help="comma-separated, e.g. 5,7")
    args = parser.parse_args()
    ks = [int(k) for k in args.k.split(",")]
    per_doc = DEFAULT_CONFIG["MAX_CHUNKS_PER_DOC"]

    from llama_index.embeddings.huggingface import HuggingFaceEmbedding
    embed = HuggingFaceEmbedding(model_name=DEFAULT_CONFIG["EMBEDDING_MODEL"])
    sets = question_sets()
    vectors = {name: np.asarray([embed.get_query_embedding(q) for _, q, _ in qs], dtype=np.float32)
               for name, qs in sets.items()}

    out = Path("eval/results") / f"chunking_{datetime.now():%y%m%d-%H%M}.csv"
    rows, table = [], []
    for index_dir in args.indexes:
        faiss_index, chunks = load_chunks(index_dir)
        for name, qs in sets.items():
            v = vectors[name] / np.linalg.norm(vectors[name], axis=1, keepdims=True)
            _, found = faiss_index.search(v, POOL)
            for k in ks:
                scores = [score(pick(order, chunks, k, per_doc), chunks, targets, 0 if name == "main" else 1)
                          for order, (_, _, targets) in zip(found, qs)]
                rows += [{"index": "+".join(Path(d).name for d in index_dir.split("+")), "set": name, "k": k, "id": qid, "hit": h, "rr": round(rr, 3),
                          "chars": c} for (qid, _, _), (h, rr, c) in zip(qs, scores)]
                hit, rr, chars = (float(np.mean([s[j] for s in scores])) for j in range(3))
                table.append(f"| {'+'.join(Path(d).name for d in index_dir.split('+'))} | {len(chunks):,} | {name} | {len(qs)} | {k} | {hit:.3f} | "
                             f"{rr:.3f} | {chars:,.0f} |")
        del faiss_index, chunks
    with open(out, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    print("| Index | Chunks | Questions | n | k | hit@k | MRR | Characters to the model |")
    print("|---|---|---|---|---|---|---|---|")
    print("\n".join(table))
    print(f"\n-> {out}")


if __name__ == "__main__":
    main()
