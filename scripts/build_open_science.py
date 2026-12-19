"""The open science index without the FORRT glossary (which lives in the FORRT content index), as float16.

    python -m scripts.build_open_science data/indexes_other/bge-m3/vs_curated_261201 data/indexes/open_science_papers

Copies every other chunk with its stored vector: nothing is embedded again. The source stays as it is.
"""

import argparse
import json
import shutil
import sys
from pathlib import Path

import faiss
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from just_os.manifest import write_manifest  # noqa: E402
from just_os.references import GLOSSARY_TYPE, plain_metadata  # noqa: E402

VECTORS = "default__vector_store.json"


def read(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def without_glossary(docstore: dict, index_store: dict) -> tuple:
    """(docstore, index_store, kept FAISS rows) without the glossary chunks; the rows are renumbered in order."""
    nodes = docstore["docstore/data"]
    gone = {node_id for node_id, node in nodes.items()
            if plain_metadata(node["__data__"]["metadata"]).get("material_type") == GLOSSARY_TYPE}
    entry = next(iter(index_store["index_store/data"].values()))
    data = json.loads(entry["__data__"])
    rows = data["nodes_dict"]
    kept = [row for row in range(len(rows)) if rows[str(row)] not in gone]
    data["nodes_dict"] = {str(new): rows[str(old)] for new, old in enumerate(kept)}
    entry["__data__"] = json.dumps(data)

    documents = docstore.get("docstore/ref_doc_info", {})
    for doc_id in list(documents):
        documents[doc_id]["node_ids"] = [n for n in documents[doc_id]["node_ids"] if n not in gone]
        if not documents[doc_id]["node_ids"]:
            del documents[doc_id]
            gone.add(doc_id)
    for part in ("docstore/data", "docstore/metadata"):
        docstore[part] = {key: value for key, value in docstore.get(part, {}).items() if key not in gone}
    return docstore, index_store, kept


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("source", type=Path)
    parser.add_argument("target", type=Path)
    args = parser.parse_args()
    if (args.target / VECTORS).exists():
        sys.exit(f"{args.target} already holds an index: choose a new folder")

    docstore, index_store, kept = without_glossary(read(args.source / "docstore.json"),
                                                   read(args.source / "index_store.json"))
    source = faiss.read_index(str(args.source / VECTORS))
    half = faiss.IndexScalarQuantizer(source.d, faiss.ScalarQuantizer.QT_fp16, faiss.METRIC_L2)
    for start in range(0, len(kept), 20000):
        rows = np.asarray(kept[start:start + 20000], dtype=np.int64)
        half.add(source.reconstruct_batch(rows))

    args.target.mkdir(parents=True, exist_ok=True)
    faiss.write_index(half, str(args.target / VECTORS))
    for name, content in (("docstore.json", docstore), ("index_store.json", index_store)):
        with open(args.target / name, "w", encoding="utf-8") as f:
            json.dump(content, f)
    if (args.source / "graph_store.json").exists():
        shutil.copy2(args.source / "graph_store.json", args.target / "graph_store.json")
    documents = len({node["__data__"].get("relationships", {}).get("1", {}).get("node_id", node_id)
                     for node_id, node in docstore["docstore/data"].items()})
    write_manifest(str(args.target), "BAAI/bge-m3", source.d, 350, documents, len(kept))
    print(f"{source.ntotal - len(kept)} glossary chunks left out: {documents} documents, {len(kept)} chunks "
          f"-> {args.target}")


if __name__ == "__main__":
    main()
