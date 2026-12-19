# What is in data/

Only this file and a few small lists are in Git. Everything else stays on your machine.

| Folder | What you find there |
|---|---|
| `indexes/<embedding model>/` | The vector indexes, one folder each (table below) |
| `pdfs/` | Every PDF: `justos_content/` (by JUST-OS ID), `forrt_clusters/` (Cluster 1 to 11), `main_articles/`, `curation/<run>/` (downloaded by `./run curate`, Lukas's files), `by-doi/` and `by-justos-id/` (ingestion input) |
| `markdown/` | Text made from the PDFs and web pages: `justos/`, `forrt_clusters/`, `glossary/`, `abstract_cards/`, `web/`, `curation/<run>/` |
| `lists/resources/` | Lists of resources and links: FORRT sheet copies, the article list, "need a PDF" lists, metadata CSVs, `forrt_clusters/` spreadsheets, `lukas/` |
| `lists/questions/` | Question CSVs and spreadsheets |
| `curation/<run>/` | Record of each `./run curate` run: `report.csv`, `metadata.csv`, logs |
| `cache/` | Saved results that make a rebuild faster (GROBID XML, OpenAlex, Unpaywall, `emb_cache/`) |
| `chats/`, `arena/`, `reviews/`, `scores/`, `answers/` | What people and the app wrote |
| `zips/` | Original downloads. Not mounted into the containers |
| `private/` | NWO project administration, including logins. Not mounted into the containers. Never share |

## Indexes

| Folder | What it holds | Role |
|---|---|---|
| `bge-m3/vs_latest_bge-m3_glossary_fp16` | Papers, FORRT glossary, abstract cards, web pages (float16) | **Live** (`VECTOR_STORE`) |
| `bge-m3/vs_latest_bge-m3_glossary` | The same in float32 | Rollback |
| `bge-m3/vs_latest_bge-m3` | Papers only, no glossary | Comparison, input of the glossary build |
| `bge-m3/vs_261111_bge-m3_before_clusters` | 513 JUST-OS documents | Comparison with fewer PDFs |
| `bge-m3/vs_curated_261201` | Live index plus Lukas's 209 documents | Waiting for its eval |
| `bge-small-en-v1.5/vs_latest_bge-small-en-v1.5` | Papers, English-only model | English-only option |
| `bge-small-en-v1.5/vs_261111_bge-small-en-v1.5_before_clusters` | 513 JUST-OS documents | Eval scripts read it |
| `voyage-4-large/vs_latest_voyage-4-large` | Papers and glossary, Voyage model | Model comparison |

The FORRT web page index is small and in Git: `vector_data/forrt_pages/`.

The `web` container mounts every folder here except `private/` and `zips/`; `web-prod` only `indexes/` and `lists/`.
