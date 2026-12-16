# Data, indexes and ingestion

`data/` is git-ignored except the seed CSVs in `data/raw/` and `data/interim/questions_and_text.csv`.
**Some files in `data/NWO JUST-OS/` are private** (grants, MOU, e-mails, logins, meeting notes): never put them in Git, in the index, or in a shared bundle.

## 1. What the index contains

### Live FORRT sheets

`scripts/add_new_resources.py` and `eval/coverage.py` read two published Google Sheets (`URL_FORRT` in `ingest/helpers.py`). Counts on 9 Nov 2026:

| Sheet (document name) | Rows | Unique | With DOI | Match a JUST-OS ID | PDF in `Content/` | Markdown | In the index |
|---|---|---|---|---|---|---|---|
| **FORRT Database 2.0** (`gid=1924034107`): the main resource list | 1,507 | 1,482 | 843 | 1,243 | 669 | 553 | 530 |
| **clusters_panos** (`gid=0`): reference list of the FORRT clusters | 285 | 270 | 252 | 27 | 25 | 15 | 32 |

Counts are rows (a few rows point to the same paper, so a count can be higher than the number of files). The index was **not** built from these live sheets directly: it was built from the June 2025 JUST-OS copy of FORRT Database 2.0 (`data/raw/forrt_db_250627.csv`, with the "JUST-OS internal identifier") plus 44 papers that `add_new_resources.py` added by DOI. The PDFs for `clusters_panos` are in `data/FORRT Clusters pdfs/`; 133 of them were added to the index on 11 Nov 2026 (issue #17, see "FORRT Clusters pdfs" below).


The default index `data/processed/vs_latest_bge-m3/` has **1,354 documents → 146,899 chunks** (chunk size 350 tokens, 12 Nov 2026): 706 JUST-OS documents (79,860 chunks; 163 of them are not open access and show only title + link) plus 648 FORRT cluster papers (67,039 chunks). The index `vs_latest_bge-small-en-v1.5` has the same chunks. Earlier states are kept: `vs_261111_*_before_clusters` (the 513 open-access JUST-OS documents; bge-small first built 26 Aug 2025, bge-m3 made from it by `scripts/reembed.py`) and `vs_261111_*_646_documents` (11 Nov, with the first 133 cluster papers). All counts and reasons: [data-inventory.md](data-inventory.md).

The list of the 513 documents of the first build is in [indexed_documents.csv](indexed_documents.csv) (`just_os_id, title, doi, pdf_path, chunks, licence`). It was made by matching the index metadata (title, then DOI) to `data/raw/forrt_db_250627.csv`:

| Group | Documents | Source PDF |
|---|---|---|
| Matched to a JUST-OS ID, PDF found | 432 | `data/NWO JUST-OS/Content/<id>.pdf` (IDs 950–1299 in sub-folders `950 tot 999/` …; IDs below 1000 there have no leading zero, `950.pdf`) |
| Matched to a JUST-OS ID, PDF not in `Content/` | 37 | Downloaded by `bootstrap_local_database.py`/`add_new_resources.py`; only the Markdown is left |
| No JUST-OS ID (added from the live FORRT sheets by DOI) | 44 | Unpaywall download (`add_new_resources.py`); PDF not kept |

### Why only part of `Content/` is in the index

`Content/` has 657 PDFs. State until 11 Nov, traced one by one (sheet snapshot → DOI → open-access list `just-os_db_latest.csv` → Markdown → index):

| Stage | PDFs | Has Markdown already | Reason |
|---|---|---|---|
| In the index | 434 | 351 | — |
| **Not open access** (Unpaywall `is_oa` false or not found) | 190 | 165 | Deliberate: `bootstrap_local_database.py` keeps only OA papers, and `embed.py` embeds only Markdown whose `doi_hash` is in the OA list (licence / copyright of shown passages) |
| No DOI in the sheet | 22 | 19 | No DOI → no `doi_hash` → never in the OA list (mostly "Reading" and "Primary Source") |
| Open access + Markdown, but not in the index | 11 | 11 | Probably duplicate `doi_hash` / title mismatch (IDs 161, 423, 455, 568, 579, 609, 614, 675, 927, 1041, 1048); see issue #24 |

**Since 12 Nov 2026 these papers are in the index too** (decision of the project lead): `scripts/justos_markdown_metadata.py` writes the metadata of every JUST-OS Markdown file and `scripts/add_to_index.py` adds the 193 that were missing (163 not open access, 19 without a DOI, 11 open access but never embedded). A paper whose DOI is not in the open-access list gets `conditions_of_use` = "Not open access (Unpaywall)", so the bot answers from it but shows only title + link. The 28 `Content/` PDFs without Markdown are still out, and so are two Markdown files that hold a whole book under a chapter title.

How a PDF got in: open access (Unpaywall `is_oa`) **and** a DOI → `data/pdfs/by-doi/<md5(doi)>.pdf` → marker → Markdown → `scripts/embed.py`. The Markdown of the original build is in `data/NWO JUST-OS/BOT/markdown/markdown/` (546 files, `NNNN.md`).

Licence (field `conditions_of_use`, free text from the form; "Not open access (Unpaywall)" and "FORRT cluster PDF (open access)" are set by the scripts): of the first 513 documents CC BY (all spellings) ≈ 280, "I don't see any of these" 184, CC BY-NC-ND 14, public domain 8, other. The tooltip shows a passage only when `conditions_of_use` is CC BY (incl. SA), CC0 or public domain; NC/ND, a negation, "closed", reserved rights or copyright in `conditions_of_use` or `licence` deny it, as does closed access (`metadata_passage_allowed`, issue #6). A FORRT cluster PDF shows none for now: its OpenAlex `licence` may belong to another copy. Other sources show title + link.

**Known metadata defect:** 10 documents have every metadata value stored as a one-item dict (`{"<doi_hash>": "title"}`) because `just-os_db_latest.csv` has duplicate `doi_hash` rows and `embed.py` calls `metadata.loc[hash].to_dict()`. Their references showed wrong titles and years. `scripts/embed.py` now keeps one row per `doi_hash` (#24); the current index keeps the defect until it is built again. The references shown to users, `eval/run.py` (`retrieved_dois` and `hit`) and `eval/make_retrieval_set.py` (titles) unwrap these values with `plain_metadata` (`just_os/references.py`), and `eval/coverage.py` and `scripts/get_pub_years.py` unwrap them inline. `scripts/reembed.py` copies the chunks with their metadata, so an index it builds keeps the defect.

## 2. Indexes and vector files

| Path | What | Size | Status |
|---|---|---|---|
| `data/processed/vs_latest_bge-m3_glossary/` | The default index from 25 Nov to 16 Dec 2026 and the source of the float16 copy below: `vs_latest_bge-m3` plus the 1,298 FORRT glossary entries (`scripts/build_glossary.py` + `add_to_index`; `docs/evaluation.md` 3.23); since 26 Nov also the 141 full texts of `data/curation/261125/`, 818 abstract cards and 318 FORRT web pages (`data/curation/261126/`, #18), and 1 full text from the 26 Nov retry (`data/curation/261126_need_pdf_retry/`; 166,449 chunks). Backups of its docstore: `docstore.json.bak-<YYMMDD>` (`scripts/fix_index_titles.py`) | 1.4 GB | float32 original: rollback, and where `scripts/float16_index.py` reads from |
| `data/processed/vs_latest_bge-m3_glossary_fp16/` | **Default index since 16 Dec 2026** (`VECTOR_STORE`): `vs_latest_bge-m3_glossary` with its vectors as float16 (`scripts/float16_index.py`, 14 Dec 2026, #82): the same 166,449 chunks and docstore; vectors 341 MB instead of 682 MB; same top-10 for 500 of 500 sample queries (`docs/evaluation.md` 3.40) | 1.1 GB | Used by the app |
| `data/processed/vs_curated_261201/` | The default index plus 209 documents from Lukas's 270 hand-downloaded files of 1 Dec 2026 (`./run curate --local`, `data/curation/261201_lukas/`; 185,273 chunks). Of his 270 files: 224 converted, 31 wrong document, 13 not converted, 2 DOCX/PPTX; the 46 are listed in `for_lukas_to_check.csv` | 3.7 GB (with 3 copied `docstore.json.bak-*`) | Not used yet: set `VECTOR_STORE` after the eval |
| `data/processed/vs_latest_bge-m3_glossary_before_261125_additions/` | The default index as it was before the 26 Nov additions (rollback) | 1.3 GB | Rollback only |
| `data/processed/vs_latest_bge-m3_glossary_before_261126_retry/` | The default index before the 26 Nov retry's full text (rollback) | 2.8 GB with its docstore backups | Rollback only |
| `data/processed/vs_latest_bge-m3_glossary_before_261126_web/` | The default index before the 318 web pages (rollback) | 2.7 GB with its docstore backups | Rollback only |
| `data/processed/vs_latest_bge-m3/` | The paper index (FAISS, 1024 dims), 1,354 documents; the glossary copy is built from it | 1.3 GB | Used by the app (`VECTOR_STORE`) |
| `data/processed/vs_latest_bge-m3.zip` | Zipped index for `scripts/get_index.py` | 173 MB | **Out of date**: still the 513-document index |
| `data/processed/vs_latest_bge-small-en-v1.5/` | Old production model (FAISS, 384 dims), 1,354 documents | 897 MB | English-only option for the app |
| `data/processed/vs_261111_bge-m3_646_documents/`, `vs_261111_bge-small-en-v1.5_646_documents/` | The indexes of 11 Nov (513 JUST-OS documents + 133 cluster papers) | 679 / 486 MB | The eval runs of 11 Nov used this state |
| `data/processed/vs_261111_bge-m3_before_clusters/` | bge-m3 index before the cluster papers (513 documents, 59,473 chunks) | 531 MB | E3 in `compare_embeddings.py`; before/after comparisons |
| `data/processed/vs_261111_bge-small-en-v1.5_before_clusters/` | bge-small index before the cluster papers | 387 MB | E1 + chunk texts for `compare_embeddings.py` and `make_retrieval_set.py` (the `emb_cache` rows are these chunks) |
| `data/processed/cluster_markdown/` | Markdown of the 753 cluster papers (GROBID; 20 by pymupdf4llm), `metadata.csv` (with `oa_status`, `licence`, `source_file`), `rejected.csv` | 49 MB | Input of `add_to_index.py` (#17) |
| `data/curation/forrt_article_list.xlsx` / `.csv` | Every resource of the FORRT lists in `data/FORRT Clusters` (+ `List/`), once each (3,104), with where it is listed (list and row), DOI, cluster / sub-cluster, open access (Unpaywall), in the index and how (full text, web page, abstract card), the last download outcome, PDF on disk; 7 sheets (all, with / without DOI, books, websites, in the index but in no list, need a PDF). Made by `python -m scripts.forrt_article_list` (rebuilt 26 Nov 2026); shown on the dev app's `/articles` page | ~4 MB | Curation, task 5 of the deployment checklist |
| `data/processed/abstract_cards/` | 908 abstract cards (FORRT resources without full text: 525 web resources, 314 articles, 69 books) and `metadata.csv`; made by `scripts/build_abstract_cards.py` (25 Nov 2026) | ~3 MB | Input of `add_to_index` |
| `data/processed/glossary_markdown/` | The FORRT glossary, one Markdown file per term and language (1,298: English 260, German 262, Chinese 262, Arabic 261, Turkish 253), and `metadata.csv`; made by `scripts/build_glossary.py` (25 Nov 2026), CC BY-NC-SA 4.0 | ~2 MB | Input of `add_to_index` |
| `data/processed/cluster_markdown_pymupdf4llm/` | The pymupdf4llm Markdown of the first 153 cluster papers (11 Nov) | | Kept for comparison |
| `data/interim/grobid_tei/`, `data/interim/openalex_works.json` | Cache of `convert_cluster_pdfs.py`: GROBID XML per PDF, OpenAlex record per DOI | | A second run needs no server calls |
| `data/interim/justos_markdown_metadata.csv` | Metadata of the JUST-OS Markdown files (`justos_markdown_metadata.py`) | | Input of `add_to_index.py` |
| `data/processed/emb_cache/*.npy` | Chunk vectors for E2, E4, E5, E6 (float16, 59,473 rows each) | 959 MB | Eval only (see [evaluation.md](evaluation.md)) |
| `data/NWO JUST-OS/BOT/vs_latest_bge-small-en-v1.5/` | Byte-identical copy of the old index | 406 MB | Not needed (original from Drive) |
| `data/processed/storage_m3/` | Index of Oct 2024 (different chunks, `multi_embed_store.pkl`) | 757 MB | The current code cannot load it. Not used |

To switch the app to the old index, set both lines in `.env` and restart (they must match):
```
EMBEDDING_MODEL=BAAI/bge-small-en-v1.5
VECTOR_STORE=data/processed/vs_latest_bge-small-en-v1.5
```

### Adding handbook passages and choosing multilingual definitions

Keep the page descriptions for navigation. For research questions, build a separate library containing the handbook text. Run in the application environment with a clean base index and the same embedding model. Choose fresh staging directories each time.

```sh
python -m scripts.build_handbook --out data/processed/handbook_sections
python -m scripts.add_to_index data/processed/handbook_sections data/processed/handbook_sections/metadata.csv \
    --index data/processed/vs_latest_bge-m3_glossary_fp16 --output data/processed/vs_bge-m3_glossary_handbook_fp16
```

The exporter reads the 12 published Quarto chapters listed in `config/forrt_extra_urls.txt`. For an offline build give it `--html-dir` pointing to the rendered HTML files. Each introduction and section has a stable URL, a content hash and a title that goes into the embedding. The indexer splits long sections into passages. Both keyword and vector search include the headings on each passage. Citations follow the [handbook’s How to Cite entry](https://forrt.org/replication-handbook/#how-to-cite) and link to the specific section. Leave quote permissions empty until verified. To refresh, rebuild from the clean base. The importer rejects a base containing handbook sections or pre-existing handbook page URLs because appending cannot replace old vectors.

Set `VECTOR_STORE=data/processed/vs_bge-m3_glossary_handbook_fp16` in the service environment and recreate the web service after verifying the new index. Keep the original folder for rollback. Use the evaluation changes in #85 so a section counts towards its chapter. Check the ten handbook cases, ordinary paper questions and the classifier bands. Check how often multiple sections of one chapter fill the passage limit. Compare the actual passages with page additions disabled in both retrieval runs. A section URL counts towards its chapter.

`GLOSSARY_BY_CONCEPT=true` is the default. Each concept keeps the rank of its first hit. Edition choice uses the question language, then English, then the retrieved language. Up to `GLOSSARY_MAX_CONCEPTS` distinct terms (default and maximum three) share the normal seven passages. Glossary bibliographies no longer move papers up the ranking. Set `GLOSSARY_BY_CONCEPT=false` to restore the earlier single-entry search and bibliography promotion.

### FORRT page index (`FORRT_PAGES`)

`vector_data/forrt_pages/` (**in Git**, about 1 MB; `vector_data/` is the folder for small vector indexes kept in Git, while `data/` stays git-ignored; so the FORRT route works without a build; rebuild with `python -m scripts.build_forrt_pages` and commit the result): about 180 forrt.org pages (menu pages, announcements `/post/`, newsletters, Educators' Corner, Pedagogies, Neurodiversity lesson bank, Replication Hub, and the FORRT project sites in `config/forrt_extra_urls.txt`). Not included: the 1,474 curated-resource pages (the same resources as the FORRT sheet; open-science content), cluster pages and glossary terms. **The index holds links and short descriptions, not page content:** `index.json` has one record per page (its `url`, title, date and an LLM-written description: summary, use when, example questions, key links), `vectors.npy` one bge-m3 vector per record (of the description, not the page). The page content is fetched live from forrt.org for every question and is never stored (format: [architecture.md](architecture.md) section 5).

forrt.org's sitemap misses many pages: the ~25 project sites published from separate repositories at `forrt.org/<repo>/` (Zotero Replication Checker, FReD, Replication Handbook, Re-SearchTerms …) and the monthly newsletter pages. They are listed in `config/forrt_extra_urls.txt`. Book sites (Quarto) keep each chapter at its own `<chapter>.html` page, listed one by one: so far the 12 chapters of the Replication Handbook (~115 chapter pages of other books, e.g. open-social-psychology and transform-to-open-science-book, are not indexed yet). Question sets for this route: `eval/forrt_questions.jsonl` (32 hand-written) and `eval/forrt_sim_questions.jsonl` (226 simulated, see [evaluation.md](evaluation.md) 3.6).

## 3. Data inventory

### In Git (seed data)
| File | Rows | Content |
|---|---|---|
| `data/raw/pub_years.csv` | 628 | Publication year per DOI of the index (OpenAlex, `scripts/get_pub_years.py`); 10 of 638 DOIs have no year → "n.d." |
| `data/raw/forrt_db_250627.csv` | 1,234 | JUST-OS sheet snapshot (June 2025), with "JUST-OS internal identifier" and "Downloaded?" |
| `data/raw/forrt_sheet1_261028.csv` | 1,504 | Live FORRT resource sheet (28 Oct 2026) |
| `data/raw/forrt_sheet2_261028.csv` | 285 | FORRT reference list (28 Oct 2026) |
| `data/raw/forrt_sheet1_261111.csv`, `forrt_sheet2_261111.csv` | 1,507 / 285 | Same sheets, 11 Nov 2026 (used by `match_cluster_pdfs.py`, which takes the newest copy) |
| `data/interim/questions_and_text.csv` | 1,282 | Generated (question, source text) pairs; eval seed |

`ingest/helpers.py` (`URL_FORRT`) reads the live sheets directly; the CSVs are fixed copies. For a new copy, download again and put the date in the name (`YYMMDD`).

### `data/NWO JUST-OS/` (from Google Drive)
| Item | Content | Use |
|---|---|---|
| `Content/` | 657 PDFs named by JUST-OS ID | Source PDFs of the index |
| `BOT/markdown/markdown/` | 546 Markdown files (marker output) | Rebuild the index without marker |
| `BOT/just-os_db_latest.csv` | 575 rows, 538 unique `doi_hash` | Index metadata (use in place of the Drive URL `URL_JUST_OS_DB`) |
| `BOT/Questions.docx`, `Qualification open science.docx`, `Possible conversations.docx`, `Feedback JUST-OS Bot.docx` | Questions with expected sources, in/out-of-scope labels, multi-turn dialogue, bad answers from users | Eval sets |
| `BOT/Inclusion_Exclusion Articles.docx` | Rules for which sources go in | Coverage |
| `Studentassistents/…/FORRT Resource Lists/` | Lists of new resources | Coverage |
| Everything else (`AERN/`, `Application NWO/`, `Grants/`, `Logo_s and designs/`, `Meeting Agendas-Notes/`, `Memorandum of understanding (MOU)_/`, `SURF/`, `Website/`, `Writing/`, `*.pptx`, `Email and Social Media information, Login.docx`) | Project admin, **private** | Not for the bot |

### `data/FORRT Clusters pdfs/`
1,061 PDFs + 930 `.docx` in `Cluster 1–11/` (name `C01_SC01_<topic>_<author>_<year>.pdf`) and two working lists (`01.FORRT_Clusters_Working_Document_v1.xlsx`, `FORRT Cluster_s.xlsx`). **648 papers are in the index** (12 Nov 2026, issue #17):

| Step | Count |
|---|---|
| PDF files (814 unique by content; the same paper is often in several sub-clusters) | 1,061 |
| `.docx` files (not used) | 930 |
| Unique PDFs converted to Markdown (`convert_cluster_pdfs.py`: GROBID; pymupdf4llm for 17 books and 3 PDFs without a GROBID body) | 753 |
| … with a DOI that was checked against the first pages (title, authors, licence from OpenAlex) | 561 |
| Rejected: scans without text | 3 |
| Second file of a paper already converted | 58 |
| Already in the index (same DOI or title as a JUST-OS document) | 105 |
| **Added** (`add_to_index.py`, both indexes) | **648** |

Their `conditions_of_use` is "FORRT cluster PDF (open access)" (FORRT, 12 Nov 2026), but the bot shows no passage from them: OpenAlex's `licence` is that of its best open-access copy, not necessarily of this PDF, so it can deny a quote but never allow one (`metadata_passage_allowed`); a cluster PDF is quoted only once its `conditions_of_use` holds a licence checked for the local copy. OpenAlex marks 117 of them as closed and 192 have no DOI; see [data-inventory.md](data-inventory.md) section 4.

### Other
- `data/archive/`: old prototypes (Oct–Dec 2024: first agent, `storage_m3` build, chunk classification, marker script). The code does not use them; kept for reference.
- `data/*.zip`: the original Google Drive downloads of the two folders above (about 2.3 GB). The folders are already extracted.
- `data/chunked_paragraphs.json`, `data/classified_chunks.json`, `data/interim/chunked_*`: products of the Oct 2024 pipeline. Not used.

## 4. Coverage facts

**Audit of the live sheets (9 Nov 2026, `python eval/coverage.py`, issue #16):** 1,693 unique resources (sheet 1 + sheet 2, by DOI or title). Files: `eval/results/coverage_261109.{csv,md,svg}` (one reason per resource, table, bar chart).

| Reason | Resources | Share | Route to add them |
|---|---|---|---|
| In the index | 519 | 31% | — |
| No DOI: other web page | 370 | 22% | HTML route (#18) |
| DOI, never processed (added after June 2025) | 305 | 18% | Run Unpaywall + download (#25) |
| DOI, checked: not open access | 274 | 16% | Metadata-only "resource cards" (policy question) |
| No DOI: OSF / GitHub page | 136 | 8% | HTML route (#18) |
| No DOI: video | 79 | 5% | Resource card from the FORRT description |
| No DOI and no link | 9 | 1% | Fix in the sheet |
| Excluded by curators | 1 | 0% | — |

Older facts (June 2025 snapshot):

- Snapshot of June 2025: 1,234 rows, 657 downloaded, 689 with a DOI. Only open-access PDFs with a DOI are in the index (513 documents).
- Rows without a DOI are mostly teaching material (Reading 181, Module 63, Syllabus 49, Lecture 43, …) and web pages (osf.io 84, youtube.com 76, datacarpentry.org 27).
- The live sheets have 1,789 rows (1,504 + 285), not ~2,800 as the old plan said.
- Likely largest missing group: web-based teaching material → HTML route (issue C3). Second: paywalled DOIs → metadata-only "resource cards".

## 5. Build an index (ingestion)

**PDF → Markdown tool:** [marker](https://github.com/datalab-to/marker) (`marker-pdf`, `ingest` dependency group), run by `scripts/marker.sh` (no image extraction). On the Meta Science Arena benchmarks (Nov 2026, synthetic + real papers) marker is mid-table: body-text fidelity 0.882 (rank 4 of 12, tied with Docling and pdftotext; GROBID 0.979 is the best tool) and section structure 0.599 (rank 4 of 9). For RAG chunks the text fidelity matters most, so the FORRT cluster papers (12 Nov 2026) were converted with GROBID (`scripts/convert_cluster_pdfs.py`); our own comparison of marker, pymupdf4llm, GROBID and Docpluck is in [data-inventory.md](data-inventory.md) section 5. The JUST-OS documents still use the marker Markdown.


| Step | Command | Input | Output |
|---|---|---|---|
| 1 | `uv run python -m scripts.bootstrap_local_database` | `data/raw/forrt_db_250627.csv` + PDFs in `data/pdfs/by-justos-id/NNNN.pdf` | OA PDFs in `data/pdfs/by-doi/<doi_hash>.pdf` + `data/processed/just-os_db.csv` |
| 2 | `./scripts/marker.sh` | `data/pdfs/by-doi/` | Markdown in `data/processed/markdown/` (GPU recommended) |
| 3 | `uv run python -m scripts.embed` | Markdown + metadata CSV | `data/processed/vs_latest_<model>/` |
| (alt) | `uv run python -m scripts.reembed <index-dir> <model>` | An existing index | Same chunks, new embedding model |

**How the index of 12 Nov 2026 was made** (from the frozen 513-document index; run each `add_to_index` once per embedding model, on a GPU if you have one):

| Step | Command | Input | Output |
|---|---|---|---|
| 1 | `python -m scripts.justos_markdown_metadata` | `forrt_db_250627.csv`, `just-os_db_latest.csv`, `BOT/markdown/markdown/` | `data/interim/justos_markdown_metadata.csv` |
| 2 | `python -m scripts.match_cluster_pdfs` | Cluster PDF names + the newest sheets | `data/interim/cluster_pdf_metadata.csv` |
| 3 | `docker run -d --name grobid -p 8070:8070 -m 6g grobid/grobid:0.8.2-crf`, then `python -m scripts.convert_cluster_pdfs` (host: `pip install pymupdf4llm requests`) | The cluster PDFs | `data/processed/cluster_markdown/` (about 30 minutes; a second run uses the cache) |
| 4 | `python -m scripts.add_to_index "data/NWO JUST-OS/BOT/markdown/markdown" data/interim/justos_markdown_metadata.csv --index data/processed/vs_261111_bge-m3_before_clusters --output data/processed/vs_latest_bge-m3` | Steps 1 | 193 documents added |
| 5 | `python -m scripts.add_to_index data/processed/cluster_markdown data/processed/cluster_markdown/metadata.csv` | Step 3 | 648 documents added (16 minutes for bge-m3 on an 8 GB GPU) |
| 6 | `python -m scripts.get_pub_years` | The new index | `data/raw/pub_years.csv` |

Do not stop `add_to_index` while it saves: the index folder is written in place and a half-written `docstore.json` cannot be loaded.

Limits: step 1 does not download PDFs and reads the June 2025 snapshot; step 3 reads metadata from Google Drive (`URL_JUST_OS_DB`); steps 1 and 3 upload to Drive at the end and fail there without `credentials.json` (after the files are written).

## 6. What to share with a teammate (not in Git)

`python scripts/make_share_bundle.py` puts all of it in one file: `share/just-os-team-bundle.zip` (the `share/` folder is git- and docker-ignored). It holds the default index `vs_latest_bge-m3_glossary` (without the `docstore.json.bak-*` backups), `forrt_article_list.csv` (cluster boost), `pub_years.csv` and the FORRT sheet 1 (all read by the bot), the bge-small index, `emb_cache/`, FORRT sheet 2, `forrt_db_250627.csv`, `questions_and_text.csv` and `cluster_pdf_metadata.csv`, plus `TEAM_SETUP.md` (where each file goes, branch `dev`, how to run). `--minimal` keeps only what the bot reads; your `.env` and its keys go in only with `--include-env`. The embedding/re-ranker model weights are not in it: Docker downloads them one time (README step 5).


| Need | Item | How |
|---|---|---|
| Run the bot | `.env` values: own `OPENROUTER_API_KEY`; `OPENSCHOLAR_API_KEY` only if they use OpenScholar | One-to-one, never in chat or issues |
| Run the bot | `data/processed/vs_latest_bge-m3.zip` (173 MB) | Upload (SURFdrive / HF dataset), then `python scripts/get_index.py <url>` |
| Embedding comparison | `emb_cache/` (959 MB) + `vs_latest_bge-small-en-v1.5/` (406 MB) | Same |
| Coverage / ingestion | `BOT/markdown/`, `Content/`, cluster PDFs + xlsx, `just-os_db_latest.csv`, `credentials.json` (Drive upload) | Shared drive; **never** the private admin files |
