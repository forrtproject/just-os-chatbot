"""Make the zip a teammate needs next to the Git repo to run JUST-OS (not in Git).

    python scripts/make_share_bundle.py                # index + embedding-comparison vectors, no .env
    python scripts/make_share_bundle.py --minimal      # index only (enough to run the bot)
    python scripts/make_share_bundle.py --include-env  # also your .env with its API keys (only for the team)

Output: share/just-os-team-bundle.zip (share/ is git- and docker-ignored).
The teammate unzips it in the root of their clone; the files land in the right places.
Standard library only.
"""

import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "share" / "just-os-team-bundle.zip"

# (path, needed for) — the index is what the app loads (VECTOR_STORE)
RUN = [
    ("data/indexes/open_science_papers", "the bot: the papers (VECTOR_STORE)"),
    ("data/indexes/forrt_content", "the bot: downloaded FORRT pages and glossary (FORRT_CONTENT_STORE)"),
    ("data/indexes/forrt_pages", "the bot: forrt.org page links (FORRT_PAGES_DIR)"),
    ("data/lists/resources/forrt_article_list.csv", "the bot: FORRT cluster of each resource (CLUSTERS_FILE, cluster boost)"),
    ("data/lists/resources/pub_years.csv", "the bot: publication years in the references (PUB_YEARS_FILE)"),
    ("data/lists/resources/forrt_sheet1_261028.csv", "the bot: FORRT lookup mode (FORRT_SHEET_FILE)"),
]
COMPARE = [
    ("data/indexes_other/bge-small-en-v1.5/vs_261111_bge-small-en-v1.5_before_clusters", "embedding comparison: E1 index + chunk texts"),
    ("data/indexes_other/bge-m3/vs_261111_bge-m3_before_clusters", "embedding comparison: E3 index"),
    ("data/cache/emb_cache", "embedding comparison: E2, E4, E5, E6 vectors"),
    ("data/lists/resources/forrt_sheet2_261028.csv", "coverage audit and cluster PDF matching"),
    ("data/lists/resources/forrt_db_250627.csv", "coverage audit: the sheet the index was built from"),
    ("data/lists/questions/questions_and_text.csv", "eval/make_retrieval_set.py"),
    ("data/lists/resources/cluster_pdf_metadata.csv", "cluster PDF matches so far (#17)"),
]

SETUP = """# JUST-OS team bundle

Contents (unzip in the root of your clone of forrtproject/just-os-chatbot, branch `dev`):
{contents}

## Where the files go

The paths inside the zip start at the repository root, so unzipping in the clone puts them in place:

```
just-os-chatbot/                     <- unzip here (the folder with compose.yaml)
  data/
    indexes/open_science_papers/, indexes/forrt_content/, indexes/forrt_pages/
    lists/resources/forrt_article_list.csv
    lists/resources/pub_years.csv, lists/resources/forrt_sheet1_261028.csv
```

Do not unzip into a subfolder (`just-os-chatbot/just-os-team-bundle/data/...` is not found).
Docker mounts `./data` into the container, so nothing has to be copied into Docker.
A different index folder: set `VECTOR_STORE=<path>` in `.env`.

## Run the bot

1. Install Docker Desktop (Windows: with WSL2) and Git.
2. `git clone -b dev https://github.com/forrtproject/just-os-chatbot.git && cd just-os-chatbot`
3. Unzip this file in that folder (see above).
4. {env_step}
5. `docker compose up -d --build` (the first build takes 10-20 minutes).
6. One time, download the embedding and re-ranker models (about 3.5 GB, kept in a Docker volume):
   `docker compose exec web python -c "from sentence_transformers import SentenceTransformer, CrossEncoder; SentenceTransformer('BAAI/bge-m3'); CrossEncoder('BAAI/bge-reranker-v2-m3')"`
   then `docker compose restart web`.
7. Open http://localhost:8000 (chat) or http://localhost:8000/arena (model comparison).
8. Check: `docker compose exec web pytest test/ -q` (all tests pass).

More: README.md and docs/ in the repository. Do not commit anything from this bundle,
and do not share the keys in .env outside the team.
"""


def add_tree(archive, rel):
    path = ROOT / rel
    if not path.exists():
        sys.exit(f"Missing {rel}: build or download it first (see docs/data.md).")
    # docstore.json.bak-* are fix_index_titles backups: the app never reads them
    files = [p for p in sorted(path.rglob("*")) if p.is_file() and ".bak" not in p.name] if path.is_dir() else [path]
    for file in files:
        archive.write(file, file.relative_to(ROOT).as_posix())
    return sum(f.stat().st_size for f in files)


def add_env(archive, path):
    """Add .env with mode 600, whatever mode the builder's system reports (Windows gives 666)."""
    info = zipfile.ZipInfo.from_file(path, ".env")
    info.external_attr = 0o100600 << 16
    info.compress_type = zipfile.ZIP_DEFLATED
    archive.writestr(info, path.read_bytes())


def options(argv, root=ROOT):
    """(bundle parts, include .env): the .env and its API keys only with --include-env."""
    parts = list(RUN) if "--minimal" in argv else RUN + COMPARE
    return parts, "--include-env" in argv and (root / ".env").exists()


if __name__ == "__main__":
    if "--no-env" in sys.argv:
        print("--no-env is the default now; add --include-env to bundle your .env")
    parts, with_env = options(sys.argv)
    OUT.parent.mkdir(exist_ok=True)

    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        lines = []
        if with_env:
            add_env(archive, ROOT / ".env")
            lines.append("- `.env`: settings and API keys (OpenRouter, OpenScholar) for the team")
        for rel, purpose in parts:
            size = add_tree(archive, rel)
            lines.append(f"- `{rel}{'/' if (ROOT / rel).is_dir() else ''}` ({size / 1e6:.0f} MB): {purpose}")
            print(f"added {rel} ({size / 1e6:.0f} MB)")
        env_step = (
            "`.env` is in the bundle. Change the keys to your own if the project lead asks you to."
            if with_env
            else "`cp .env.example .env` and add your own `OPENROUTER_API_KEY` (and `OPENSCHOLAR_API_KEY` if you have one)."
        )
        archive.writestr("TEAM_SETUP.md", SETUP.format(contents="\n".join(lines), env_step=env_step))

    print(f"{OUT.relative_to(ROOT)}: {OUT.stat().st_size / 1e6:.0f} MB" + (" (includes .env with keys)" if with_env else ""))
