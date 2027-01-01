# Architecture

How the code is organised, how a question becomes an answer, and where data is cached.
Keep this file up to date when you add, move or change a code file. When a pipeline step, setting, prompt or option
changes, also update the team page `/architecture` (`just_os/architecture.py`, `templates/architecture.html`): it shows
the live values and prompts, but its explanations are written by hand, and `test/test_app.py` fails when it names a
setting that no longer exists or a `ROUTER` / `SEARCH_MODE` option it does not explain.

## 1. Folder map

```
just-os-chatbot/
├── README.md              Setup, API, links to docs/
├── LICENSE                Project licence (Apache 2.0; the front end is GPL-3, see README)
├── Dockerfile             3 stages: assets (Node) → app-build (uv) → app (Gunicorn)
├── compose.yaml           Services: web, redis, js, css; volumes hf-cache, redis
├── compose.dev.yaml       Dev overlay: mounts just_os/, config/, test/, eval/, scripts/, ingest/ (live reload, tests), deploy/ (read-only, for /architecture)
├── .github/workflows/     tests.yml: pytest + ruff on each PR and on pushes to main/dev/hackathon
├── compose.prod.yaml      Prod overlay: container name + external proxy network
├── run                    Task runner: ./run test, ./run lint, ./run shell, ...
├── pyproject.cpu.toml     Python deps (CPU torch); copied to pyproject.toml in the image
├── pyproject.gpu.toml     Same deps with CUDA torch (for local index builds)
├── uv.lock                Locked versions used by the Docker build
├── bin/                   Container scripts: docker-entrypoint-web, uv-install
├── config/                settings.py (all settings), gunicorn.py (server)
├── just_os/               The Flask app and the RAG pipeline
├── ingest/                Helpers to fetch metadata/PDFs and upload to Google Drive
├── scripts/               Command-line tools (index build, index download)
├── eval/                  Evaluation scripts, question sets and result CSVs
├── test/                  pytest unit tests (offline, no index needed)
├── assets/                Front-end source (JS, Tailwind CSS, images) → built into public/
├── public/                Built static files (git-ignored, made by the js/css containers)
├── docs/                  All documentation
├── vector_data/           Small vector indexes kept in Git: forrt_pages/ (FORRT page index, ~1 MB)
└── data/                  Data, PDFs, indexes (git-ignored except seed CSVs)
```

## 2. Code files

### `config/`
| File | What it does | Used by |
|---|---|---|
| `settings.py` | One dict `DEFAULT_CONFIG` with every setting (models, index path, Redis, rate limit, arena, OpenScholar server). An environment variable with the same name overrides each key (the type follows the default: bool, int, float, str). `get_config()` returns a copy | Everything |
| `refusals.csv` | Fixed messages for each language, including refusals, errors, greetings and follow-ups. Source requests use `prior_sources`, `no_prior_citations` or `sources_unavailable`. See 2.1 | `just_os/messages.py`, `eval/run.py` |
| `gunicorn.py` | Gunicorn settings from env (`WEB_CONCURRENCY`, `WEB_TIMEOUT`, `WEB_RELOAD`). `post_worker_init` loads the models and index when a worker starts, so the first request does not time out | Gunicorn (`CMD` in the Dockerfile) |

