"""Apply config/index_corrections.json to a copy of an index, without re-embedding.

    python -m scripts.fix_index_titles [--check] [INDEX_DIR ...]     # default: VECTOR_STORE

--check reports pending repairs (exit 1) and other possible citations to review. Only the
reviewed rules change metadata. The write mode keeps a daily backup before the first change.
"""

import argparse
import json
import re
import shutil
from collections import Counter
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

from config import settings
from just_os.references import FORRT_TEXTS, unwrap_metadata, verified_fields

# A review queue only. A date in a title is never a source of bibliographic metadata.
CITATION_TITLE = re.compile(r"^.{2,300}\b[A-Z]\. .*?\((?:19|20)\d{2}[a-z]?(?:, [^)]*)?\)\.\s+\S")


def fix(nodes: dict, titles: dict) -> int:
    """Fix matching chunks in memory and report each changed title once."""
    changes = Counter()
    review = set()
    for node in nodes.values():
        data = node["__data__"]
        meta = data["metadata"]
        fields = unwrap_metadata(meta)
        title = str(fields.get("title") or "")
        patch = verified_fields(fields)
        if not patch and fields.get("material_type") not in (*FORRT_TEXTS, "FORRT document"):
            # Older cluster PDF rules match the beginning of a bad title.
            right = next((v for k, v in titles.items() if title.startswith(k)), None)
            if right and right["title"] != title:
                patch = dict(right)
                if right.get("doi"):
                    patch["link_to_resource"] = f"https://doi.org/{right['doi']}"
            elif CITATION_TITLE.search(title):
                review.add(title)
        if any(meta.get(k) != v for k, v in patch.items()):
            # Preserve which metadata fields contributed to the stored vector and prompt.
            added = patch.keys() - meta.keys() - {"title"}
            for key in ("excluded_embed_metadata_keys", "excluded_llm_metadata_keys"):
                if key in data:
                    data[key].extend(sorted(added.difference(data[key])))
            meta.update(patch)
            changes[title, patch.get("title", title), patch.get("link_to_resource", "")] += 1
    for (old, new, link), count in changes.items():
        print(f"{count} × {old} -> {new} {link}".rstrip())
    for title in sorted(review):
        print(f"Review (unchanged): {title}")
    return sum(changes.values())


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("dirs", nargs="*", type=Path)
    args = parser.parse_args(argv)
    titles = json.loads(Path(settings.INDEX_CORRECTIONS_FILE).read_text(encoding="utf-8"))["titles"]
    pending = 0
    for directory in args.dirs or [Path(settings.VECTOR_STORE)]:
        path = directory / "docstore.json"
        with path.open(encoding="utf-8") as f:
            data = json.load(f)
        changed = fix(data["docstore/data"], titles)
        print(f"{directory}: {changed} chunks need corrections")
        if args.check:
            pending += changed
        elif changed:
            backup = path.with_name(f"docstore.json.bak-{date.today():%y%m%d}")
            if not backup.exists():
                shutil.copyfile(path, backup)
            with TemporaryDirectory(dir=directory) as tmp:
                updated = Path(tmp) / path.name
                with updated.open("w", encoding="utf-8") as f:
                    json.dump(data, f)
                shutil.copymode(path, updated)
                updated.replace(path)
            print(f"Updated {path} (backup {backup.name})")
        del data
    return int(pending > 0)


if __name__ == "__main__":
    raise SystemExit(main())
