"""Copy a llama-index FAISS index with its vectors stored as float16 instead of float32 (#82).

    python -m scripts.float16_index data/indexes_other/bge-m3/vs_latest_bge-m3_glossary data/indexes_other/bge-m3/vs_latest_bge-m3_glossary_fp16

The IndexFlatL2 (4 bytes per number) becomes an IndexScalarQuantizer QT_fp16 (2 bytes, no training), so the
vectors take half the disk and memory; search and reconstruct work as before (L2 over unit vectors). docstore,
index_store, graph_store and manifest are copied unchanged; docstore.json.bak-* backups are not. The source folder
is never changed. It then checks the copy on SAMPLE of its own vectors as queries: largest error of a number,
share of identical top-10 lists, and search time per query of both.
"""

import argparse
import shutil
import sys
import time
from pathlib import Path

import faiss
import numpy as np

STORE = "default__vector_store.json"
BLOCK = 20000
SAMPLE = 500


def to_float16(flat):
    """An IndexScalarQuantizer QT_fp16 holding the same vectors as `flat` (any FAISS index with reconstruct)."""
    half = faiss.IndexScalarQuantizer(flat.d, faiss.ScalarQuantizer.QT_fp16, faiss.METRIC_L2)
    for start in range(0, flat.ntotal, BLOCK):
        half.add(flat.reconstruct_n(start, min(BLOCK, flat.ntotal - start)))
    return half


def compare(flat, half, sample=SAMPLE, k=10, seed=0):
    """largest absolute error of a number, share of identical top-k lists and seconds per query (flat, half)."""
    rows = np.random.default_rng(seed).choice(flat.ntotal, size=min(sample, flat.ntotal), replace=False)
    queries = np.stack([flat.reconstruct(int(r)) for r in rows])
    error = float(np.abs(np.stack([half.reconstruct(int(r)) for r in rows]) - queries).max())
    times, found = [], []
    for index in (flat, half):
        start = time.perf_counter()
        _, ids = index.search(queries, k)
        times.append((time.perf_counter() - start) / len(queries))
        found.append(ids)
    same = float(np.mean([list(a) == list(b) for a, b in zip(*found)]))
    return error, same, times


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("source")
    parser.add_argument("target")
    args = parser.parse_args()
    src, dst = Path(args.source), Path(args.target)
    if dst.exists():
        sys.exit(f"{dst} exists: choose a new folder")
    flat = faiss.read_index(str(src / STORE))
    half = to_float16(flat)
    dst.mkdir(parents=True)
    faiss.write_index(half, str(dst / STORE))
    for f in src.iterdir():
        if f.is_file() and f.name != STORE and ".bak" not in f.name:
            shutil.copy2(f, dst / f.name)
    error, same, (t_flat, t_half) = compare(flat, half)
    size = lambda p: (p / STORE).stat().st_size / 1e6  # noqa: E731
    print(f"{flat.ntotal} vectors of {flat.d}: {size(src):.0f} MB -> {size(dst):.0f} MB ({dst})")
    print(f"largest error of a number {error:.2e}; identical top-10 for {same:.1%} of {SAMPLE} queries; "
          f"search {t_flat * 1000:.1f} ms (float32) / {t_half * 1000:.1f} ms (float16) per query")


if __name__ == "__main__":
    main()
