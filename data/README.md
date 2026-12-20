# What is in data/

Only this file and a few small lists are in Git. Everything else stays on your machine.

| Folder | What you find there |
|---|---|
| `indexes/` | The three vector spaces the bot uses (table below) |
| `indexes_other/<embedding model>/` | Rollback and comparison indexes |
| `pdfs/` | Every PDF: `justos_content/` (by JUST-OS ID), `forrt_clusters/` (Cluster 1 to 11), `main_articles/`, `curation/<run>/` (downloaded by `./run curate`, Lukas's files), `by-doi/` and `by-justos-id/` (ingestion input) |
| `markdown/` | Text made from the PDFs and web pages: `justos/`, `forrt_clusters/`, `glossary/`, `abstract_cards/`, `web/`, `curation/<run>/` |
| `lists/resources/` | Lists of resources and links: FORRT sheet copies, the article list, "need a PDF" lists, metadata CSVs, `forrt_clusters/` spreadsheets, `lukas/` |
| `lists/questions/` | Question CSVs and spreadsheets |
| `curation/<run>/` | Record of each `./run curate` run: `report.csv`, `metadata.csv`, logs |
| `cache/` | Saved results that make a rebuild faster (GROBID XML, OpenAlex, Unpaywall, `emb_cache/`) |
| `chats/`, `arena/`, `reviews/`, `scores/`, `answers/` | What people and the app wrote |
| `zips/` | Original downloads. Not mounted into the containers |
| `private/` | NWO project administration, including logins. Not mounted into the containers. Never share |

## The three vector spaces (indexes/)

| Folder | What it holds | Updated with |
|---|---|---|
| `open_science_papers/` | Papers, books, abstract cards and external web pages, including files downloaded by hand (float16) | `./run curate`, `scripts/build_open_science.py` |
| `forrt_content/` | Downloaded FORRT pages (replication handbook, open research course, stable pages), the glossary, own Markdown files | `./run forrt-content` |
| `forrt_pages/` | One description and link per forrt.org page, no page text (in Git) | `python -m scripts.build_forrt_pages` |

Papers and FORRT content are searched together and ranked by one score. If `forrt_content/` is missing, the other two still work.

To add your own text to the FORRT content, put Markdown files in `markdown/forrt_content/own/` and run `./run forrt-content`. The pages it downloads are listed in `config/forrt_content_pages.txt`.

## Other indexes (indexes_other/)

| Folder | What it holds | Role |
|---|---|---|
| `bge-m3/vs_latest_bge-m3_glossary_fp16` | The single index used until 19 Dec 2026 | **Fallback**: set `VECTOR_STORE` to it and `FORRT_CONTENT_STORE` empty |
| `bge-m3/vs_latest_bge-m3_glossary` | The same in float32 | Rollback |
| `bge-m3/open_science_papers_261219` | `open_science_papers` before the 59 papers of 20 Dec 2026 | Rollback |
| `bge-m3/vs_curated_261201` | That index plus Lukas's 209 documents | Source of the 19 Dec `open_science_papers` |
| `bge-m3/vs_latest_bge-m3` | Papers only, 12 Nov | Comparison, input of the glossary build |
| `bge-m3/vs_261111_bge-m3_before_clusters` | 513 JUST-OS documents | Comparison with fewer PDFs |
| `bge-small-en-v1.5/…` | English-only model (two folders) | English-only option, eval scripts |
| `voyage-4-large/vs_latest_voyage-4-large` | Voyage model | Model comparison |

The `web` container mounts every folder of `data/` except `private/` and `zips/`; `web-prod` only `indexes/` and `lists/`.
