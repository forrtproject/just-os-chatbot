"""scripts/float16_index.py (#82): a float16 copy of the FAISS index finds the same chunks."""

import faiss
import numpy as np

from scripts import float16_index as f16


def unit_index(n=300, d=32, seed=1):
    v = np.random.default_rng(seed).normal(size=(n, d)).astype(np.float32)
    v /= np.linalg.norm(v, axis=1, keepdims=True)
    flat = faiss.IndexFlatL2(d)
    flat.add(v)
    return flat, v


def test_float16_copy_keeps_the_vectors_and_the_nearest_neighbours():
    flat, v = unit_index()
    half = f16.to_float16(flat)
    assert isinstance(half, faiss.IndexScalarQuantizer) and half.ntotal == flat.ntotal and half.d == flat.d
    assert np.abs(half.reconstruct_n(0, half.ntotal) - v).max() < 1e-3
    error, same, _ = f16.compare(flat, half, sample=100)
    assert error < 1e-3 and same >= 0.95  # random vectors have near-ties at rank 10; the live index gave 100%


def test_main_writes_a_new_folder_without_backups_and_refuses_an_existing_one(tmp_path, monkeypatch):
    flat, _ = unit_index()
    src, dst = tmp_path / "src", tmp_path / "dst"
    src.mkdir()
    faiss.write_index(flat, str(src / f16.STORE))
    for name in ("docstore.json", "index_store.json", "docstore.json.bak-261127"):
        (src / name).write_text("{}")
    monkeypatch.setattr("sys.argv", ["float16_index", str(src), str(dst)])
    f16.main()
    assert sorted(p.name for p in dst.iterdir()) == ["default__vector_store.json", "docstore.json", "index_store.json"]
    assert faiss.read_index(str(dst / f16.STORE)).ntotal == flat.ntotal
    assert (src / f16.STORE).stat().st_size > (dst / f16.STORE).stat().st_size
    try:
        f16.main()
    except SystemExit as exc:
        assert "exists" in str(exc)
    else:
        raise AssertionError("an existing target folder must be refused")


def test_new_chunks_can_be_added_to_a_float16_index_and_found():
    """scripts/add_to_index.py inserts through FaissVectorStore: the live float16 index must take new vectors."""
    from llama_index.core.schema import TextNode
    from llama_index.core.vector_stores import VectorStoreQuery
    from llama_index.vector_stores.faiss import FaissVectorStore

    flat, v = unit_index(n=10)
    store = FaissVectorStore(faiss_index=f16.to_float16(flat))
    store.add([TextNode(text="new chunk", embedding=v[3].tolist())])
    found = store.query(VectorStoreQuery(query_embedding=v[3].tolist(), similarity_top_k=2))
    assert store._faiss_index.ntotal == 11 and set(found.ids) == {"3", "10"}
