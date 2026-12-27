"""A copy of an index with another chunk size (#36): the same documents, metadata and embedding model.

    python -m scripts.rechunk data/indexes_other/bge-m3/vs_latest_bge-m3_glossary 512 [--overlap 50] [--openrouter] [--limit 20]

Each document's text is put back together from its chunks (start_char_idx points into it), then split again
with SentenceSplitter(chunk_size=..., chunk_overlap=...; llama-index's default overlap is 200 tokens) and embedded,
as scripts/embed.py builds an index. --openrouter embeds through OpenRouter (baai/bge-m3, the same vectors;
needs OPENROUTER_API_KEY) instead of the local model, and prints the time and the key's spend.
Output: data/indexes_other/<model>/vs_chunk<size>[_o<overlap>]_<YYMMDD>, with a manifest. Compare with eval/compare_chunking.py.
"""

import argparse
import json
import os
import time
import urllib.request
from collections import defaultdict
from datetime import datetime
from pathlib import Path


def document_texts(nodes):
    """{doc id: (text, first chunk, mismatches)}: each document's text from its chunks; mismatches counts chunks whose
    text differs from the overlap already placed (0 when the offsets are consistent)."""
    by_doc = defaultdict(list)
    for n in nodes:
        by_doc[n.ref_doc_id or n.node_id].append(n)
    out = {}
    for doc_id, chunks in by_doc.items():
        chunks.sort(key=lambda n: n.start_char_idx or 0)
        text, bad = [], 0
        for n in chunks:
            start = n.start_char_idx or 0
            if start > len(text):  # a gap the splitter left (whitespace between chunks)
                text.extend(" " * (start - len(text)))
            overlap = "".join(text[start:start + len(n.text)])
            bad += overlap != n.text[:len(overlap)]
            text[start:start + len(n.text)] = n.text
        out[doc_id] = ("".join(text), chunks[0], bad)
    return out


def key_usage(key):
    """USD spent so far on this OpenRouter key (GET /api/v1/key)."""
    request = urllib.request.Request("https://openrouter.ai/api/v1/key", headers={"Authorization": f"Bearer {key}"})
    return json.load(urllib.request.urlopen(request, timeout=30))["data"]["usage"]


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("index")
    parser.add_argument("chunk_size", type=int)
    parser.add_argument("--overlap", type=int, help="tokens shared by neighbouring chunks (default 200)")
    parser.add_argument("--openrouter", action="store_true", help="embed through OpenRouter, not locally")
    parser.add_argument("--limit", type=int, help="only the first N documents (a trial)")
    parser.add_argument("--out")
    args = parser.parse_args(argv)
    if not args.out:
        overlap = "" if args.overlap is None else f"_o{args.overlap}"
        provider = "_openrouter" if args.openrouter else ""
        name = f"vs_chunk{args.chunk_size}{overlap}{provider}_{datetime.now():%y%m%d}"
        target = Path(args.index).parent / name
        if target.exists():
            parser.error(f"{target} already exists. Choose a fresh directory with --out.")
        args.out = str(target)
    return args


def main():
    args = parse_args()

    import faiss
    from llama_index.core import Document, StorageContext, VectorStoreIndex
    from llama_index.core.node_parser import SentenceSplitter
    from llama_index.core.storage.docstore import SimpleDocumentStore
    from llama_index.embeddings.huggingface import HuggingFaceEmbedding
    from llama_index.vector_stores.faiss import FaissVectorStore

    from config import settings
    from just_os.manifest import write_manifest

    nodes = list(SimpleDocumentStore.from_persist_dir(args.index).docs.values())
    texts = document_texts(nodes)
    bad = sum(b for _, _, b in texts.values())
    print(f"{len(nodes)} chunks, {len(texts)} documents; {bad} chunks did not match their overlap", flush=True)
    documents = [Document(id_=doc_id, text=text, metadata=first.metadata, text_template=first.text_template,
                          metadata_template=first.metadata_template, metadata_separator=first.metadata_separator,
                          excluded_llm_metadata_keys=first.excluded_llm_metadata_keys,
                          excluded_embed_metadata_keys=first.excluded_embed_metadata_keys)
                 for doc_id, (text, first, _) in list(texts.items())[: args.limit]]
    del nodes, texts

    if args.openrouter:
        from dotenv import load_dotenv
        from llama_index.embeddings.openai import OpenAIEmbedding
        load_dotenv(".env")
        key = os.environ["OPENROUTER_API_KEY"]
        embed_model = OpenAIEmbedding(model_name=settings.EMBEDDING_MODEL.lower(), api_key=key, embed_batch_size=128,
                                      api_base="https://openrouter.ai/api/v1", max_retries=10)
        spent = key_usage(key)
    else:
        embed_model = HuggingFaceEmbedding(model_name=settings.EMBEDDING_MODEL, embed_batch_size=32)
    started = time.time()
    probe = embed_model.get_text_embedding("Why is the sky blue?")
    vector_store = FaissVectorStore(faiss_index=faiss.IndexFlatL2(len(probe)))
    index = VectorStoreIndex.from_documents(
        documents, storage_context=StorageContext.from_defaults(vector_store=vector_store), embed_model=embed_model,
        transformations=[SentenceSplitter(chunk_size=args.chunk_size,
                                          **({} if args.overlap is None else {"chunk_overlap": args.overlap}))], show_progress=True)
    out = args.out
    index.storage_context.persist(out)
    write_manifest(out, settings.EMBEDDING_MODEL, len(probe), args.chunk_size, len(documents),
                   vector_store._faiss_index.ntotal)
    print(f"{vector_store._faiss_index.ntotal} chunks of {args.chunk_size} tokens -> {out}; "
          f"split and embedded in {(time.time() - started) / 60:.1f} min"
          + (f", {key_usage(key) - spent:.4f} USD on OpenRouter" if args.openrouter else ""))


if __name__ == "__main__":
    main()