### `just_os/` (the web app)
| File | What it does | Links to |
|---|---|---|
| `app.py` | `FlaskApp`: routes, CORS allow-list, input validation, rate limits (`RateLimitManager`, Flask-Limiter on Redis; `PROXY_FIX_X_FOR` > 0 trusts `X-Forwarded-For` from that many proxies), NDJSON streaming. `get_app()` is the Gunicorn entry point | `rag_service`, `chat_manager`, `extensions`, templates |
| `rag_service.py` | Builds the pipeline once per worker (singleton): embedding model → FAISS index from `VECTOR_STORE` (its docstore's nodes rebuilt once, `index_docs`, and shared by the retriever's exclusions, `ReferenceLookup`, the glossary table, the excluded FAISS rows and the cluster centroids; llama-index rebuilds all 166k nodes on every `docstore.docs` access) → retriever chosen by `SEARCH_MODE` (`hybrid.search_retriever`) → `Qualle` | `qualle`, `chat_manager`, `config.settings` |
| `eval_report.py` | Tables for `/eval` from the result CSVs (`by_model`: one row per model, its newest run, best first; the run history below): `answer_runs` (`run_label`: full pipeline, forced papers / FORRT-pages run, or a `cfg-` configuration), `classifier_runs` (false refusal/answer for both `off_topic` and the router's `neither`), `pair_results` (newest `pairs_*.csv` as a grid), `embedding_runs`, `best_defaults` (`AUTO_DEFAULTS`: the eval winners become `CITATION_MODEL` and `ROUTER` at start-up; the arena lists that model first, both pages name the default topic check; `top_answer_models`: the 10 best-scored answer models become `ARENA_MODELS`, the chat and arena model lists) | `app` |
| `qualle.py` | The RAG pipeline. `small_talk` (a regex for greetings, thanks and questions about the bot, in a few languages: they get the `about` message, before any rephrasing or topic check; outcome `small_talk`), `page_references` (forrt.org pages as `metadata.references` entries without authors or year, so the page shows them in the Sources box), `Qualle.route` (topic check; `router` picks a strategy: decision model, LLM classifier, `cosine_route` = bge-m3 cosine to the nearest paper chunk and the nearest FORRT page description against `COSINE_PAPER_MIN`/`COSINE_PAGE_MIN`, or `none` = papers and FORRT pages without a check), `QueryProcessor` (rephrase + classify; `OPEN_SCIENCE_SCOPE` tells the topic check what counts as Open Science, in any language, or `classify_intent` into open_science / forrt / both / off_topic using `decisions.ROUTES`; tool call with JSON fallback), `DocumentRetriever` (top-k from the `SEARCH_MODE` retriever + local CrossEncoder re-rank, or with `RERANK=false` the search order and a `MIN_VECTOR_SIMILARITY` check on the best vector match; falls back to search order; optional `CLUSTER_BOOST` (`clusters.ClusterBoost`); `SKIP_REFERENCE_CHUNKS` drops reference-list chunks (`references.is_reference_chunk`, the topic map's rule); `MAX_CHUNKS_PER_DOC` caps chunks per paper; one FORRT glossary entry at most: the search picks the term, the question's language picks the entry (`same_term_in` swaps the found entry for the same term in the question's language, else English, from `glossary_entries`, a term → language table of the docstore built at start), and the papers it cites (`reference_dois`) move ahead of the other found chunks; `ADAPTIVE_TOP_K` (off by default, #33) keeps only the chunks scoring at least `ADAPTIVE_TOP_K_RATIO` of the best one, at least `ADAPTIVE_TOP_K_MIN`; `RERANK_THREADS` CPU threads; `unsupported_citations` for `VERIFY_CITATIONS`; logs `Timing:` lines), `ResponseGenerator` (prompt chosen by `PROMPT_STYLE`: `openscholar` or `short`, both with `LANGUAGE_RULE`: answer in the question's language, cite only with `[n]`, keep `GLOSSARY_TERMS` in English (only for a question detected as non-English, `LOCAL_WORD_RULE` adds the local word in brackets: Gemma 4 31B had put Korean words in brackets into 8 of 36 English answers), and `ANSWER_STYLE`: answer directly, advice to the asker ("you") for practical questions and neutral prose for definitional ones (#74), highlight relevant `forrt.org` tools with citations, scope bespoke drafting/review requests to general guidance from sources, and the Markdown the page renders (lists, bold, simple tables; answers are rendered with `MARKDOWN_EXTENSIONS = ["tables"]`); `stream_response` for #41; an answer without any `[n]` is asked once more; LLM call; post-processing), `OpenAIClientManager` (OpenAI-compatible clients with a `LLM_TIMEOUT` limit; a provider error, time-out or empty answer is tried `LLM_RETRIES` (3) more times with a 1-4 s pause before the user sees an error and the chat page's **Try again** button (not OpenScholar, whose answers take minutes); an empty answer at the token cap (gpt-oss spent it on reasoning) is retried with low reasoning effort; a streamed answer that ends empty falls back to this call; OpenScholar `OPENSCHOLAR_TIMEOUT` and no retry; sends `OPENSCHOLAR_MODEL` to the self-hosted server; `LLM_PROVIDER_ROUTING`, a JSON object, goes to OpenRouter calls as the `provider` field (`provider_routing`): zero data retention, price cap, blocked providers; a wrong value stops the start), `ReferenceProcessor` (citation numbers → HTML + source list: one number per paper (`paper_key`: by title, so a preprint and its journal version share it; adjacent repeats such as `[1][1]` collapse), publication year, doi.org links, passage only for open licences; `snippets`: per cited paper the sentence of the cited chunk that best matches the answer sentence citing it, `best_snippet` in `references.py`, same licence rule), `Qualle` (`get_response`, `get_arena_response`) | `openscholar`, `chat_manager` |
| `messages.py` | Refusal and error texts in the language of the question: reads `config/refusals.csv`, detects the language with lingua over all its languages (Kannada by its script, which lingua lacks), falls back to English for a language without a row or one it cannot tell; `confident_language` returns a language only for a clear question (3+ words or a non-Latin script, confidence ≥ 0.10), and English when the words without capitalised names read as English ("best pizza in Maastricht" was Dutch) | `qualle`, `app`, `eval/run`; words with two or more capitals (DNA, HARKing) are ignored for detection |
| `answer_cache.py` | `AnswerCache`: semantic answer cache in Redis (`ANSWER_CACHE_TTL` > 0 turns it on) | `qualle` |
| `forrt_lookup.py` | `FORRT_LOOKUP=true`: `ForrtLookup` searches every row of the FORRT sheet (BM25 over title, abstract, clusters, tags) and answers with a list of links (titles escaped, http(s) only) | `qualle` |
| `reference_lookup.py` | `REFERENCE_LOOKUP` (on by default): questions naming specific library paper(s). Only chunk text is embedded and searched, so authors and titles (metadata) were often missed. `ReferenceLookup.from_index` builds a table of library papers (title words, short title, DOI, cleaned author surnames, corporate author phrases, year from `PUB_YEARS_FILE`; node ids and FAISS rows, not node or vector copies: a matched paper's chunks are read from the docstore per question). `match` (typed question, then rewrite): a DOI; comparative multi-paper `(surname, year)` pairs; a distinctive ≥6-word full title or ≥80% title / short-title match with work cue; or two surnames / one surname (or corporate author phrase) + year (at most 10 papers). `chunks` picks round-robin across matched papers by cosine. In `Qualle._respond`: only an explicit DOI skips the topic check; title and author matches run the router so FORRT/both still go to FORRT's pages while off-topic is overruled. Default `REFERENCE_LOOKUP_MODE=boost` reserves up to `REFERENCE_LOOKUP_SLOTS` (4) chunks ahead of deduplicated normal search + `FORRT_IN_PAPERS` (`exclusive` keeps paper-only behavior) |
| `decisions.py` | `DecisionClient` (`DECISION_ROUTER`, on by default): decision models (TypeSafe Jev, Cloudflare Clef / Clef-flash) through OpenRouter's decisions API (`DECISION_URL`, alpha): typed questions in, calibrated probabilities out. `route` classifies a question as open_science / forrt / both / neither (`DECISION_ROUTER`; `ROUTES` holds the descriptions both the decision models and `classify_intent` judge by: `forrt` covers FORRT itself and its named projects, while `both` covers literature + FORRT tools/pages including replication checks and tool discovery); `decide` is also used to pick FORRT pages | `qualle`, `forrt_pages` |
| `forrt_pages.py` | `FORRT_PAGES` (on by default): `ForrtPages` answers questions about FORRT from forrt.org's own pages: search the page index (`FORRT_PAGES_DIR`, the app's embedding model) → `FORRT_SELECT_MODEL` scores each candidate yes/no (a decision model such as `cloudflare/clef`; `llm`: `GENERAL_MODEL` lists the page numbers, no OpenRouter call; `search`: the top `FORRT_MAX_PAGES` in search order; evaluation.md 3.39) (keep p ≥ `FORRT_DECISION_THRESHOLD`; if none, the plausible ones ≥ `FORRT_DECISION_FLOOR` plus the top search result; none → `no_sources`) → fetch the pages live from forrt.org (in-memory cache `FORRT_CACHE_TTL`; no stored page text; a page that cannot be read is skipped; news questions always read `FORRT_LISTING_URLS`) → answer with today's date and each page's age (each page whole up to `FORRT_MAX_CHARS_PER_PAGE`, 12,000 characters; longer pages keep the paragraphs, or ~500-character pieces of long lists such as `/contributors/` or of lines without breaks; runs of 1,000+ characters without a space, such as embedded fonts, are dropped, that best match the question, rare words counting more) → `forrt_checks` (bare URLs become `<url>` autolinks, `autolink`, also used for paper answers in `post_process_response`) → Markdown citing `[n]`, with the pages as `sources` (Qualle puts them in the Sources box; the same text read twice, a moved page and its new address, is read once). A "this page has moved" stub (`refresh_target`: forrt.org/glossary/ → /glossary/english/) is followed. `links` gives the best pages without an answer (the `both` route: they are added to the Sources box after the papers). Its own HTML → Markdown (BeautifulSoup) **Next to the papers** (`FORRT_IN_PAPERS`, on by default): `extra_sources` searches the page index while the papers are searched; pages with a search score ≥ `FORRT_IN_PAPERS_MIN_SCORE` that the decision model clearly picks (strict: no fallback when unsure or failed) are fetched, cut to `FORRT_IN_PAPERS_MAX_CHARS` and join the paper chunks as extra sources (`[n]` citations, Sources box); the `both` route skips the score floor and then reads the pages instead of only linking them | `decisions`, `forrt_checks`, `messages` |
| `evidence.py` | `EVIDENCE_ROUTING` ([evidence-routing.md](evidence-routing.md)): exact glossary definitions named in the question, and the shared passage budget of mixed questions | `qualle` |
| `forrt_checks.py` | Rules for FORRT-page answers, enforced in code: links and emails not in the pages read are removed, `【1】` → `[1]`, citations to no page removed; an English answer to a non-English question (or the reverse) or "upcoming" next to a past date triggers one rewrite | `forrt_pages` |
| `hybrid.py` | `SEARCH_MODE` `bm25` or `hybrid`: `BM25` keyword index (scikit-learn sparse matrix, built from the docstore at start-up, ~7 s), `KeywordRetriever` (BM25 alone), `HybridRetriever` (vector and keyword lists merged by reciprocal rank fusion); `search_retriever` picks one, `vector_cosine` gives the best vector match's cosine | `rag_service`, `qualle` |
| `architecture.py` | The `/architecture` team page ("How it works"): both flows (a question's journey, the index) for people who do not read the code. Nothing is copied: `code_defaults` parses `DEFAULT_CONFIG` from `config/settings.py` (the imported dict already has the environment applied), `prod_overrides` reads the ConfigMap and secret names of `deploy/kubernetes/just-os.yaml`, the running app's config is "this server"; `Settings` raises on a name `settings.py` lacks; `prompts` captures the real prompts by calling `QueryProcessor`, `DecisionClient.route`, `ForrtPages.select` and `ResponseGenerator` with `Capture`, a stand-in client that records the call and answers nothing; `worked_example` runs the loaded search on "What is preregistration?" (similarities, the 20 candidates, the passages, the exact answer messages, the best chunk with its metadata; no LLM call; kept per process). `ROUTER_TEXT` / `SEARCH_MODE_TEXT` explain each option (the test checks they cover `ROUTERS` / `SEARCH_MODES`). Keys are never shown | `app` |
| `forrt_content.py` | The FORRT content index (`FORRT_CONTENT_STORE`): loaded next to the paper index and added to it in memory, so both are searched as one; its stored pages are read by the FORRT page route instead of fetching them. Skipped with a warning when missing |
| `settings_page.py` | The `/settings` team page: every chosen setting, the model of each step and each vector space, read-only. Only settings named in `SECTIONS` are shown; keys show as set or not set and passwords in URLs are removed |
| `article_list.py` | The FORRT article list (`CLUSTERS_FILE`) for `/articles`: `load` (the shown columns), `status` (full text / web page / abstract card / missing), `summary` (counts per category and status, the missing ones by their last `./run curate` outcome) | `app` |
| `clusters.py` | The 11 FORRT clusters (`CLUSTERS`): `document_clusters` maps each resource of the consolidated article list (`CLUSTERS_FILE`, `scripts/forrt_article_list.py`) to its clusters by DOI and by title, `clusters_of` gives a chunk's clusters; the index stores none. `centroids` (mean unit vector of each cluster's chunks, from FAISS), `question_cluster`, `boosted` and `ClusterBoost` for `CLUSTER_BOOST` (on since 26 Nov; `DocumentRetriever.search_order`, vector search only). `SUGGESTED_QUESTIONS`: one example question per cluster; the chat page shows four at random until the first question | `app`, `qualle`, `eval/cluster_balance`, `eval/cluster_boost` |
| `questions.py` | The eval question bank `eval/questions.jsonl` (#61): `read("main,forrt")` (sets of the bank or `.jsonl` files, each question once), `load(tags, tests, use, reviewed)` (`use` `tune` questions only when asked), `by_id` (with earlier IDs, `aliases`); the `tests` vocabulary is `config/question_tests.json` | `eval/*`, `eval_report` |
| `references.py` | Pure helpers (no heavy imports): `normalize_doi`, `reference_url` (`https://doi.org/<doi>`, else an http(s) link), `document_key` (one key per paper), `passage_allowed` (licence gate), `publication_year` + `load_publication_years` (`PUB_YEARS_FILE`), `best_snippet` (the quote under a source: Markdown and PDF-converter debris cleaned by `clean_markdown`; only `readable` sentences, which start a sentence and are at least 75% letters, else no quote) | `qualle`, `ingest/helpers`, `scripts/get_pub_years` |
| `openscholar.py` | The OpenScholar system prompt and answer template (keep the Apache-2.0 header) | `qualle` |
| `chat_manager.py` | `ChatManager`: chat history in the Redis list `chat:{chat_id}`, TTL `MESSAGE_TTL` (1 h), the newest `MAX_HISTORY_MESSAGES` (20) kept (one transaction: `LPUSH`, `LTRIM`, `EXPIRE`). `add_turn` keeps a question and its answer together; the answer's message also holds its `outcome` and `citations` snapshot for edits (`transform_only`) and source follow-ups (`prior_sources`, `discuss_sources`); failed answers are not kept | `database` |
| `database.py` | `get_redis_client()`: one Redis connection per process | `chat_manager` |
| `extensions.py` | `flask_static_digest` instance (fingerprinted static files) | `app` |
| `templates/index.html` | Built-in chat page | `public/js/app.js`, `public/css/app.css` |
| `templates/arena.html` | Arena page: model picker, one card per answer, 1-5 ratings, leaderboard | `public/js/arena.js` |

### 2.1 Adding a language for refusals and errors
1. Add a row to `config/refusals.csv` in a spreadsheet. Enter the ISO 639-1 code in `language` (for example `pt`) and fill every remaining column with the translated message. The required columns match `MESSAGE_KEYS` in `just_os/messages.py`. Save as **CSV UTF-8** to preserve non-Latin scripts. The spreadsheet quotes texts that contain commas.
2. Run `uv run pytest test/test_messages.py`: it fails on a row with an unknown code, an empty text or too many fields, which an unquoted comma causes. The app itself logs such a row and skips it.
3. Open a PR. The row takes effect when the web container restarts (dev) or the image is rebuilt (production).

The code must be one lingua detects (75 languages, listed in the [lingua README](https://github.com/pemistahl/lingua-py#3-which-languages-are-supported)). A language lingua lacks needs its script added to `SCRIPTS` in `just_os/messages.py`, as for Kannada, which works only for a script no other language uses.

Limitations (measured 11 Nov with lingua 2.2.0 over all languages):
- **Hindi and Marathi** share the Devanagari script. Lingua told them apart on the eval questions, but on short questions its confidence for the right one is 0.50 to 0.78, so a short question can get the other language. Still to check on real questions.
- **A language lingua does not know gets the row of a language with the same script.** Nepali gets the Hindi or Marathi text (confidence 0.56 to 0.61), Konkani the Marathi text (0.92). A language lingua does not know in a script no row uses (Malayalam, Sinhala, Amharic, Odia, Burmese) gets English.
- **Very short questions in a Latin script often get English**, because lingua is unsure on a few words, more so with English terms in them: "Was ist OSF?" and "Wat is open science?" get English.
- A **minimum confidence** does not fix the second point: Nepali and Konkani score as high as real Hindi and Marathi, so any cut-off that sends them to English also sends real Hindi and Marathi questions to English.

### Routes (`just_os/app.py`)
| Route | Method | Purpose |
|---|---|---|
| `/` | GET | Built-in chat page with an "Answer model" dropdown (`CITATION_MODEL` first, then `ARENA_MODELS`) |
| `/chat` | POST | Main API (`message`, `chat_id`, optional `model` from the chat page's list) → NDJSON stream. The forrt.org widget uses it and sends no `model`: **do not change the existing fields**. The final message also carries `outcome` (`answered`, `off_topic`, `no_sources`, `error`, `forrt_lookup`, `forrt`, `both`, `small_talk`); FORRT-page answers carry their pages in `metadata.references` (title and URL, no authors or year) and `metadata.sources`, `turn_id` (for feedback) and a `snippet` per entry of `metadata.references`; each final message is appended to `CHAT_LOG_FILE`. With `"stream": true` (only the built-in page sends it) the answer also comes as `{"status": "partial", "delta": …}` messages while the model writes (#41): nothing before `[Response_Start]` or after `[Response_End]`, no unfinished `[…`; the `complete` message is the same as without streaming. Without the flag (the widget) nothing changes |
| (`/chat`, `/arena/chat`) | POST | Optional `router`: the topic check for this question, one of `ROUTERS` (`just_os/decisions.py`): `clef-flash`, `clef`, `jev` (decision models), `llm` (LLM classifier), `cosine`, `none`; unknown → 400; without it the setting `ROUTER` (default: `DECISION_ROUTER`). The pages' "Topic check" dropdown sends it; the chat log records it. In the arena the router only decides answer or refuse |
| (`/chat`) | POST | Optional `"debug": true` (the built-in page sends it while the setting `DEBUG_PANEL` is on, the default; the widget does not; `DEBUG_PANEL=false` hides the panel and ignores the flag): the final message also gets `debug`, the trace of the turn (`just_os/trace.py`): `steps` (rewrite, topic check, sources, answer, … with start and duration), `calls` (each LLM and decision-model call with tokens and the cost OpenRouter reports), `info` (router probabilities, similarities, every retrieved chunk with its re-ranker score and why it was not sent, the settings used) and `totals`. The page shows it as a line under each answer, a detail panel and a per-turn chart for the thread. Not logged; without the flag nothing changes |
| `/recommend` | GET | Form to recommend studies for the library (only when `RECOMMENDATIONS_FILE` is set; 404 in `PROD_MODE`): DOIs or links, one per line, up to 20, an optional note and name |
| `/recommend/save` | POST | `{items, note, name}` → one JSON line per DOI or link in `RECOMMENDATIONS_FILE` (`recommendation_rows` validates: each line a DOI or http(s) link); rate-limited like `/chat`; read by `./run curate --recommendations` |
| `/chat/feedback` | POST | `{turn_id, rating: good\|bad, comment?}` (comment ≤ 2000 characters); one feedback per answer; appended to `CHAT_FEEDBACK_FILE` with the question and answer |
| `/up` | GET | Liveness (Docker healthcheck, Kubernetes `livenessProbe`): `ok` while the process answers |
| `/ready` | GET | Readiness (Kubernetes `startupProbe`, `readinessProbe`): 200 once the RAG service is loaded (`status`: ready, or degraded with `redis`: error when Redis does not answer `PING` within `REDIS_TIMEOUT`: /chat still answers, without chat memory or rate limit), else 503 (`rag`: loading/failed); never starts a load |
| `/arena` | GET | Arena page (only if `ARENA_ENABLED`); lists `ARENA_MODELS` (OpenScholar only when `OPENSCHOLAR_BASE_URL` is set, uniGPT models only with `UNIGPT_API_KEY` or a uniGPT `BASE_URL`) |
| `/arena/chat` | POST | `{message, models}`: each chosen model (1 to `ARENA_MAX_MODELS`) answers from the same sources; cards labelled A, B, C… in random order |
| `/arena/rate` | POST | `{battle_id, ratings: {A: {correct, references, clarity}}}`, each 1-5; one rating round per question; reveals the model names |
| `/arena/leaderboard` | GET | Per model: ratings, mean per criterion, overall mean, mean answer time |
| `/arena/ratings` | GET | All stored ratings (analysis) |
| `/eval` | GET | Evaluation page (all three pages share the Chat / Arena / Evaluation links of `templates/_nav.html`; Arena only when `ARENA_ENABLED`): first "What the bot uses", one row per setting (answer model, topic check, embedding model, chunk size and overlap, search) with the chosen value and a one-line reason, each opening onto what it was compared with, the questions, the options (chosen row marked) and its limitations (`eval_report.decisions`); then "The evidence", every result in a folded section (questions, answer models, topic check, the topic check x answer model grid of `eval/pairs.py`, search x re-ranker, people and judges, full-pipeline runs, embeddings, chunking, arena ratings, run history; a link to `#<section>` opens it), read from `EVAL_RESULTS_DIR` by `just_os/eval_report.py`; empty tables when the folder is missing (the production image has no `eval/`) |
| `/review` | GET | Human review page (#8; only when `REVIEW_ITEMS_FILE` exists, then also in the nav): per question the category, what the bot should have done and did, its answer, and every source it read (title, DOI or forrt.org link, the exact passage; cited or not), with a decision (right call / should have refused / should have answered / unsure), five 1-5 scores (`REVIEW_CRITERIA` and the scale from `config/criteria.json`, shared with the arena: correctness, citation support, source relevance, completeness, clarity; n/a without an answer) and a note; the rubric setting replaces completeness with the question's rubric items where it has them. The reviewer's name is required; drafts stay in the browser (localStorage); Export CSV downloads a copy, where cells starting with = + - @ get a quote so a spreadsheet does not run them. No LLM-judge score is shown |
| `/review/save` | POST | `{reviewer, rubric, scores: {item key: {...}}}` → score rows (#54) in `SCORES_DIR/scores_review_<name>_<YYMMDD-HHMMSS>.jsonl` (a new file per save, never overwritten; `review_rows` validates the name, the ids and every value). Rate-limited like `/chat` |
| (all) | | **`PROD_MODE=true`** (service `web-prod`): `/eval`, `/review`, `/topics`, `/arena`, `/recommend`, `/articles`, `/architecture`, `/settings` and `/chat/feedback` (and everything under them) answer 404 (`TEAM_PAGES`, a `before_request` check); `_log_turn` writes nothing to `CHAT_LOG_FILE` or Redis and the final message has no `turn_id`, so the page shows no Good/Bad buttons; the debug panel is off (except on `/test-chat` for requests carrying `TEST_CHAT_SECRET`, [deploy-contabo.md](deploy-contabo.md) section 8; those requests also open GET `/eval`, `/settings`, `/topics` and `/topics/map` (`PASSWORD_PAGES`), with reviewer names shown as reviewer 1, 2 on `/eval`); `/` has no nav, no model or topic-check dropdown, and a "not saved" notice; `/chat` accepts only `CITATION_MODEL` as `model`. `/` and `/chat` are otherwise unchanged, so the forrt.org widget works the same |
| `/articles` | GET | The FORRT article list (`CLUSTERS_FILE`, `scripts/forrt_article_list.py`): how many resources FORRT wants, how many are in the index and how (full text, web page, abstract card), why the missing ones are missing (last download outcome), and every resource in a table to search, filter (category, status, last try, cluster) and sort; `/articles.csv` downloads the whole CSV. In the nav while the file exists; 404 in `PROD_MODE` |
| `/settings` | GET | "Settings" (`just_os/settings_page.py`): this server's values beside the code default and the public deployment, the model per step, and the vector spaces with their size, date and contents. Read-only; no login, like the other team pages. "Limits and chat memory" lists the question length, rate limit and answers at once (per client, in total); "Fixed in the code" lists the request size limits (32 KB on `/chat`, 1 MB elsewhere; #84) and the server threads |
| `/architecture` | GET | "How it works" (`just_os/architecture.py`): a scrollable map of how a question is answered and how the index is built, each step marked dev only / prod only / both, with a filter box (highlights matches, Enter jumps to the next; `?q=` pre-fills it) and an anchor per step (`#q-topic`, `#i-chunks`, …). Settings tables show code default, this server and prod (Kubernetes); prompts, thresholds and models are read at request time. In the nav; 404 in `PROD_MODE`. Update it with pipeline changes |
| `/topics` | GET | Topic map of the library (PR #52): the newest `eval/results/topic_map_*.html` (built by `eval/topic_map/`) under the site's header and links, served from `/topics/map`; in the nav after Review while such a file exists, else 404 |

### `ingest/`
| File | What it does |
|---|---|
| `helpers.py` | FORRT sheet URLs (`URL_FORRT`), `wrangle_data_*` (column names), `get_doi_from_url` (`normalize_doi`), Unpaywall lookups, `best_title_match` (accepts a title-search result only at ≥ 0.9 similarity), `download_and_save_pdf` (saves only files that start with `%PDF`), `execute_concurrent_tasks` (thread pool) |
| `drive.py` | Google Drive OAuth (`authenticate`) and upload (`upload_file`, `upload_folder`). Needs `credentials.json` |
| `pdf_sources.py` | Finds an open copy of a paper for `scripts/curate.py` (a lean version of FLoRA's `shared/pdf_sources.py`): `candidates` lists (url, source, licence) from the row's link, arXiv and OSF preprint DOIs, Unpaywall (all OA locations; needs `UNPAYWALL_EMAIL`), OpenAlex locations, Semantic Scholar, Europe PMC and the landing page's `citation_pdf_url`; `download` keeps only a real PDF (magic bytes, 5 KB-60 MB); `title_matches` (60% of the title's words in GROBID's title and first 3,000 characters) keeps the wrong paper out; `lookup_title` (OpenAlex) for rows with only a DOI |

### `scripts/` (run from the repository root)
| File | Command | What it does |
|---|---|---|
| `make_share_bundle.py` | `python scripts/make_share_bundle.py [--minimal] [--include-env]` | Zips the index (`VECTOR_STORE`, without `.bak` backups), the article list and the CSVs the bot and eval scripts read, and the embedding-comparison vectors into `share/just-os-team-bundle.zip` (git- and docker-ignored) with a `TEAM_SETUP.md`; `.env` only with `--include-env` |
| `get_index.py` | `python scripts/get_index.py <zip-url>` | Downloads an index zip and unpacks it into `data/indexes_other/<embedding model>/` (standard library only) |
| `bootstrap_local_database.py` | `uv run python -m scripts.bootstrap_local_database` | Ingestion step 1: checks open access (Unpaywall) for the downloaded PDFs, copies them to `data/pdfs/by-doi/<doi_hash>.pdf`, writes `data/lists/resources/just-os_db.csv`, uploads to Drive |
| `marker.sh` | `./scripts/marker.sh` | Step 2: PDF → Markdown with `marker` (GPU recommended) into `data/markdown/justos_marker/` |
| `embed.py` | `uv run python -m scripts.embed` | Step 3: chunks the Markdown (`CHUNK_SIZE`), embeds with `EMBEDDING_MODEL`, writes `data/indexes_other/<model>/vs_latest_<model>/`, uploads to Drive. `unique_metadata` keeps one metadata row per `doi_hash` |
| `reembed.py` | `uv run python -m scripts.reembed <index-dir> <model>` | Builds a second index from the **same chunks** with another embedding model (fair comparison) |
| `get_pub_years.py` | `python -m scripts.get_pub_years [index-dir]` | Asks OpenAlex for the publication year of every DOI in the index → `data/lists/resources/pub_years.csv` (tracked; read via `PUB_YEARS_FILE`). Run again after a new index build |
| `build_glossary.py` | `python -m scripts.build_glossary [--glossary FILE]` (writable `data/indexes`) | FORRT glossary as sources: one Markdown document per term and language (all five) from FORRT's `content/glossary/_glossaries.json` + forrt.org's sitemap (each entry's page address) → `data/markdown/glossary/` with `metadata.csv` (`material_type` "FORRT Glossary", title "<term> (FORRT Glossary, <Language>)", licence CC BY-NC-SA 4.0, `reference_dois`); then `add_to_index`. `DocumentRetriever.limit_per_document` keeps up to `GLOSSARY_MAX_CONCEPTS` (3) different terms per answer (`GLOSSARY_BY_CONCEPT`, off by default; off: one entry, and the papers it cites move up). For each term it takes the entry the best-ranked one in the question's language (`messages.confident_language`), else English; if the search found the term only in another language, the same term's entry in the question's language (else English) takes its place (the English term in the title's brackets links the five versions) |
| `build_abstract_cards.py` | `python -m scripts.build_abstract_cards` (host) | One short document per FORRT resource the index has no text for (from `data/lists/resources/forrt_article_list.csv`: not in the index, FORRT summary + abstract ≥100 characters): title, authors, year, type, cluster, summary, abstract, link → `data/markdown/abstract_cards/` + `metadata.csv` (`material_type` "FORRT abstract card: …"), then `add_to_index`; run after the full-text downloads (a card stays until a rebuild) |
| `fix_index_titles.py` | `python -m scripts.fix_index_titles [INDEX_DIR ...]` (host) | Writes the corrected titles (and DOIs, authors) of `config/index_corrections.json` into an index's docstore; keeps `docstore.json.bak-<YYMMDD>`; metadata only |
| `forrt_article_list.py` | `python -m scripts.forrt_article_list` (host) | One list of all FORRT resources from the lists in `data/lists/resources/forrt_clusters` (+ `List/`), with where each is listed, clusters, open access (Unpaywall), in the index and how (`in_index_as`: full text, web page, abstract card; against `VECTOR_STORE`), the last `./run curate` outcome (`last_try`), PDF on disk → `data/lists/resources/forrt_article_list.{csv,xlsx}` (7 sheets) and `forrt_need_pdf.csv` (the rows still without text, to share) |
| `rechunk.py` | `python -m scripts.rechunk <index> <chunk_size> [--limit N]` (writable `data/indexes`) | A copy of an index with another chunk size (#36): each document's text put back together from its chunks (`start_char_idx`), split again with `SentenceSplitter(chunk_size)` and embedded with the same model and metadata → `data/processed/vs_chunk<size>_<YYMMDD>` with a manifest; compare with `eval/compare_chunking.py` |
| `float16_index.py` | `python -m scripts.float16_index <index> <new folder>` (writable `data/indexes`) | A copy of an index with its vectors stored as float16 (`IndexScalarQuantizer` QT_fp16, half the size) and the other files unchanged (no `.bak` backups); prints the largest error, the share of identical top-10 lists and the search time of both (#82, evaluation.md 3.40) |
| `add_to_index.py` | `python -m scripts.add_to_index <md-dir> <metadata.csv>` | Adds new Markdown documents to an existing index (skips DOIs/titles already in it) without a full rebuild |
| `fetch_web_resources.py` | `python -m scripts.fetch_web_resources [--sample 50]` | HTML route: web resources without DOI → Markdown + metadata in `data/markdown/web/`; results of the first sample in [web-resources.md](web-resources.md) |
| `curate.py` | `./run curate [--csv rows.csv \| --recommendations] [--limit N] [--in-place] [--no-index]` | Curator ingestion (#25): new sheet rows (or a CSV) → skip what the index has (its docstore) → DOI: Unpaywall PDF → GROBID; no DOI: page text → `add_to_index.py` into a copy `data/processed/vs_curated_<YYMMDD>` (or the live index with `--in-place`); `data/curation/<YYMMDD>/report.csv` gives every row an outcome. Guide: [curators.md](curators.md) |
| `build_forrt_content.py` | `./run forrt-content [--force]` | Downloads the pages of `config/forrt_content_pages.txt` (`*` = with sub-pages), the glossary and `data/markdown/forrt_content/own/`, and rebuilds the FORRT content index when a text changed |
| `build_open_science.py` | `python -m scripts.build_open_science <source> <target>` | The paper index without the glossary chunks, as float16, with the stored vectors (no embedding) |
| `build_forrt_pages.py` | `python -m scripts.build_forrt_pages [--limit N] [--force] [--from-prototype DIR]` | Page index for `FORRT_PAGES`: forrt.org menu pages, announcements, newsletters, FORRT's own sections and `FORRT_EXTRA_URLS_FILE` (project sites missing from the sitemap); not curated resources, clusters or glossary terms. An LLM (`FORRT_DESCRIBE_MODEL`) describes each page (summary, use when, example questions, key links); the description is embedded with `EMBEDDING_MODEL`. Incremental by sitemap `lastmod`. Output: `FORRT_PAGES_DIR/index.json` and `vectors.npy` (default `vector_data/forrt_pages/`, in Git, ~1 MB); page text is not stored |
| `match_cluster_pdfs.py` | `python -m scripts.match_cluster_pdfs` | Cluster PDF file names → title/DOI from the FORRT sheets → `data/lists/resources/cluster_pdf_metadata.csv` (newest sheet copies) |
| `convert_cluster_pdfs.py` | `python -m scripts.convert_cluster_pdfs` (needs a GROBID server on port 8070 and `pip install pymupdf4llm requests`) | Every unique cluster PDF → GROBID (body text without the reference list, title, authors, DOI) → DOI checked against the first pages, metadata from OpenAlex → `data/markdown/forrt_clusters/<doi_hash>.md` + `metadata.csv`, input of `add_to_index.py`. Books over 80 pages and PDFs without a GROBID body use pymupdf4llm |
| `justos_markdown_metadata.py` | `python -m scripts.justos_markdown_metadata` | Metadata for every JUST-OS Markdown file (also the papers that are not open access, marked "Not open access (Unpaywall)") → `data/lists/resources/justos_markdown_metadata.csv`, input of `add_to_index.py` |
| `add_new_resources.py` | `uv run python -m scripts.add_new_resources` | Adds rows from the live FORRT sheets (`URL_FORRT`): DOI → Unpaywall → PDF download |

`python -m scripts.<name>` keeps the repository root on the import path, so `config` and `ingest` import correctly.

### `eval/`
| File | What it does | Output |
|---|---|---|
| `merge_questions.py` | Merges question files into the bank (`<file>=<set>`): one question per text and earlier turns, a taken ID renamed with the old one as alias, `tests` filled from the fields; lists what it merged | `questions.jsonl`, `merge_report.md` |
| `run.py` | Runs the full pipeline (in the web container) on sets of the question bank (`--questions main`, `--tests refuse`; multi-turn rows: the `history` turns first, in the same chat); records cluster, type, route, outcome, hit@7, citation validity, time, tokens, cost | `results/run_<date>_<model>.csv` |
| `compare.py` | Merges run CSVs into one Markdown table | stdout |
| `make_retrieval_set.py` | Makes the retrieval question set (seed + synthetic + translated questions) | `retrieval_questions.jsonl` |
| `coverage.py` | One reason per FORRT sheet resource for why it is (not) in the index | `results/coverage_<date>.{csv,md,svg}` |
| `citation_check.py` | Calibrates `VERIFY_CITATIONS` (#23) on a `run.py` run with whole answers (the default): per cited sentence-source pair the re-ranker score and a judge label (supported?), per threshold the share of unsupported sources caught and of flags that are right, re-ranker seconds per answer | `results/citation_check_<run>.md/.csv` |
| `cluster_balance.py` | Eval questions per FORRT cluster against the index's documents and chunks per cluster | `results/cluster_balance_<date>.md` |
| `cluster_boost.py` | Retrieval only: does boosting the chunks of the question's nearest cluster (centroid of its chunks' vectors) raise hit@7 and the share of in-cluster sources? | `results/cluster_boost_<date>.md` |
| `judge.py` | LLM judge: share of cited sentences their source supports → column `judge_support` in a run CSV | same run CSV |
| `pairs.py` | Every topic check x answer model pair from two forced runs per model (`run.py --route open_science` / `--route forrt`) and one `classify.py --routers` run | `results/pairs_<date>.csv` (the `/eval` grid) |
| `judge_sheet.py` | An eval run as a Markdown sheet for checking the LLM judge by hand: every question with its category, expected and actual outcome, answer, cited sources (title, DOI/URL, passage) and judge score; `source_items` numbers sources as the answer cites them (papers from 0, FORRT pages from 1) | `docs/judge-check.md` |
| `build_review.py` | Stored answers (or a run) as data for `/review`, blind (an opaque key per answer, no judge score), with the question's rubric | `human_review_items.json` |
| `make_arena_sheet.py` | 100 test questions for a team session (#12): open science, FORRT, both, should-refuse, two-part (Chat page), greetings (the questions written for the sheet are the bank's `arena` set); 3 random models per row | `arena_test_questions.csv`, `.xlsx` |
| `scorecard.py` | One command per named configuration in `configs.json` (#32; includes the six `search-*` settings, `SEARCH_MODE` x `RERANK`; `--route` for forced runs): runs it in batches (`run_batches.run_all`, resumable), judges it, prints the `compare.py` table of the latest run per configuration | `results/run_<date>_cfg-<name>.csv` |
| `classify.py` | Classify step only: several `GENERAL_MODEL`s (`--models`, `--intent` for 3 classes) or whole router strategies (`--routers clef-flash,clef,jev,llm,cosine,none`, scored on the 4 `route` labels; `--questions` takes several files) | Markdown table + `eval/results/classify_<YYMMDD-HHMM>.csv` (model, id, gold, predicted, seconds, usd; shown on `/eval`) |
| `compare_chunking.py` | Retrieval-only comparison of indexes with different chunk sizes (#36), sources picked as the bot picks them (vector search, no reference-list chunks, at most `MAX_CHUNKS_PER_DOC` per paper): hit@k and MRR on the `main` questions with `expected_dois` and on `retrieval_questions.jsonl` (by title), and the characters given to the answer model | Markdown table + `eval/results/chunking_<YYMMDD-HHMM>.csv` |
| `forrt_select.py` | Which forrt.org pages each `FORRT_SELECT_MODEL` picks on the same candidates (#69): FORRT route (hit and precision against `expected_urls`), `both` route (strict) and pages added to papers answers (`FORRT_IN_PAPERS`) | table + `eval/results/forrt_select_<YYMMDD-HHMM>.csv` |
| `compare_embeddings.py` | Retrieval-only comparison of embedding models E1–E6 (see [evaluation.md](evaluation.md)) | `results/embeddings_<date>.csv` |

### `test/`
| File | Covers |
|---|---|
| `test_qualle.py` | Citation mapping, classify error ≠ refusal, JSON fallback, OpenScholar routing |
| `test_messages.py` | Every row of `config/refusals.csv` is valid, language detection, refusals and errors in the question's language in chat and arena, English fallback |
| `test_references.py` | DOI normalisation, doi.org links, licence gate, publication year, one reference per paper, snippet per source |
| `test_retrieval.py` | Per-paper cap, BM25, rank fusion, hybrid retriever |
| `test_answer_cache.py` | Answer cache hit/miss/expiry/namespace/size, no LLM call on a hit, `PROMPT_STYLE` |
| `test_ingest.py` | Title match, `%PDF` check, `unique_metadata`, gunicorn reload flag |
| `test_pipeline_options.py` | Chosen chat model, per-model answer cache, history keeps the user's words, `CONTEXT_METHOD=history` and `hybrid`, citation check, FORRT lookup |
| `test_forrt_pages.py` | Page extraction, link/citation/date checks, decision router and its fallback, FORRT page answer, language rewrite, `forrt` and `both` routes in `get_response` (pages in the Sources box), moved pages, small talk |
| `test_scripts.py` | Judge, classifier summary, cluster PDF names and title check, HTML text, adding to an index, team bundle, dict-valued metadata in eval |
| `test_rerank.py` | Re-ranker order and fallback to vector order |
| `test_app.py` | Arena: chosen models, hidden names, OpenScholar filter, ratings, leaderboard, bad input; ProxyFix on/off; chat log with outcome, feedback once per answer |
| `test_compare.py` | `eval/compare.py` summary numbers |
| `test_coverage.py` | Coverage reasons in `eval/coverage.py` |
| `test_query_embeddings.py` | One question embedding per turn (`QueryEmbeddings`): answer cache, cosine router, FORRT page search, vector search and cluster boost share it; chat and arena |
| `test_eval_harness.py` | `eval/run.py` records the turn's exact sources (`FORRT_IN_PAPERS` pages, named papers), outcome and shown answer, whole answers by default, retrieval cache key; run file names with seconds and checked resumes; `--route` runs in the scorecard; pair counting; failed judge calls; dated presets; answer cache keys |

### `assets/` (front end)
`js/app.js` (chat page; "How was this answer?" Good/Bad + optional comment under each answer → `/chat/feedback`), `js/arena.js` (arena page), `js/references.js` (shared source tooltip and source list with the quoted snippet; inserts metadata with `textContent`, links only for http(s) URLs), `css/app.css` (Tailwind). `esbuild.config.mjs` bundles `app.js` and `arena.js` into `public/js/`. The `js` and `css` compose services build them.

## 3. Request flow (`POST /chat`)

```mermaid
flowchart LR
    W[forrt.org widget / built-in page] -->|POST /chat| A[app.py: validate, rate limit]
    A --> H[(Redis: chat history)]
    A --> Q[Qualle.get_response]
    Q -->|direct source request| S[List the last answer's saved citations]
    Q -->|follow-up with context| RP[1 Follow-up mode - GENERAL_MODEL]
    RP -->|prior_sources| S
    RP -->|discuss_sources| D[Explain saved claims and citations - CITATION_MODEL]
    D --> W
    RP -->|transform_only| T[Edit the last answer with saved citations]
    S --> W
    T --> P
    Q -->|first question| C
    RP -->|retrieve| C{2 Classify - decision model if DECISION_ROUTER and confident, else GENERAL_MODEL}
    C -->|forrt, if FORRT_PAGES| FP[FORRT page router: page index → decision model picks pages → live fetch → answer → checks]
    C -->|forrt, if FORRT_LOOKUP and no FORRT_PAGES| L[FORRT sheet search → list of links]
    C -->|forrt, if neither FORRT_PAGES nor FORRT_LOOKUP| F
    C -->|both| F
    C -->|API error| E[error message]
    C -->|not open science| R[refusal]
    C -->|yes| F[3 top-k = RETRIEVER_TOP_K by SEARCH_MODE: FAISS, BM25 or both]
    F --> X[4 RERANK: CrossEncoder, MAX_CHUNKS above MIN_RELEVANCE; else search order, for vector and hybrid only if best cosine at least MIN_VECTOR_SIMILARITY, bm25 unchecked; max MAX_CHUNKS_PER_DOC per paper]
    X --> G[5 Generate - CITATION_MODEL, OpenScholar prompt]
    G --> V[5b optional: check each cited sentence with the re-ranker, VERIFY_CITATIONS]
    V --> P[6 Citations → HTML + source list]
    P -->|NDJSON stream| W
```

Direct requests for the last answer's sources bypass the cache and search in every context mode. The classifier can also select `prior_sources` for other requests for the whole list. The bot lists the cited works in order or explains why the list is unavailable. For questions about particular citations, `discuss_sources` gives the answer model the previous question and answer in display numbering, source metadata and any licensed snippets. A list retains up to 1,000 characters of the question and 8,000 of the answer so a later question can still refer to a claim. A discussion keeps the original numbers of the sources it cites, even if it only uses [2]. A targeted discussion keeps earlier sentences cited only to the retained works, so a later question can still trace the evidence behind a link. It cannot verify a paper independently. Requests for additional evidence use `retrieve`.

With `CONTEXT_METHOD=history`, a follow-up gets a source classification without a rewrite, even if the previous answer lacks a citation record. Retrieval still uses the last user question plus the new one.

Longer steps yield status lines (`{"status": "in-progress", "message": ...}`). The last line has `status: complete`, the HTML answer and the sources.

**LLM routing** (`OpenAIClientManager`): all calls go to `BASE_URL` with `LLM_API_KEY` (OpenRouter by default). If `OPENSCHOLAR_BASE_URL` is set, calls for the model named `OPENSCHOLAR_MODEL` go to that server with `OPENSCHOLAR_API_KEY`. Thus `CITATION_MODEL=openscholar-8b` uses the self-hosted model, and classify/rephrase stay on OpenRouter. If `UNIGPT_API_KEY` is set and `BASE_URL` is another host, calls for uniGPT's own model ids (`decisions.UNIGPT_MODELS`, e.g. `DeepSeek-V4-Flash`) go to `UNIGPT_BASE_URL` with that key; without the key those models are left out of the chat and arena lists (`arena_models`).

## 4. Caching and state

| What | Where | Lifetime | Why |
|---|---|---|---|
| BM25 keyword index (only with `SEARCH_MODE` `bm25` or `hybrid`) | RAM of each worker, built at start-up from the docstore | Until the worker stops | Exact-term search; a few hundred MB |
| Embedding model, re-ranker, FAISS index | RAM of each Gunicorn worker (`rag_service` singleton), loaded in `post_worker_init` | Until the worker stops | Loading takes ~1 min and ~3 GB RAM per worker; keep `WEB_CONCURRENCY=1` |
| Model weights (bge-m3, bge-reranker-v2-m3) | Docker volume `hf-cache` → `/home/python/.cache/huggingface`; `LLAMA_INDEX_CACHE_DIR` points llama-index to the same folder | Until the volume is deleted | No 2–3 GB download on each container start |
| Chat history | Redis `chat:{chat_id}` (list, newest first, at most `MAX_HISTORY_MESSAGES` = 20): the question as the user typed it + the answer; failed answers are not kept, so Try again asks afresh | `MESSAGE_TTL` = 1 h, reset on each message | Context for follow-up questions (`CONTEXT_METHOD`: hybrid by default, rephrase or history; evaluation.md 3.16); privacy-friendly |
| Rate-limit counters | Redis (Flask-Limiter `storage_uri`) | Per IP (`RATE_LIMIT`) and across all chat users (`GLOBAL_CHAT_LIMIT`) | Shared by all workers while Redis is available |
| Answers in progress (`MAX_ANSWERS_PER_IP` 3, else 429; `MAX_ANSWERS` 12 of the 16 server threads, else 503) | Memory of the process (`AnswerSlots`, `just_os/app.py`) | While the answer streams | One per worker |
| Answer cache (only with `ANSWER_CACHE_TTL` > 0) | Redis list `answer_cache:<hash of models, index, prompt, retrieval and routing settings (the request's router when the dropdown picks one), and a fingerprint of the docstore, index corrections and cluster list>`: question vector + final answer, newest first, max `ANSWER_CACHE_MAX_ITEMS` | `ANSWER_CACHE_TTL` seconds | A first question with cosine ≥ `ANSWER_CACHE_MIN_SIMILARITY` to a recent one gets the stored answer: no LLM call. Shared by all users (stores question text) |
| Arena rounds | Redis `arena:battle:{id}` (question, label → model + seconds) | 1 day, deleted when rated | Hide model names until the ratings are in |
| Arena ratings | Redis list `arena:ratings` (time, question, model, seconds, correct, references, clarity, answer (HTML), sources) | No expiry (`redis-cli DEL arena:ratings`) | Leaderboard. The old two-model votes stay in `arena:votes` (unused) |
| Arena ratings (copy) | `data/arena/ratings.jsonl` (`ARENA_RATINGS_FILE`), same rows, one JSON per line, appended on each rating | Kept; in Git | Backup and sharing: commit it to share the ratings with the team. Survives `docker compose down -v`. Not read by the app |
| Arena round log | `data/arena/rounds.jsonl` (`ARENA_ROUNDS_FILE`): time, battle_id, question, answers (label → model, seconds, answer, sources); one JSON per line, appended on every arena question, rated or not | Team test records retained in Git. Production file logging disabled | Unrated rounds too; rating rows carry the same `battle_id` |
| Chat turns | Redis `feedback:turn:{turn_id}` (the log row below) | 1 day, deleted when feedback is given | Lets `/chat/feedback` store the question and answer with the rating |
| Chat log | `data/chats/chats.jsonl` (`CHAT_LOG_FILE`): time, turn_id, chat_id, model, router, question, `lang` and `answer_lang` (`messages.confident_language` of the question and of the answer text, null when too short to tell; a mismatch is logged as a warning), outcome, answer (HTML), references, timings; one JSON per line, appended on every final chat message | Team test records retained in Git. Production file logging disabled | Find refusals (`outcome` `off_topic`), errors (`error`) and weak answers. Writable mount `./data/chats` in `compose.yaml` |
| Chat feedback | `data/chats/feedback.jsonl` (`CHAT_FEEDBACK_FILE`): time, rating, comment, answer_time + the chat log fields | Team test records retained in Git. Production file logging disabled | "How was this answer?" under each chat answer |
| Redis data | Docker volume `redis` | Until the volume is deleted | |
| Static files | `public/` with digest names (`flask-static-digest`) | Until the next build | Browser cache busting |
| Eval embeddings | `data/cache/emb_cache/<model>.npy` (float16, one row per chunk) | Until deleted | `compare_embeddings.py` embeds the 59,473 chunks one time per model |
| Python deps | Docker layer from `uv.lock` (`bin/uv-install`) | Until `uv.lock` changes | Fast rebuilds |

The answer cache is off by default. Follow-up questions (chats with history) never use it.

## 5. Index format

An index folder (`data/indexes_other/<model>/vs_latest_<model>/`) is a llama-index storage folder:

| File | Content |
|---|---|
| `default__vector_store.json` | FAISS `IndexFlatL2` vectors (one per chunk) |
| `docstore.json` | Chunk text + metadata (title, creators, DOI, licence, …) + link to the parent document |
| `index_store.json` | Index structure |
| `graph_store.json`, `image__vector_store.json` | Empty (llama-index defaults) |

`EMBEDDING_MODEL` and `VECTOR_STORE` must match: the question is embedded with the same model as the chunks.

### FORRT page index (`vector_data/forrt_pages/`, `FORRT_PAGES`)

**The index holds links and short descriptions, not page content.** It tells the router *which* forrt.org pages to read; the text of those pages is fetched from forrt.org (`ForrtPages.fetch`) and cached in memory with conditional HTTP (`ETag` / `Last-Modified` -> `304 Not Modified`): daily (`FORRT_CACHE_TTL`, default 24 h) for static pages and hourly (`FORRT_DYNAMIC_CACHE_TTL`, default 1 h) for listing / `changes_often` pages, serving expired cached pages immediately while refreshing in the background (`FORRT_STALE_WHILE_REVALIDATE`). No page text is stored in the index or in `vector_data/`.

| File | Content |
|---|---|
| `index.json` | One record per page (about 160): `url` (the link that is fetched live), `title`, `section`, `lastmod` (from the sitemap), `date` (publish date, for news), `chars` (page length when described), and an LLM-written **description** used only for search and page selection: `summary` (2–3 sentences), `use_when`, `example_questions` (5), `page_kind`, `freshness`, `key_links` (up to 6 `{url, label}`), `described_by` |
| `vectors.npy` | float32 array, one row per record in the same order: the `EMBEDDING_MODEL` vector of the record's description (title + summary + use when + example questions), not of the page text |

`EMBEDDING_MODEL` must be the model the index was built with (bge-m3). Rebuild with `python -m scripts.build_forrt_pages` when pages are added or change: it reads each page live to (re)write its description, but keeps only the description.
