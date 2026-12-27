"""Fingerprint the data used by the stock production settings, before evaluation and again before deployment."""

import argparse
import hashlib
import json
from pathlib import Path

INDEX_FILES = ("manifest.json", "docstore.json", "index_store.json", "graph_store.json", "default__vector_store.json")
REQUIRED = {
    "indexes/open_science_papers": INDEX_FILES,
    "indexes/forrt_content": (*INDEX_FILES, "pages.json", "atlas.json", "atlas.npy"),
    "indexes/forrt_pages": ("manifest.json", "index.json", "vectors.npy"),
    "lists/resources": ("pub_years.csv", "forrt_sheet1_261028.csv", "forrt_article_list.csv"),
}


def fingerprint(root: Path) -> dict:
    files = {}
    for folder, required in REQUIRED.items():
        directory = root / folder
        for name in required:
            path = directory / name
            if not path.is_file() or not path.stat().st_size:
                raise ValueError(f"Missing or empty file: {path}")
        if "manifest.json" in required:
            manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
            if (not isinstance(manifest, dict) or manifest.get("embedding_model") != "BAAI/bge-m3"
                    or manifest.get("dimension") != 1024 or not manifest.get("vector_count")):
                raise ValueError(f"Expected a nonempty bge-m3 index in {directory}")
        # Include optional stores and manifests too, but only the three serving CSVs.
        paths = directory.iterdir() if folder.startswith("indexes/") else (directory / name for name in required)
        for path in paths:
            if path.is_file():
                with path.open("rb") as data:
                    files[path.relative_to(root).as_posix()] = hashlib.file_digest(data, "sha256").hexdigest()
    return files


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--check", type=Path, help="compare with the fingerprint saved before evaluation")
    args = parser.parse_args()
    try:
        actual = fingerprint(args.data)
        if args.check is None:
            print(json.dumps(actual, sort_keys=True, indent=2))
            return
        expected = json.loads(args.check.read_text(encoding="utf-8"))
        if not isinstance(expected, dict):
            raise ValueError("Invalid release fingerprint")
        changed = sorted(k for k in expected.keys() | actual.keys() if k not in actual or expected.get(k) != actual[k])
        if changed:
            raise ValueError("Release data differs: " + ", ".join(changed))
        print(f"All {len(actual)} files match.")
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
