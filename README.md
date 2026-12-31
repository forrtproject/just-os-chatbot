# JUST-OS

[JUST-OS](https://www.just-os.org/) answers questions about open and reproducible research with cited sources from the [FORRT](https://forrt.org/) resource library. It runs as the chat widget on forrt.org.

It is a retrieval-augmented generation (RAG) app: Flask + Redis, LlamaIndex + FAISS over the [paper and FORRT indexes](docs/data.md) (embedding `BAAI/bge-m3`), an optional local re-ranker, and any OpenAI-compatible LLM (OpenRouter by default, or a self-hosted OpenScholar-8B).

## Documentation

All documentation is in [`docs/`](docs/README.md):
[architecture](docs/architecture.md) (code map, request flow, caching) ·
[data](docs/data.md) (indexes, which PDFs are embedded, ingestion) ·
[evaluation](docs/evaluation.md) (metrics and results) ·
[project plan](docs/project-plan.md) ·
[hackathon](docs/hackathon.md) ·
[issues](docs/issues.md)

Every chosen setting, model and index is listed on **Settings** (`/settings`) in the dev app. For the logic without the code, open **How it works** (`/architecture`) on the dev app: both flows (a question's
journey, the index), each step marked dev only / prod only / both, with this server's settings, prompts and a worked
search, read live from the code. Update it when a pipeline step, setting, prompt or option changes.


## Installation

You need Docker (Docker Desktop with WSL2 on Windows), Git and Python 3. About 8 GB free disk.

1. Clone without the old large data files:
   ```bash
   GIT_LFS_SKIP_SMUDGE=1 git clone <repository-url>
   ```
2. Copy the environment file and add your OpenRouter key (`OPENROUTER_API_KEY`) to `.env`:
   ```bash
   cp .env.example .env
   ```
   All settings are in `config/settings.py`; any of them can be overridden with a line in `.env`.
   `.env.example` already selects the development setup (`COMPOSE_FILE=compose.yaml:compose.dev.yaml`): code changes restart the server. For production use `compose.yaml:compose.prod.yaml`.
   **Dev and prod side by side:** `docker compose --profile prod up -d --build web-prod` starts the public bot next to `web`, from the same image, on port 8001 (`DOCKER_WEB_PROD_PORT_FORWARD`), with `PROD_MODE=true` (nothing saved, no `/eval`, `/review`, `/topics`, `/arena`, only `CITATION_MODEL`), Redis database 1 and `data/` read-only. `web` (port 8000) keeps logging chats for analysis. `web-prod` runs the code and compiled assets baked into the image (it does not mount `./public`): rebuild it to update. It does not read the dev `.env`: its settings are in `compose.yaml` and match the Kubernetes ConfigMap (`test/test_deploy_config.py`); optional extras go in `.env.prod`. `UNIGPT_API_KEY` and `OPENROUTER_API_KEY` stay in `.env` (or the shell), where Compose fills them into `compose.yaml`. It reads bge-m3 from the `hf-cache` volume offline (`HF_HUB_OFFLINE=1`): start `web` once first. Each loads its own index and models (about 3 GB RAM each). With `PROD_MODE=false` the app logs a warning at start that the team pages and the chat log have no login.
3. Get the data that is not in Git: unzip the team bundle (`just-os-team-bundle.zip`, from the project lead) in the repository root. It has the index, the embedding vectors and a `.env`; see `TEAM_SETUP.md` inside. The project lead makes it with `python scripts/make_share_bundle.py`. Without the bundle: `python scripts/get_index.py <index-zip-url>`.
4. Start the containers. The first build takes 10–20 minutes:
   ```bash
   docker compose up -d --build
   ```
5. One time on a new computer, download the embedding and re-ranker models (about 3.5 GB, kept in the `hf-cache` volume):
   ```bash
   docker compose exec web python -c "from sentence_transformers import SentenceTransformer, CrossEncoder; SentenceTransformer('BAAI/bge-m3'); CrossEncoder('BAAI/bge-reranker-v2-m3')"
   docker compose restart web
   ```
6. Open http://localhost:8000 (chat) or http://localhost:8000/arena (two models side by side, with `ARENA_ENABLED=true`). The server loads the models for about one minute after each start.

### Models

The LLM provider is any OpenAI-compatible API, by default [OpenRouter](https://openrouter.ai). Change models in `.env` and run `docker compose up -d web`:

| Setting | Use |
|---|---|
| `CITATION_MODEL` | writes the answer (default `meta-llama/llama-3.1-8b-instruct`); the chat page can pick another model per question |
| `GENERAL_MODEL` | rewrites follow-up questions into stand-alone ones, and is the topic check's fallback (default `google/gemma-4-31b-it` since 25 Nov 2026; Llama 3.1 8B copied the previous answer into rewrites) |
| `EMBEDDING_MODEL` + `VECTOR_STORE` | search; the two must match (default `BAAI/bge-m3` and `data/indexes/open_science_papers`; the FORRT content in `FORRT_CONTENT_STORE` is searched with it, see [data/README.md](data/README.md)) |
| `ARENA_MODELS` | models offered on `/arena` and in the chat's model list, comma separated (default: the 9 OpenRouter candidates + `openscholar-8b`); with `AUTO_DEFAULTS` replaced by the eval's top 10 |
| `OPENSCHOLAR_TIMEOUT` | seconds for one OpenScholar answer (default 600, no retry): the self-hosted CPU server needs minutes for the chatbot's long prompt |
| `LLM_TIMEOUT` | seconds per attempt (default 60). Retries share a deadline (`LLM_DEADLINE`, default 120 seconds) |
| `ROUTER` | default topic check for every question: `banded` (default; tied with `jev` for the best accuracy and cheaper, `docs/evaluation.md` 3.17-3.18), `clef-flash`, `clef`, `jev`, `llm`, `cosine`, `none`, or empty (= `DECISION_ROUTER` with `DECISION_ROUTER_MODEL`); the chat and arena pages can choose another per question |
| `COSINE_PAPER_MIN`, `COSINE_PAGE_MIN` | thresholds of the `cosine` router (0.62, 0.51; docs/evaluation.md 3.7) |
| `MAX_ANSWER_TOKENS` | longest answer in tokens (default 2000; `0` = no cap): stops answers that loop, seen in Kannada and Marathi |
| `ARENA_MAX_MODELS` | most models per arena question (default 10) |
| `RECOMMENDATIONS_FILE` | page `/recommend`: studies people recommend are appended here (default `data/curation/recommendations.jsonl`); `./run curate --recommendations` reads it; off in `PROD_MODE` |
| `EVIDENCE_ROUTING` | Off by default. When on, the [routing policy](docs/evidence-routing.md) keeps ordinary answers within the library and offers FORRT links separately. It overrides `FORRT_IN_PAPERS` and keeps the topic check for DOI matches. |
| `REFERENCE_LOOKUP` | `true` (default): a question naming library paper(s) (DOI, title, short title with cue, two surnames, surname + year, or corporate author + year; supports comparative multi-paper pairs) boosts them via `just_os/reference_lookup.py`. `REFERENCE_LOOKUP_MODE=boost` (default) reserves up to `REFERENCE_LOOKUP_SLOTS` (default `4`) chunks ahead of normal search. Mixed requests retain the matched papers and add website evidence even in `exclusive` mode. |
| `CLUSTERS_FILE` | `data/lists/resources/forrt_article_list.csv`: the FORRT cluster of each resource (`just_os/clusters.py`), for `CLUSTER_BOOST` and the cluster eval scripts |
| `SKIP_REFERENCE_CHUNKS` | `true`: leave reference-list and near-empty chunks out of the passages (`references.is_reference_chunk`; glossary entries and abstract cards are kept) |
| `CLUSTER_BOOST`, `CLUSTER_BOOST_MARGIN` | `0.02` / `0.02` (`0` = off): added to the cosine of the chunks of the question's FORRT cluster when the question is clearly closest to one (docs/evaluation.md 3.26); ~7 s more at start |
| `INDEX_CORRECTIONS_FILE` | `config/index_corrections.json`: documents whose text is another work, never returned by the search (`exclude`), and corrected titles (`titles`, written into the index by `scripts/fix_index_titles.py`) |
| `PROD_MODE` | `true` for the public bot (service `web-prod`): no chat log, feedback or arena round saved, no team pages and no debug panel (except the test chat and the `/eval`, `/settings` and `/topics` pages behind `TEST_CHAT_SECRET`), the home page redirects to FORRT and application warnings show only question length (default `false`). The chat memory for follow-ups is still kept in Redis: `MESSAGE_TTL` (1 hour) after the chat's last message, at most `MAX_HISTORY_MESSAGES` (20) messages |
| `CHAT_LOG_FILE`, `CHAT_FEEDBACK_FILE` | every chat turn and every Good/Bad feedback are appended here (default `data/chats/chats.jsonl`, `data/chats/feedback.jsonl`; in Git during the test phase); empty in `config/settings.py` = not saved (an empty line in `.env` keeps the default: use `PROD_MODE`). Writes from parallel requests are serialised, so long lines never interleave |
| `REVIEW_ITEMS_FILE`, `SCORES_DIR`, `ANSWERS_DIR`, `REVIEW_DIR` | the human review page `/review` (#8, #54): its answers (`eval/human_review_items.json`, built by `eval/build_review.py` from the answer store `data/answers/`), where saved scores go (`data/scores/`, writable mount in `compose.yaml`), and the reviews saved as CSV before #54 (`data/reviews/`) |
| `PROMPT_STYLE` | `openscholar` (default) or `short` (model-neutral answer prompt) |
| `ANSWER_CACHE_TTL` | seconds to reuse answers to near-identical first questions; `0` = off (default) |
| `PROXY_FIX_X_FOR` | number of trusted reverse proxies (prod: `1`), so the rate limit uses the client IP; `0` = none (default) |
| `RERANK_THREADS` | CPU threads for the re-ranker (default 6; 1 thread is ~2x slower); set only when `RERANK` or `VERIFY_CITATIONS` is on, otherwise `OMP_NUM_THREADS` stays |
| `MAX_CONCURRENT_LLM_CALLS` | LLM calls one process makes at once across all requests (`0` = no limit, default); others wait up to `LLM_TIMEOUT`; no free slot ends the answer (no second wait). Prod: `2` per pod, and the Deployment is held at 2 pods (no surge, HPA at most 2) for uniGPT's 4 parallel requests. An HTTP 429 with `Retry-After` (seconds or an HTTP date) waits that long (at most 10 s) before the next try, also after a failed stream |
| `CONTEXT_METHOD` | follow-ups (only when the chat has earlier turns; a first question is never rewritten): `hybrid` (default: one `GENERAL_MODEL` call rewrites the follow-up for the topic check and the search; the answer model reads the question as typed, the rewrite and the last 4 messages), `rephrase` (the rewrite everywhere) or `history` (no rewrite). A rewrite more than twice as long as the question and 15+ words longer is dropped for the question as typed. Nothing is cached (`ANSWER_CACHE_TTL=0`) |
| `VERIFY_CITATIONS` | `true`: check each cited sentence against its source and mark weak citations "not verified" |
| `FORRT_LOOKUP` | `true`: when `FORRT_PAGES` is not loaded, `forrt` questions get a list of FORRT sheet links |
| `SEARCH_MODE` | `vector` (default), `bm25` (keywords alone) or `hybrid` (vector + BM25, merged by reciprocal rank fusion); replaces `HYBRID_SEARCH=true`, which is now `SEARCH_MODE=hybrid` |
| `RERANK` | `false` (default since 14 Nov): keep the search order without loading the re-ranker, with the `MIN_VECTOR_SIMILARITY` check; `true`: re-rank the found chunks with `RERANK_MODEL` and drop those at or below `MIN_RELEVANCE` (15-38 s more per question on CPU) |
| `MIN_VECTOR_SIMILARITY` | with `RERANK=false`: "no sources" when the best vector match of the question has a lower cosine (default 0.55; `0` = no check; not used with `SEARCH_MODE=bm25`) |
| `AUTO_DEFAULTS` | `true`: at every start the answer model (`CITATION_MODEL`) and topic check (`ROUTER`) of chat and arena are the eval's best pair (`eval_report.best_pair`): eligible on uniGPT's API without errors, Correct and answer score near the best, p95 ≤ 15 s, then the best balance of quality (counted double), answers outside English and uniGPT cost; between two topic checks with the same model the cheaper one. Without a pair table: the best score and the most accurate topic check. The chat and arena model lists (`ARENA_MODELS`) become the 10 best-scored answer models on today's setting (`eval_report.top_answer_models`). Rule and numbers: `docs/deployment-checklist.md` task 2 |
| `LLM_RETRIES` | a failed model call (provider error, time-out, empty answer) is tried this many more times before the chat shows an error with **Try again** (default 3; not for OpenScholar). All tries share `LLM_DEADLINE` |
| `LLM_PROVIDER_ROUTING` | OpenRouter's `provider` field as a JSON object, sent with every call to OpenRouter (empty = OpenRouter's default routing; other servers never get it). OpenRouter then chooses and switches the provider by these rules; a value that is not a JSON object stops the start. `compose.contabo.yaml` sets it for Gemma 4 31B: `zdr` and `data_collection: deny` (no logging or training on questions), `max_price` 0.20 USD in / 0.50 USD out per million tokens (a hard block), `ignore` OpenInference (about 90% uptime), `preferred_max_latency` p90 5 s (providers above it come last). The prices fit Gemma 4 only. `docs/deploy-contabo.md` |
| `LLM_DEADLINE` | seconds for all tries of one call (slot waits, requests, pauses) and for the whole answer step (stream, the call after a failed stream, the citation re-ask), default 120; the rewrite plus the answer stays under `WEB_TIMEOUT` |
| `MAX_CHUNKS_PER_DOC` | at most this many chunks of one paper in the context (default 2 since 25 Nov 2026: more papers per answer at the same score, `docs/evaluation.md` 3.23); `0` = no limit. Named definitions share the passage budget |
| `ADAPTIVE_TOP_K`, `ADAPTIVE_TOP_K_RATIO`, `ADAPTIVE_TOP_K_MIN` | adaptive top-k (#33), off by default: keep the re-ranked chunks scoring at least `RATIO` (0.5) of the best one, at least `MIN` (3), at most `MAX_CHUNKS`; with `RERANK=false` and vector search the same on the cosine, after `MAX_CHUNKS_PER_DOC` (cosines are close together: a ratio near 0.95) |
| `DECISION_API_KEY` | key for the decision models (Jev, Clef) on OpenRouter's decisions API; set but empty: no key. Unset: `LLM_API_KEY` when `BASE_URL` has the same origin (scheme, host, port) as `DECISION_URL`, else `OPENROUTER_API_KEY` when `DECISION_URL` is on OpenRouter's origin, else no key. Needed when `BASE_URL` points elsewhere (`web-prod`: uniGPT), whose key is never sent to OpenRouter, and for any other `DECISION_URL` |

| `OPENSCHOLAR_BASE_URL` + `OPENSCHOLAR_API_KEY` | self-hosted OpenScholar server; calls for `OPENSCHOLAR_MODEL` (`openscholar-8b`) go there, all other models stay on OpenRouter |
| `UNIGPT_API_KEY` (+ `UNIGPT_BASE_URL`, default `https://gpt.uni-muenster.de/v1`) | while `BASE_URL` is elsewhere, calls for uniGPT's own model ids (`decisions.UNIGPT_MODELS`: `DeepSeek-V4-Flash`, `Qwen3.8-27B`, `gemma-4-31B-it`) go to uniGPT with this key, so uniGPT runs in the `/eval` top 10 can be picked in chat; without the key they are left out of the chat and arena lists. `/eval` marks each answer model's provider (uniGPT or OpenRouter) |

To answer with OpenScholar, set `OPENSCHOLAR_BASE_URL`, `OPENSCHOLAR_API_KEY` and `CITATION_MODEL=openscholar-8b` in `.env` (see `.env.example`).

### Tests and evaluation

```bash
docker compose exec web pytest test/                       # offline, no index needed
docker compose exec web ruff check --select E,F --ignore E501 just_os test eval
docker compose exec -e OMP_NUM_THREADS=8 web python eval/run.py --model openai/gpt-oss-20b
docker compose exec web python eval/compare.py             # table of all runs in eval/results/
```

Before you open a PR: tests pass, and `docs/` is updated for any changed file, setting, route or cache (and the `/architecture` page for pipeline changes).

## Ingestion pipeline

The ingestion creates the vector index in `data/indexes/` (folder layout: [data/README.md](data/README.md)). Run the steps in order from the repository root (details and limits: [docs/data.md](docs/data.md#5-build-an-index-ingestion)):

1. **Filter resources on open-access status (Unpaywall):**
   ```bash
   uv run python -m scripts.bootstrap_local_database
   ```
2. **Convert PDFs to Markdown:**
   ```bash
   ./scripts/marker.sh
   ```
3. **Generate embeddings:**
   ```bash
   uv run python -m scripts.embed
   ```

## API Integration

JUST-OS provides an API that can be integrated into external websites. The API is currently configured to allow access from `https://forrt.org`.

### Endpoint

**POST `/chat`**

Send a message and receive a streaming response.

### Request

```json
{
  "message": "What is open science?",
  "chat_id": "unique-conversation-id"
}
```

| Field | Required | Description |
|-------|----------|-------------|
| `message` | Yes | The user's question (3-2000 characters) |
| `chat_id` | Yes | UUID for conversation continuity (generate with `crypto.randomUUID()`) |

### Response

The endpoint uses `text/event-stream` and sends one JSON object per line. Split on newlines and keep incomplete lines between reads.

```json
{"status": "in-progress", "message": "Searching knowledge base..."}
{"status": "complete", "message": "<formatted HTML response>"}
```


### Example JavaScript Implementation

```javascript

let chatId = crypto.randomUUID();

async function sendMessage(userMessage) {
  const response = await fetch('https://chat.forrt.org/chat', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      message: userMessage,
      chat_id: chatId,
    })
  });

  if (!response.ok) throw new Error(`Chat request failed (${response.status})`);
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  while (true) {
    const { value, done } = await reader.read();
    buffer += value || "";
    const lines = buffer.split('\n');
    buffer = done ? "" : lines.pop();
    for (const line of lines) {
      if (!line.trim()) continue;
      const data = JSON.parse(line);
      if (data.status === 'error' || data.outcome === 'error') throw new Error("Please try again.");
      if (data.status === 'complete') return data;
    }
    if (done) throw new Error("The answer was interrupted.");
  }
}
```

## Acknowledgements
The development of the application benefitted greatly from the following open source software and public resources:
- Allen Institute for AI's [OpenScholar model](https://huggingface.co/OpenSciLM/Llama-3.1_OpenScholar-8B) and [associated software](https://github.com/AkariAsai/OpenScholar)
- Sebastian Mathot's [Sigmund repository](https://github.com/open-cogsci/sigmund-ai) (The front-end portion of JUST-OS was developed with substantial reference to Sigmund and is hence shared under GPL3)
- The [Unpaywall API](https://unpaywall.org/products/api)
- [This](https://github.com/nickjj/docker-flask-example) example Docker + Flask web app
